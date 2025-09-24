"""
多通道数据采集系统的通道处理进程Worker

该模块实现独立进程中的通道数据处理功能，包括：
- 数据处理线程
- 存储线程
- 网络线程
- 进程生命周期管理
"""

import os
import sys
import time
import threading
import multiprocessing as mp
from typing import Optional, List, Dict, Any, Callable
from queue import Queue, Empty
from PySide6.QtCore import QObject, QTimer, QThread, Signal
from PySide6.QtWidgets import QApplication

from .shared_memory_manager import ChannelSharedMemory
from .shared_memory_structure import (
    ChannelMemoryConfig, ChannelStatus, ErrorCode, DataHeader
)
from .worker.data_process_worker import DataProcessWorker
from .worker.storage_worker import StorageWorker
from .worker.network_worker import NetworkWorker


class ChannelProcessSignals(QObject):
    """通道进程信号类"""
    status_changed = Signal(int, int)  # channel_id, status
    error_occurred = Signal(int, int, str)  # channel_id, error_code, message
    data_processed = Signal(int, int)  # channel_id, sample_count
    process_started = Signal(int)  # channel_id
    process_stopped = Signal(int)  # channel_id


class ChannelWorkerThread(QThread):
    """通道工作线程基类"""
    
    def __init__(self, channel_id: int, shared_memory: ChannelSharedMemory, parent=None):
        """
        初始化通道工作线程
        
        Args:
            channel_id: 通道ID
            shared_memory: 共享内存管理器
            parent: 父对象
        """
        super().__init__(parent)
        self.channel_id = channel_id
        self.shared_memory = shared_memory
        self.is_running = False
        self.stop_requested = False
        
    def request_stop(self):
        """请求停止线程"""
        self.stop_requested = True
        
    def is_stop_requested(self) -> bool:
        """检查是否请求停止"""
        return self.stop_requested


class ChannelDataProcessThread(ChannelWorkerThread):
    """通道数据处理线程"""
    
    def __init__(self, channel_id: int, shared_memory: ChannelSharedMemory, 
                 process_config: Dict[str, Any], parent=None):
        """
        初始化数据处理线程
        
        Args:
            channel_id: 通道ID
            shared_memory: 共享内存管理器
            process_config: 处理配置参数
            parent: 父对象
        """
        super().__init__(channel_id, shared_memory, parent)
        self.process_config = process_config
        self.data_processor = DataProcessWorker()
        self.processed_count = 0
        
    def run(self):
        """线程主循环"""
        self.is_running = True
        print(f"通道 {self.channel_id} 数据处理线程启动")
        
        try:
            while not self.stop_requested:
                # 从共享内存读取数据
                data, header = self.shared_memory.read_data(max_samples=2048)
                
                if len(data) > 0:
                    # 处理数据
                    processed_data = self._process_channel_data(data, header)
                    
                    if processed_data:
                        # 将处理后的数据写回共享内存
                        self.shared_memory.write_data(processed_data)
                        self.processed_count += len(processed_data)
                        
                        # 发送处理完成信号
                        if hasattr(self.parent(), 'signals'):
                            self.parent().signals.data_processed.emit(
                                self.channel_id, len(processed_data)
                            )
                else:
                    # 没有数据时短暂休眠
                    self.msleep(1)
                    
        except Exception as e:
            print(f"通道 {self.channel_id} 数据处理线程异常: {str(e)}")
            if hasattr(self.parent(), 'signals'):
                self.parent().signals.error_occurred.emit(
                    self.channel_id, ErrorCode.PROCESS_CRASH, str(e)
                )
        finally:
            self.is_running = False
            print(f"通道 {self.channel_id} 数据处理线程停止")
    
    def _process_channel_data(self, data: List[int], header: DataHeader) -> Optional[List[int]]:
        """
        处理通道数据
        
        Args:
            data: 原始数据
            header: 数据头信息
            
        Returns:
            Optional[List[int]]: 处理后的数据
        """
        try:
            # 根据配置进行数据处理
            if self.process_config.get('enable_filtering', False):
                data = self.data_processor.apply_filter(data, self.process_config)
                
            if self.process_config.get('enable_calibration', False):
                data = self.data_processor.apply_calibration(data, self.process_config)
                
            if self.process_config.get('enable_phase_extraction', True):
                data = self.data_processor.extract_phase_amplitude(data, self.process_config)
                
            return data
            
        except Exception as e:
            print(f"数据处理异常: {str(e)}")
            return None


