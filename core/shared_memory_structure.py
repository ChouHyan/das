"""
多通道数据采集系统的共享内存数据结构定义

该模块定义了用于进程间通信的共享内存数据格式，包括：
- 数据头信息结构
- 环形缓冲区结构  
- 状态标志位定义
- 内存布局计算工具
"""

import struct
import time
from typing import NamedTuple, Optional
from enum import IntEnum


class ChannelStatus(IntEnum):
    """通道状态枚举"""
    STOPPED = 0      # 停止状态
    RUNNING = 1      # 运行状态
    ERROR = 2        # 错误状态
    PAUSED = 3       # 暂停状态


class ErrorCode(IntEnum):
    """错误代码枚举"""
    NO_ERROR = 0           # 无错误
    DEVICE_ERROR = 1       # 设备错误
    MEMORY_ERROR = 2       # 内存错误
    DATA_OVERFLOW = 3      # 数据溢出
    SYNC_ERROR = 4         # 同步错误
    PROCESS_CRASH = 5      # 进程崩溃


class DataHeader(NamedTuple):
    """数据头信息结构"""
    timestamp: float        # 时间戳 (8字节)
    sample_rate: int       # 采样率 (4字节)
    data_format: int       # 数据格式 (4字节, 0=int16, 1=float32)
    channel_id: int        # 通道ID (4字节)
    sequence_number: int   # 序列号 (4字节)
    data_length: int       # 数据长度 (4字节)
    checksum: int          # 校验和 (4字节)
    reserved: int          # 保留字段 (4字节)


class StatusFlags(NamedTuple):
    """状态标志位结构"""
    channel_status: int    # 通道状态 (4字节)
    error_code: int        # 错误代码 (4字节)
    write_index: int       # 写入索引 (4字节)
    read_index: int        # 读取索引 (4字节)
    buffer_size: int       # 缓冲区大小 (4字节)
    data_count: int        # 数据计数 (4字节)
    last_update: float     # 最后更新时间 (8字节)
    reserved: int          # 保留字段 (4字节)


class SharedMemoryLayout:
    """共享内存布局计算器"""
    
    # 结构体大小定义
    HEADER_SIZE = 36       # DataHeader结构体大小 (9个4字节字段，其中timestamp为8字节)
    STATUS_SIZE = 36       # StatusFlags结构体大小 (7个4字节字段，其中last_update为8字节)
    
    # 数据类型大小
    INT16_SIZE = 2         # int16数据类型大小
    FLOAT32_SIZE = 4       # float32数据类型大小
    
    def __init__(self, buffer_size_kb: int = 100, data_type: str = 'int16'):
        """
        初始化内存布局计算器
        
        Args:
            buffer_size_kb: 缓冲区大小(KB)，默认100KB
            data_type: 数据类型，'int16'或'float32'
        """
        self.buffer_size_kb = buffer_size_kb
        self.data_type = data_type
        self.data_size = self.INT16_SIZE if data_type == 'int16' else self.FLOAT32_SIZE
        
    def calculate_buffer_samples(self) -> int:
        """计算缓冲区可存储的采样点数量"""
        buffer_bytes = self.buffer_size_kb * 1024
        return buffer_bytes // self.data_size
        
    def calculate_total_size(self) -> int:
        """计算总共享内存大小"""
        buffer_bytes = self.buffer_size_kb * 1024
        return self.HEADER_SIZE + self.STATUS_SIZE + buffer_bytes
        
    def get_header_offset(self) -> int:
        """获取数据头偏移量"""
        return 0
        
    def get_status_offset(self) -> int:
        """获取状态标志位偏移量"""
        return self.HEADER_SIZE
        
    def get_buffer_offset(self) -> int:
        """获取数据缓冲区偏移量"""
        return self.HEADER_SIZE + self.STATUS_SIZE


