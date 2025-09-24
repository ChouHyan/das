"""
多通道数据采集系统的共享内存管理器

该模块提供共享内存的创建、管理和访问功能，包括：
- 共享内存的创建和销毁
- 线程安全的读写操作
- 环形缓冲区管理
- 进程间同步控制
"""

import os
import sys
import time
import threading
from typing import Optional, List, Tuple, Any
from PySide6.QtCore import QSharedMemory, QSystemSemaphore, QObject, QMutex, QMutexLocker

from .shared_memory_structure import (
    ChannelMemoryConfig, DataHeader, StatusFlags, SharedMemoryFormatter,
    SharedMemoryLayout, ChannelStatus, ErrorCode, calculate_checksum
)


class SharedMemoryError(Exception):
    """共享内存操作异常"""
    pass


class ChannelSharedMemory(QObject):
    """单通道共享内存管理器"""
    
    def __init__(self, config: ChannelMemoryConfig, parent=None):
        """
        初始化通道共享内存管理器
        
        Args:
            config: 通道内存配置
            parent: 父对象
        """
        super().__init__(parent)
        self.config = config
        self.layout = config.layout
        self.formatter = SharedMemoryFormatter()
        
        # Qt共享内存和信号量
        self.shared_memory = QSharedMemory(config.get_shared_memory_key())
        self.semaphore = QSystemSemaphore(config.get_semaphore_key(), 1)
        
        # 本地互斥锁
        self.mutex = QMutex()
        
        # 状态标志
        self.is_creator = False
        self.is_attached = False
        
    def create_shared_memory(self) -> bool:
        """
        创建共享内存块
        
        Returns:
            bool: 创建成功返回True
        """
        try:
            total_size = self.layout.calculate_total_size()
            
            if self.shared_memory.create(total_size):
                self.is_creator = True
                self.is_attached = True
                self._initialize_memory()
                return True
            else:
                # 如果创建失败，尝试附加到已存在的内存
                return self.attach_shared_memory()
                
        except Exception as e:
            raise SharedMemoryError(f"创建共享内存失败: {str(e)}")
    
    def attach_shared_memory(self) -> bool:
        """
        附加到已存在的共享内存
        
        Returns:
            bool: 附加成功返回True
        """
        try:
            if self.shared_memory.attach():
                self.is_attached = True
                return True
            return False
        except Exception as e:
            raise SharedMemoryError(f"附加共享内存失败: {str(e)}")
    
    def detach_shared_memory(self) -> bool:
        """
        分离共享内存
        
        Returns:
            bool: 分离成功返回True
        """
        try:
            if self.is_attached:
                result = self.shared_memory.detach()
                self.is_attached = False
                return result
            return True
        except Exception as e:
            raise SharedMemoryError(f"分离共享内存失败: {str(e)}")
    
    def _initialize_memory(self):
        """初始化共享内存内容"""
        if not self.is_attached:
            return
            
        try:
            # 获取内存指针
            data_ptr = self.shared_memory.data()
            if not data_ptr:
                raise SharedMemoryError("无法获取共享内存指针")
            
            # 初始化数据头
            initial_header = self.config.create_initial_header()
            header_data = self.formatter.pack_header(initial_header)
            
            # 初始化状态标志
            initial_status = self.config.create_initial_status()
            status_data = self.formatter.pack_status(initial_status)
            
            # 写入内存
            header_offset = self.layout.get_header_offset()
            status_offset = self.layout.get_status_offset()
            
            # 使用memoryview进行高效的内存操作
            memory_view = memoryview(data_ptr)
            memory_view[header_offset:header_offset + len(header_data)] = header_data
            memory_view[status_offset:status_offset + len(status_data)] = status_data
            
            # 清零数据缓冲区
            buffer_offset = self.layout.get_buffer_offset()
            buffer_size = self.config.buffer_size_kb * 1024
            memory_view[buffer_offset:buffer_offset + buffer_size] = b'\x00' * buffer_size
            
        except Exception as e:
            raise SharedMemoryError(f"初始化共享内存失败: {str(e)}")
    
    def write_data(self, data: List[int], timestamp: Optional[float] = None) -> bool:
        """
        写入数据到环形缓冲区
        
        Args:
            data: 要写入的数据列表
            timestamp: 时间戳，默认使用当前时间
            
        Returns:
            bool: 写入成功返回True
        """
        if not self.is_attached:
            return False
            
        with QMutexLocker(self.mutex):
            try:
                # 获取当前状态
                current_status = self._read_status()
                if current_status.channel_status != ChannelStatus.RUNNING:
                    return False
                
                # 计算写入位置和大小
                data_size = len(data)
                if data_size == 0:
                    return True
                
                # 检查缓冲区空间
                available_space = self._calculate_available_space(current_status)
                if data_size > available_space:
                    # 数据溢出，更新错误状态
                    self._update_error_status(ErrorCode.DATA_OVERFLOW)
                    return False
                
                # 写入数据到环形缓冲区
                success = self._write_to_ring_buffer(data, current_status)
                if success:
                    # 更新数据头和状态
                    self._update_header_after_write(data_size, timestamp)
                    self._update_status_after_write(current_status, data_size)
                
                return success
                
            except Exception as e:
                self._update_error_status(ErrorCode.MEMORY_ERROR)
                raise SharedMemoryError(f"写入数据失败: {str(e)}")
    
    def read_data(self, max_samples: int = -1) -> Tuple[List[int], DataHeader]:
        """
        从环形缓冲区读取数据
        
        Args:
            max_samples: 最大读取样本数，-1表示读取所有可用数据
            
        Returns:
            Tuple[List[int], DataHeader]: 数据列表和数据头信息
        """
        if not self.is_attached:
            return [], DataHeader(0, 0, 0, 0, 0, 0, 0, 0)
            
        with QMutexLocker(self.mutex):
            try:
                # 读取当前状态和头信息
                current_status = self._read_status()
                current_header = self._read_header()
                
                # 计算可读取的数据量
                available_data = current_status.data_count
                if available_data == 0:
                    return [], current_header
                
                # 确定实际读取量
                read_count = available_data if max_samples == -1 else min(max_samples, available_data)
                
                # 从环形缓冲区读取数据
                data = self._read_from_ring_buffer(read_count, current_status)
                
                # 更新读取索引
                self._update_status_after_read(current_status, read_count)
                
                return data, current_header
                
            except Exception as e:
                self._update_error_status(ErrorCode.MEMORY_ERROR)
                raise SharedMemoryError(f"读取数据失败: {str(e)}")
    
    def get_status(self) -> StatusFlags:
        """获取当前状态信息"""
        if not self.is_attached:
            return StatusFlags(0, 0, 0, 0, 0, 0, 0.0, 0)
            
        with QMutexLocker(self.mutex):
            return self._read_status()
    
    def set_channel_status(self, status: ChannelStatus) -> bool:
        """设置通道状态"""
        if not self.is_attached:
            return False
            
        with QMutexLocker(self.mutex):
            try:
                current_status = self._read_status()
                new_status = current_status._replace(
                    channel_status=status,
                    last_update=time.time()
                )
                self._write_status(new_status)
                return True
            except Exception:
                return False
    
    def clear_buffer(self) -> bool:
        """清空缓冲区"""
        if not self.is_attached:
            return False
            
        with QMutexLocker(self.mutex):
            try:
                current_status = self._read_status()
                new_status = current_status._replace(
                    write_index=0,
                    read_index=0,
                    data_count=0,
                    last_update=time.time()
                )
                self._write_status(new_status)
                
                # 清零缓冲区数据
                buffer_offset = self.layout.get_buffer_offset()
                buffer_size = self.config.buffer_size_kb * 1024
                data_ptr = self.shared_memory.data()
                memory_view = memoryview(data_ptr)
                memory_view[buffer_offset:buffer_offset + buffer_size] = b'\x00' * buffer_size
                
                return True
            except Exception:
                return False
    
    def _read_header(self) -> DataHeader:
        """读取数据头信息"""
        data_ptr = self.shared_memory.data()
        header_offset = self.layout.get_header_offset()
        header_data = bytes(data_ptr[header_offset:header_offset + self.layout.HEADER_SIZE])
        return self.formatter.unpack_header(header_data)
    
    def _write_header(self, header: DataHeader):
        """写入数据头信息"""
        data_ptr = self.shared_memory.data()
        header_offset = self.layout.get_header_offset()
        header_data = self.formatter.pack_header(header)
        memory_view = memoryview(data_ptr)
        memory_view[header_offset:header_offset + len(header_data)] = header_data
    
    def _read_status(self) -> StatusFlags:
        """读取状态标志位"""
        data_ptr = self.shared_memory.data()
        status_offset = self.layout.get_status_offset()
        status_data = bytes(data_ptr[status_offset:status_offset + self.layout.STATUS_SIZE])
        return self.formatter.unpack_status(status_data)
    
    def _write_status(self, status: StatusFlags):
        """写入状态标志位"""
        data_ptr = self.shared_memory.data()
        status_offset = self.layout.get_status_offset()
        status_data = self.formatter.pack_status(status)
        memory_view = memoryview(data_ptr)
        memory_view[status_offset:status_offset + len(status_data)] = status_data
    
    def _calculate_available_space(self, status: StatusFlags) -> int:
        """计算可用缓冲区空间"""
        return status.buffer_size - status.data_count
    
    def _write_to_ring_buffer(self, data: List[int], status: StatusFlags) -> bool:
        """写入数据到环形缓冲区"""
        try:
            data_ptr = self.shared_memory.data()
            buffer_offset = self.layout.get_buffer_offset()
            
            # 打包数据
            if self.config.data_type == 'int16':
                packed_data = self.formatter.pack_data_int16(data)
                data_size_bytes = len(data) * 2
            else:
                packed_data = self.formatter.pack_data_float32(data)
                data_size_bytes = len(data) * 4
            
            # 计算写入位置
            write_pos = status.write_index * self.layout.data_size
            buffer_size_bytes = self.config.buffer_size_kb * 1024
            
            memory_view = memoryview(data_ptr)
            
            # 处理环形缓冲区的边界情况
            if write_pos + data_size_bytes <= buffer_size_bytes:
                # 数据可以连续写入
                start_pos = buffer_offset + write_pos
                memory_view[start_pos:start_pos + data_size_bytes] = packed_data
            else:
                # 数据需要分段写入（环形缓冲区回绕）
                first_part_size = buffer_size_bytes - write_pos
                second_part_size = data_size_bytes - first_part_size
                
                # 写入第一部分
                start_pos = buffer_offset + write_pos
                memory_view[start_pos:start_pos + first_part_size] = packed_data[:first_part_size]
                
                # 写入第二部分（从缓冲区开始）
                memory_view[buffer_offset:buffer_offset + second_part_size] = packed_data[first_part_size:]
            
            return True
            
        except Exception:
            return False
    
    def _read_from_ring_buffer(self, count: int, status: StatusFlags) -> List[int]:
        """从环形缓冲区读取数据"""
        try:
            data_ptr = self.shared_memory.data()
            buffer_offset = self.layout.get_buffer_offset()
            
            # 计算读取位置和大小
            read_pos = status.read_index * self.layout.data_size
            data_size_bytes = count * self.layout.data_size
            buffer_size_bytes = self.config.buffer_size_kb * 1024
            
            memory_view = memoryview(data_ptr)
            
            # 处理环形缓冲区的边界情况
            if read_pos + data_size_bytes <= buffer_size_bytes:
                # 数据可以连续读取
                start_pos = buffer_offset + read_pos
                raw_data = bytes(memory_view[start_pos:start_pos + data_size_bytes])
            else:
                # 数据需要分段读取（环形缓冲区回绕）
                first_part_size = buffer_size_bytes - read_pos
                second_part_size = data_size_bytes - first_part_size
                
                # 读取第一部分
                start_pos = buffer_offset + read_pos
                first_part = bytes(memory_view[start_pos:start_pos + first_part_size])
                
                # 读取第二部分
                second_part = bytes(memory_view[buffer_offset:buffer_offset + second_part_size])
                
                raw_data = first_part + second_part
            
            # 解包数据
            if self.config.data_type == 'int16':
                return self.formatter.unpack_data_int16(raw_data, count)
            else:
                return self.formatter.unpack_data_float32(raw_data, count)
                
        except Exception:
            return []
    
    def _update_header_after_write(self, data_size: int, timestamp: Optional[float]):
        """写入后更新数据头"""
        current_header = self._read_header()
        new_header = current_header._replace(
            timestamp=timestamp or time.time(),
            sequence_number=current_header.sequence_number + 1,
            data_length=data_size
        )
        self._write_header(new_header)
    
    def _update_status_after_write(self, current_status: StatusFlags, data_size: int):
        """写入后更新状态"""
        new_write_index = (current_status.write_index + data_size) % current_status.buffer_size
        new_data_count = min(current_status.data_count + data_size, current_status.buffer_size)
        
        new_status = current_status._replace(
            write_index=new_write_index,
            data_count=new_data_count,
            last_update=time.time()
        )
        self._write_status(new_status)
    
    def _update_status_after_read(self, current_status: StatusFlags, read_count: int):
        """读取后更新状态"""
        new_read_index = (current_status.read_index + read_count) % current_status.buffer_size
        new_data_count = max(0, current_status.data_count - read_count)
        
        new_status = current_status._replace(
            read_index=new_read_index,
            data_count=new_data_count,
            last_update=time.time()
        )
        self._write_status(new_status)
    
    def _update_error_status(self, error_code: ErrorCode):
        """更新错误状态"""
        try:
            current_status = self._read_status()
            new_status = current_status._replace(
                channel_status=ChannelStatus.ERROR,
                error_code=error_code,
                last_update=time.time()
            )
            self._write_status(new_status)
        except Exception:
            pass  # 忽略更新错误状态时的异常