class ChannelStorageThread(ChannelWorkerThread):
    """通道存储线程"""
    
    def __init__(self, channel_id: int, shared_memory: ChannelSharedMemory,
                 storage_config: Dict[str, Any], parent=None):
        """
        初始化存储线程
        
        Args:
            channel_id: 通道ID
            shared_memory: 共享内存管理器
            storage_config: 存储配置参数
            parent: 父对象
        """
        super().__init__(channel_id, shared_memory, parent)
        self.storage_config = storage_config
        self.storage_worker = StorageWorker()
        self.stored_count = 0
        
    def run(self):
        """线程主循环"""
        self.is_running = True
        print(f"通道 {self.channel_id} 存储线程启动")
        
        try:
            # 初始化存储
            if not self.storage_worker.initialize_storage(self.channel_id, self.storage_config):
                raise Exception("存储初始化失败")
                
            while not self.stop_requested:
                # 从共享内存读取数据
                data, header = self.shared_memory.read_data(max_samples=1024)
                
                if len(data) > 0:
                    # 存储数据
                    if self.storage_worker.store_data(self.channel_id, data, header):
                        self.stored_count += len(data)
                    else:
                        print(f"通道 {self.channel_id} 数据存储失败")
                else:
                    # 没有数据时短暂休眠
                    self.msleep(10)
                    
        except Exception as e:
            print(f"通道 {self.channel_id} 存储线程异常: {str(e)}")
            if hasattr(self.parent(), 'signals'):
                self.parent().signals.error_occurred.emit(
                    self.channel_id, ErrorCode.PROCESS_CRASH, str(e)
                )
        finally:
            # 清理存储资源
            self.storage_worker.cleanup_storage(self.channel_id)
            self.is_running = False
            print(f"通道 {self.channel_id} 存储线程停止")


class ChannelNetworkThread(ChannelWorkerThread):
    """通道网络线程"""
    
    def __init__(self, channel_id: int, shared_memory: ChannelSharedMemory,
                 network_config: Dict[str, Any], parent=None):
        """
        初始化网络线程
        
        Args:
            channel_id: 通道ID
            shared_memory: 共享内存管理器
            network_config: 网络配置参数
            parent: 父对象
        """
        super().__init__(channel_id, shared_memory, parent)
        self.network_config = network_config
        self.network_worker = NetworkWorker()
        self.sent_count = 0
        
    def run(self):
        """线程主循环"""
        self.is_running = True
        print(f"通道 {self.channel_id} 网络线程启动")
        
        try:
            # 初始化网络连接
            if not self.network_worker.initialize_connection(self.channel_id, self.network_config):
                raise Exception("网络连接初始化失败")
                
            while not self.stop_requested:
                # 从共享内存读取数据
                data, header = self.shared_memory.read_data(max_samples=512)
                
                if len(data) > 0:
                    # 发送数据
                    if self.network_worker.send_data(self.channel_id, data, header):
                        self.sent_count += len(data)
                    else:
                        print(f"通道 {self.channel_id} 网络发送失败")
                else:
                    # 没有数据时短暂休眠
                    self.msleep(20)
                    
        except Exception as e:
            print(f"通道 {self.channel_id} 网络线程异常: {str(e)}")
            if hasattr(self.parent(), 'signals'):
                self.parent().signals.error_occurred.emit(
                    self.channel_id, ErrorCode.PROCESS_CRASH, str(e)
                )
        finally:
            # 清理网络资源
            self.network_worker.cleanup_connection(self.channel_id)
            self.is_running = False
            print(f"通道 {self.channel_id} 网络线程停止")