class SharedMemoryFormatter:
    """共享内存数据格式化工具"""
    
    # 结构体格式定义 (小端序)
    HEADER_FORMAT = '<dIIIIIII'    # timestamp(d), sample_rate(I), data_format(I), channel_id(I), 
                                   # sequence_number(I), data_length(I), checksum(I), reserved(I)
    STATUS_FORMAT = '<IIIIIIdI'    # channel_status(I), error_code(I), write_index(I), read_index(I),
                                   # buffer_size(I), data_count(I), last_update(d), reserved(I)
    
    @staticmethod
    def pack_header(header: DataHeader) -> bytes:
        """打包数据头信息"""
        return struct.pack(SharedMemoryFormatter.HEADER_FORMAT, *header)
    
    @staticmethod
    def unpack_header(data: bytes) -> DataHeader:
        """解包数据头信息"""
        values = struct.unpack(SharedMemoryFormatter.HEADER_FORMAT, data)
        return DataHeader(*values)
    
    @staticmethod
    def pack_status(status: StatusFlags) -> bytes:
        """打包状态标志位"""
        return struct.pack(SharedMemoryFormatter.STATUS_FORMAT, *status)
    
    @staticmethod
    def unpack_status(data: bytes) -> StatusFlags:
        """解包状态标志位"""
        values = struct.unpack(SharedMemoryFormatter.STATUS_FORMAT, data)
        return StatusFlags(*values)
    
    @staticmethod
    def pack_data_int16(data: list) -> bytes:
        """打包int16数据"""
        format_str = f'<{len(data)}h'  # 小端序，h表示short(int16)
        return struct.pack(format_str, *data)
    
    @staticmethod
    def unpack_data_int16(data: bytes, count: int) -> list:
        """解包int16数据"""
        format_str = f'<{count}h'
        return list(struct.unpack(format_str, data[:count*2]))
    
    @staticmethod
    def pack_data_float32(data: list) -> bytes:
        """打包float32数据"""
        format_str = f'<{len(data)}f'  # 小端序，f表示float
        return struct.pack(format_str, *data)
    
    @staticmethod
    def unpack_data_float32(data: bytes, count: int) -> list:
        """解包float32数据"""
        format_str = f'<{count}f'
        return list(struct.unpack(format_str, data[:count*4]))


class ChannelMemoryConfig:
    """通道内存配置类"""
    
    def __init__(self, channel_id: int, buffer_size_kb: int = 100, data_type: str = 'int16'):
        """
        初始化通道内存配置
        
        Args:
            channel_id: 通道ID
            buffer_size_kb: 缓冲区大小(KB)
            data_type: 数据类型
        """
        self.channel_id = channel_id
        self.buffer_size_kb = buffer_size_kb
        self.data_type = data_type
        self.layout = SharedMemoryLayout(buffer_size_kb, data_type)
        
    def get_shared_memory_key(self) -> str:
        """获取共享内存键名"""
        return f"Channel_{self.channel_id}_Data"
        
    def get_semaphore_key(self) -> str:
        """获取信号量键名"""
        return f"Channel_{self.channel_id}_Semaphore"
        
    def create_initial_header(self, sample_rate: int = 10000) -> DataHeader:
        """创建初始数据头"""
        return DataHeader(
            timestamp=time.time(),
            sample_rate=sample_rate,
            data_format=0 if self.data_type == 'int16' else 1,
            channel_id=self.channel_id,
            sequence_number=0,
            data_length=0,
            checksum=0,
            reserved=0
        )
        
    def create_initial_status(self) -> StatusFlags:
        """创建初始状态标志"""
        buffer_samples = self.layout.calculate_buffer_samples()
        return StatusFlags(
            channel_status=ChannelStatus.STOPPED,
            error_code=ErrorCode.NO_ERROR,
            write_index=0,
            read_index=0,
            buffer_size=buffer_samples,
            data_count=0,
            last_update=time.time(),
            reserved=0
        )


def calculate_checksum(data: bytes) -> int:
    """计算数据校验和"""
    checksum = 0
    for byte in data:
        checksum ^= byte
    return checksum


def validate_data_integrity(header: DataHeader, data: bytes) -> bool:
    """验证数据完整性"""
    calculated_checksum = calculate_checksum(data)
    return calculated_checksum == header.checksum


# 系统配置常量
DEFAULT_BUFFER_SIZE_KB = 100    # 默认缓冲区大小100KB
DEFAULT_SAMPLE_RATE = 10000     # 默认采样率10kHz
MAX_CHANNELS = 8                # 最大支持通道数
MEMORY_ALIGNMENT = 4096         # 内存对齐大小(4KB)