class MultiChannelSharedMemoryManager(QObject):
    """多通道共享内存管理器"""
    
    def __init__(self, channel_configs: List[ChannelMemoryConfig], parent=None):
        """
        初始化多通道共享内存管理器
        
        Args:
            channel_configs: 通道配置列表
            parent: 父对象
        """
        super().__init__(parent)
        self.channel_configs = channel_configs
        self.channel_memories = {}
        
        # 为每个通道创建共享内存管理器
        for config in channel_configs:
            self.channel_memories[config.channel_id] = ChannelSharedMemory(config, self)
    
    def initialize_all_channels(self) -> bool:
        """初始化所有通道的共享内存"""
        success = True
        for channel_id, memory in self.channel_memories.items():
            try:
                if not memory.create_shared_memory():
                    print(f"警告: 通道 {channel_id} 共享内存初始化失败")
                    success = False
            except Exception as e:
                print(f"错误: 通道 {channel_id} 初始化异常: {str(e)}")
                success = False
        return success
    
    def cleanup_all_channels(self):
        """清理所有通道的共享内存"""
        for memory in self.channel_memories.values():
            try:
                memory.detach_shared_memory()
            except Exception as e:
                print(f"清理共享内存时发生异常: {str(e)}")
    
    def get_channel_memory(self, channel_id: int) -> Optional[ChannelSharedMemory]:
        """获取指定通道的共享内存管理器"""
        return self.channel_memories.get(channel_id)
    
    def start_all_channels(self) -> bool:
        """启动所有通道"""
        success = True
        for memory in self.channel_memories.values():
            if not memory.set_channel_status(ChannelStatus.RUNNING):
                success = False
        return success
    
    def stop_all_channels(self) -> bool:
        """停止所有通道"""
        success = True
        for memory in self.channel_memories.values():
            if not memory.set_channel_status(ChannelStatus.STOPPED):
                success = False
        return success
    
    def get_all_channel_status(self) -> dict:
        """获取所有通道状态"""
        status_dict = {}
        for channel_id, memory in self.channel_memories.items():
            try:
                status_dict[channel_id] = memory.get_status()
            except Exception as e:
                print(f"获取通道 {channel_id} 状态失败: {str(e)}")
                status_dict[channel_id] = None
        return status_dict