class ChannelProcessWorker(QObject):
    """通道处理进程Worker主类"""
    
    def __init__(self, channel_config: ChannelMemoryConfig, 
                 process_config: Dict[str, Any], parent=None):
        """
        初始化通道处理进程Worker
        
        Args:
            channel_config: 通道内存配置
            process_config: 进程配置参数
            parent: 父对象
        """
        super().__init__(parent)
        self.channel_config = channel_config
        self.process_config = process_config
        self.channel_id = channel_config.channel_id
        
        # 信号对象
        self.signals = ChannelProcessSignals()
        
        # 共享内存管理器
        self.shared_memory = ChannelSharedMemory(channel_config, self)
        
        # 工作线程
        self.data_thread = None
        self.storage_thread = None
        self.network_thread = None
        
        # 状态标志
        self.is_initialized = False
        self.is_running = False
        
    def initialize(self) -> bool:
        """
        初始化通道处理器
        
        Returns:
            bool: 初始化成功返回True
        """
        try:
            # 附加到共享内存
            if not self.shared_memory.attach_shared_memory():
                print(f"通道 {self.channel_id} 附加共享内存失败")
                return False
            
            # 创建工作线程
            self._create_worker_threads()
            
            self.is_initialized = True
            print(f"通道 {self.channel_id} 处理器初始化成功")
            return True
            
        except Exception as e:
            print(f"通道 {self.channel_id} 初始化异常: {str(e)}")
            return False
    
    def start_processing(self) -> bool:
        """
        启动数据处理
        
        Returns:
            bool: 启动成功返回True
        """
        if not self.is_initialized:
            print(f"通道 {self.channel_id} 未初始化，无法启动")
            return False
            
        try:
            # 设置通道状态为运行
            self.shared_memory.set_channel_status(ChannelStatus.RUNNING)
            
            # 启动工作线程
            if self.data_thread and self.process_config.get('enable_data_processing', True):
                self.data_thread.start()
                
            if self.storage_thread and self.process_config.get('enable_storage', True):
                self.storage_thread.start()
                
            if self.network_thread and self.process_config.get('enable_network', True):
                self.network_thread.start()
            
            self.is_running = True
            self.signals.process_started.emit(self.channel_id)
            print(f"通道 {self.channel_id} 处理器启动成功")
            return True
            
        except Exception as e:
            print(f"通道 {self.channel_id} 启动异常: {str(e)}")
            self.signals.error_occurred.emit(
                self.channel_id, ErrorCode.PROCESS_CRASH, str(e)
            )
            return False
    
    def stop_processing(self) -> bool:
        """
        停止数据处理
        
        Returns:
            bool: 停止成功返回True
        """
        if not self.is_running:
            return True
            
        try:
            # 设置通道状态为停止
            self.shared_memory.set_channel_status(ChannelStatus.STOPPED)
            
            # 停止工作线程
            self._stop_worker_threads()
            
            self.is_running = False
            self.signals.process_stopped.emit(self.channel_id)
            print(f"通道 {self.channel_id} 处理器停止成功")
            return True
            
        except Exception as e:
            print(f"通道 {self.channel_id} 停止异常: {str(e)}")
            return False
    
    def cleanup(self):
        """清理资源"""
        try:
            # 停止处理
            self.stop_processing()
            
            # 分离共享内存
            self.shared_memory.detach_shared_memory()
            
            print(f"通道 {self.channel_id} 资源清理完成")
            
        except Exception as e:
            print(f"通道 {self.channel_id} 清理异常: {str(e)}")
    
    def get_status(self) -> Dict[str, Any]:
        """获取处理器状态信息"""
        try:
            memory_status = self.shared_memory.get_status()
            
            return {
                'channel_id': self.channel_id,
                'is_initialized': self.is_initialized,
                'is_running': self.is_running,
                'channel_status': memory_status.channel_status,
                'error_code': memory_status.error_code,
                'data_count': memory_status.data_count,
                'last_update': memory_status.last_update,
                'threads_status': {
                    'data_thread': self.data_thread.is_running if self.data_thread else False,
                    'storage_thread': self.storage_thread.is_running if self.storage_thread else False,
                    'network_thread': self.network_thread.is_running if self.network_thread else False
                }
            }
        except Exception as e:
            return {
                'channel_id': self.channel_id,
                'error': str(e)
            }
    
    def _create_worker_threads(self):
        """创建工作线程"""
        # 创建数据处理线程
        if self.process_config.get('enable_data_processing', True):
            self.data_thread = ChannelDataProcessThread(
                self.channel_id, 
                self.shared_memory,
                self.process_config.get('data_processing', {}),
                self
            )
        
        # 创建存储线程
        if self.process_config.get('enable_storage', True):
            self.storage_thread = ChannelStorageThread(
                self.channel_id,
                self.shared_memory,
                self.process_config.get('storage', {}),
                self
            )
        
        # 创建网络线程
        if self.process_config.get('enable_network', True):
            self.network_thread = ChannelNetworkThread(
                self.channel_id,
                self.shared_memory,
                self.process_config.get('network', {}),
                self
            )
    
    def _stop_worker_threads(self):
        """停止工作线程"""
        threads = [self.data_thread, self.storage_thread, self.network_thread]
        
        # 请求停止所有线程
        for thread in threads:
            if thread and thread.isRunning():
                thread.request_stop()
        
        # 等待线程结束
        for thread in threads:
            if thread and thread.isRunning():
                thread.wait(5000)  # 等待最多5秒
                if thread.isRunning():
                    print(f"警告: 通道 {self.channel_id} 线程未能正常停止")


def run_channel_process(channel_config: ChannelMemoryConfig, 
                       process_config: Dict[str, Any],
                       stop_event: mp.Event):
    """
    运行通道处理进程的主函数
    
    Args:
        channel_config: 通道内存配置
        process_config: 进程配置参数
        stop_event: 停止事件
    """
    # 创建Qt应用程序实例（如果不存在）
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    
    # 创建通道处理器
    worker = ChannelProcessWorker(channel_config, process_config)
    
    try:
        # 初始化处理器
        if not worker.initialize():
            print(f"通道 {channel_config.channel_id} 处理器初始化失败")
            return
        
        # 启动处理
        if not worker.start_processing():
            print(f"通道 {channel_config.channel_id} 处理器启动失败")
            return
        
        # 主循环
        while not stop_event.is_set():
            app.processEvents()
            time.sleep(0.01)
            
    except KeyboardInterrupt:
        print(f"通道 {channel_config.channel_id} 收到中断信号")
    except Exception as e:
        print(f"通道 {channel_config.channel_id} 进程异常: {str(e)}")
    finally:
        # 清理资源
        worker.cleanup()
        print(f"通道 {channel_config.channel_id} 进程退出")