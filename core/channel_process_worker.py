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
from typing import Optional, List, Dict, Any, Callable, Tuple
from queue import Queue, Empty
from PySide6.QtCore import QObject, QTimer, QThread, Signal
from PySide6.QtWidgets import QApplication
import numpy as np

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
        
        # 连接数据处理器的信号
        self.data_processor.amplitude_data_ready.connect(self._on_amplitude_data_ready)
        self.data_processor.waterfall_data_ready.connect(self._on_waterfall_data_ready)
        self.data_processor.spectrum_data_ready.connect(self._on_spectrum_data_ready)
        self.data_processor.waveform_data_ready.connect(self._on_waveform_data_ready)
        self.data_processor.phase_data_ready.connect(self._on_phase_data_ready)
        self.data_processor.single_spectrum_data_ready.connect(self._on_single_spectrum_data_ready)
        self.data_processor.buffer_status.connect(self._on_buffer_status)
        self.data_processor.error_occurred.connect(self._on_error_occurred)
        
        # 启动数据处理器线程
        self.data_processor.start()
        
    def set_config(self, collect_config=None, store_config=None):
        """
        设置存储配置
        
        Args:
            collect_config: 采集配置
            store_config: 存储配置
        """
        try:
            # 更新配置参数
            if collect_config is not None:
                self.storage_config['collect_config'] = collect_config
            if store_config is not None:
                self.storage_config['store_config'] = store_config
            
            # 如果存储器已经创建，更新其配置
            if hasattr(self, 'storage_worker') and self.storage_worker:
                self.storage_worker.set_config(
                    collect_config=collect_config,
                    store_config=store_config
                )
                print(f"通道 {self.channel_id} 存储器配置已更新")
                
        except Exception as e:
            print(f"通道 {self.channel_id} 设置存储配置异常: {str(e)}")

    def run(self):
        """线程主循环"""
        self.is_running = True
        print(f"通道 {self.channel_id} 数据处理线程启动")
        
        try:
            while not self.stop_requested:
                # 从共享内存读取数据
                data, header = self.shared_memory.read_data(max_samples=2048)
                
                if len(data) > 0:
                    # 将数据转换为正确的格式并传递给数据处理器
                    phase_data, amplitude_data, peaks_result = self._convert_data_format(data, header)
                    
                    if phase_data is not None and amplitude_data is not None and peaks_result is not None:
                        # 设置数据到数据处理器
                        self.data_processor.set_data(phase_data, amplitude_data, peaks_result)
                        self.processed_count += len(data)
                        
                        # 发送处理完成信号
                        if hasattr(self.parent(), 'signals'):
                            self.parent().signals.data_processed.emit(
                                self.channel_id, len(data)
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
            # 停止数据处理器
            self.data_processor.stop()
            self.data_processor.wait()
            self.is_running = False
            print(f"通道 {self.channel_id} 数据处理线程停止")
    
    def set_config(self, collect_config=None, signal_config=None, plot_config=None, where=None):
        """
        设置数据处理配置
        
        Args:
            collect_config: 采集配置
            signal_config: 信号配置  
            plot_config: 绘图配置
            where: 位置选择参数
        """
        try:
            # 更新配置参数
            if collect_config is not None:
                self.process_config['collect_config'] = collect_config
            if signal_config is not None:
                self.process_config['signal_config'] = signal_config
            if plot_config is not None:
                self.process_config['plot_config'] = plot_config
            if where is not None:
                self.process_config['where'] = where
            
            # 如果数据处理器已经创建，更新其配置
            if hasattr(self, 'data_process_worker') and self.data_process_worker:
                self.data_process_worker.set_config(
                    collect_config=collect_config,
                    signal_config=signal_config, 
                    plot_config=plot_config,
                    where=where
                )
                print(f"通道 {self.channel_id} 数据处理器配置已更新")
                
        except Exception as e:
            print(f"通道 {self.channel_id} 设置数据处理配置异常: {str(e)}")

    def _convert_data_format(self, data: List[int], header: DataHeader) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], Optional[Any]]:
        """
        将共享内存数据转换为数据处理器需要的格式
        
        Args:
            data: 原始数据
            header: 数据头信息
            
        Returns:
            Tuple[Optional[np.ndarray], Optional[np.ndarray], Optional[Any]]: (相位数据, 幅值数据, 峰值结果)
        """
        try:
            import numpy as np
            from utils.data import PeaksResult
            
            # 将数据转换为numpy数组
            data_array = np.array(data, dtype=np.float64)
            
            # 假设数据格式为交替的相位和幅值数据
            if len(data_array) % 2 != 0:
                print(f"数据长度不是偶数，无法分离相位和幅值: {len(data_array)}")
                return None, None, None
            
            # 分离相位和幅值数据
            phase_data = data_array[::2].reshape(-1, 1)  # 偶数索引为相位
            amplitude_data = data_array[1::2].reshape(-1, 1)  # 奇数索引为幅值
            
            # 创建简单的峰值结果（这里需要根据实际情况调整）
            peak_indices = np.arange(len(phase_data))  # 简单假设所有点都是峰值
            peaks_result = PeaksResult(
                peak_indices=peak_indices,
                peak_values=amplitude_data.flatten(),
                peak_positions=peak_indices.astype(float)
            )
            
            return phase_data, amplitude_data, peaks_result
            
        except Exception as e:
            print(f"数据格式转换异常: {str(e)}")
            return None, None, None
    
    def _on_amplitude_data_ready(self, data):
        """处理幅值数据就绪信号"""
        try:
            # 将幅值数据写入共享内存的结果区域
            if hasattr(self.shared_memory, 'write_amplitude_data'):
                self.shared_memory.write_amplitude_data(data)
            
            # 通过父对象的信号发送到UI
            if hasattr(self.parent(), 'signals'):
                self.parent().signals.data_processed.emit(
                    self.channel_id, len(data) if hasattr(data, '__len__') else 1
                )
            
            print(f"通道 {self.channel_id} 幅值数据已处理，数据长度: {len(data) if hasattr(data, '__len__') else 'N/A'}")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理幅值数据异常: {str(e)}")
    
    def _on_waterfall_data_ready(self, data):
        """处理瀑布图数据就绪信号"""
        try:
            # 将瀑布图数据写入共享内存的结果区域
            if hasattr(self.shared_memory, 'write_waterfall_data'):
                self.shared_memory.write_waterfall_data(data)
            
            print(f"通道 {self.channel_id} 瀑布图数据已处理")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理瀑布图数据异常: {str(e)}")
    
    def _on_spectrum_data_ready(self, data):
        """处理频谱数据就绪信号"""
        try:
            # 将频谱数据写入共享内存的结果区域
            if hasattr(self.shared_memory, 'write_spectrum_data'):
                self.shared_memory.write_spectrum_data(data)
            
            print(f"通道 {self.channel_id} 频谱数据已处理")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理频谱数据异常: {str(e)}")
    
    def _on_waveform_data_ready(self, data):
        """处理波形数据就绪信号"""
        try:
            # 将波形数据写入共享内存的结果区域
            if hasattr(self.shared_memory, 'write_waveform_data'):
                self.shared_memory.write_waveform_data(data)
            
            print(f"通道 {self.channel_id} 波形数据已处理")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理波形数据异常: {str(e)}")
    
    def _on_phase_data_ready(self, phase_unwrap_unmodified, phase_unwrap_change):
        """处理相位数据就绪信号"""
        try:
            # 将相位数据写入共享内存的结果区域
            if hasattr(self.shared_memory, 'write_phase_data'):
                self.shared_memory.write_phase_data(phase_unwrap_unmodified, phase_unwrap_change)
            
            print(f"通道 {self.channel_id} 相位数据已处理")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理相位数据异常: {str(e)}")
    
    def _on_single_spectrum_data_ready(self, data):
        """处理单点频谱数据就绪信号"""
        try:
            # 将单点频谱数据写入共享内存的结果区域
            if hasattr(self.shared_memory, 'write_single_spectrum_data'):
                self.shared_memory.write_single_spectrum_data(data)
            
            print(f"通道 {self.channel_id} 单点频谱数据已处理")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理单点频谱数据异常: {str(e)}")
    
    def _on_buffer_status(self, buffer_size):
        """处理缓冲区状态信号"""
        try:
            # 更新共享内存中的缓冲区状态信息
            if hasattr(self.shared_memory, 'update_buffer_status'):
                self.shared_memory.update_buffer_status(buffer_size)
            
            # 如果缓冲区过满，发送警告信号
            if buffer_size > 0.8:  # 假设80%为警告阈值
                if hasattr(self.parent(), 'signals'):
                    self.parent().signals.error_occurred.emit(
                        self.channel_id, ErrorCode.PROCESS_ERROR, 
                        f"缓冲区使用率过高: {buffer_size:.1%}"
                    )
            
            print(f"通道 {self.channel_id} 缓冲区状态: {buffer_size:.1%}")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理缓冲区状态异常: {str(e)}")
    
    def _on_error_occurred(self, error_msg):
        """处理错误信号"""
        print(f"通道 {self.channel_id} 数据处理器错误: {error_msg}")
        if hasattr(self.parent(), 'signals'):
            self.parent().signals.error_occurred.emit(
                self.channel_id, ErrorCode.PROCESS_ERROR, error_msg
            )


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
        
        # 连接存储器的信号
        self.storage_worker.data_saved.connect(self._on_data_saved)
        self.storage_worker.error_occurred.connect(self._on_error_occurred)
        self.storage_worker.storage_status.connect(self._on_storage_status)
        
        # 配置存储器
        self._configure_storage_worker()
        
        # 启动存储器线程
        self.storage_worker.start()
        
    def set_config(self, collect_config=None, store_config=None):
        """
        设置存储配置
        
        Args:
            collect_config: 采集配置
            store_config: 存储配置
        """
        try:
            # 更新配置参数
            if collect_config is not None:
                self.storage_config['collect_config'] = collect_config
            if store_config is not None:
                self.storage_config['store_config'] = store_config
            
            # 如果存储器已经创建，更新其配置
            if hasattr(self, 'storage_worker') and self.storage_worker:
                self.storage_worker.set_config(
                    collect_config=collect_config,
                    store_config=store_config
                )
                print(f"通道 {self.channel_id} 存储器配置已更新")
                
        except Exception as e:
            print(f"通道 {self.channel_id} 设置存储配置异常: {str(e)}")
    
    def run(self):
        """线程主循环"""
        self.is_running = True
        print(f"通道 {self.channel_id} 存储线程启动")
        
        try:
            while not self.stop_requested:
                # 从共享内存读取数据
                data, header = self.shared_memory.read_data(max_samples=2048)
                
                if len(data) > 0:
                    # 将数据转换为存储格式并保存
                    storage_data = self._prepare_storage_data(data, header)
                    
                    if storage_data:
                        # 将数据添加到存储队列
                        self.storage_worker.add_data(storage_data)
                        self.stored_count += len(data)
                        
                        # 发送存储完成信号
                        if hasattr(self.parent(), 'signals'):
                            self.parent().signals.data_stored.emit(
                                self.channel_id, len(data)
                            )
                else:
                    # 没有数据时短暂休眠
                    self.msleep(10)
                    
        except Exception as e:
            print(f"通道 {self.channel_id} 存储线程异常: {str(e)}")
            if hasattr(self.parent(), 'signals'):
                self.parent().signals.error_occurred.emit(
                    self.channel_id, ErrorCode.STORAGE_ERROR, str(e)
                )
        finally:
            # 停止存储器
            self.storage_worker.stop()
            self.storage_worker.wait()
            self.is_running = False
            print(f"通道 {self.channel_id} 存储线程停止")
    
    def _configure_storage_worker(self):
        """配置存储器"""
        try:
            # 设置存储路径
            storage_path = self.storage_config.get('storage_path', f'./data/channel_{self.channel_id}')
            self.storage_worker.set_storage_path(storage_path)
            
            # 设置存储格式
            storage_format = self.storage_config.get('format', 'hdf5')
            self.storage_worker.set_storage_format(storage_format)
            
            # 设置文件大小限制
            max_file_size = self.storage_config.get('max_file_size_mb', 100)
            self.storage_worker.set_max_file_size(max_file_size)
            
            # 设置压缩选项
            compression = self.storage_config.get('compression', True)
            self.storage_worker.set_compression(compression)
            
            # 设置其他配置
            if 'buffer_size' in self.storage_config:
                self.storage_worker.set_buffer_size(self.storage_config['buffer_size'])
                
        except Exception as e:
            print(f"配置存储器异常: {str(e)}")
    
    def _prepare_storage_data(self, data: List[int], header: DataHeader) -> Optional[Dict[str, Any]]:
        """
        准备存储数据
        
        Args:
            data: 原始数据
            header: 数据头信息
            
        Returns:
            Optional[Dict[str, Any]]: 准备好的存储数据
        """
        try:
            import numpy as np
            from datetime import datetime
            
            # 创建存储数据结构
            storage_data = {
                'channel_id': self.channel_id,
                'timestamp': datetime.now().isoformat(),
                'sample_rate': header.sample_rate if header else 1000000,  # 默认1MHz
                'data_type': 'raw_iq',
                'data': np.array(data, dtype=np.complex64),  # 假设是IQ数据
                'metadata': {
                    'sequence_number': header.sequence_number if header else 0,
                    'data_length': len(data),
                    'processing_flags': header.processing_flags if header else 0,
                    'error_flags': header.error_flags if header else 0
                }
            }
            
            return storage_data
            
        except Exception as e:
            print(f"准备存储数据异常: {str(e)}")
            return None
    
    def _on_data_saved(self, file_path, data_count):
        """处理数据保存完成信号"""
        print(f"通道 {self.channel_id} 数据已保存到: {file_path}, 数据量: {data_count}")
        
    def _on_error_occurred(self, error_msg):
        """处理存储错误信号"""
        print(f"通道 {self.channel_id} 存储器错误: {error_msg}")
        if hasattr(self.parent(), 'signals'):
            self.parent().signals.error_occurred.emit(
                self.channel_id, ErrorCode.STORAGE_ERROR, error_msg
            )
    
    def _on_storage_status(self, status_info):
        """处理存储状态信号"""
        try:
            # 更新共享内存中的存储状态信息
            if hasattr(self.shared_memory, 'update_storage_status'):
                self.shared_memory.update_storage_status(status_info)
            
            # 检查存储状态并发送相应信号
            if isinstance(status_info, dict):
                # 检查磁盘空间
                if 'disk_space_left' in status_info and status_info['disk_space_left'] < 0.1:  # 小于10%
                    if hasattr(self.parent(), 'signals'):
                        self.parent().signals.error_occurred.emit(
                            self.channel_id, ErrorCode.STORAGE_ERROR, 
                            f"磁盘空间不足: {status_info['disk_space_left']:.1%}"
                        )
                
                # 检查写入速度
                if 'write_speed' in status_info:
                    print(f"通道 {self.channel_id} 存储写入速度: {status_info['write_speed']:.2f} MB/s")
                
                # 检查文件数量
                if 'file_count' in status_info:
                    print(f"通道 {self.channel_id} 已存储文件数: {status_info['file_count']}")
            
            print(f"通道 {self.channel_id} 存储状态已更新: {status_info}")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理存储状态异常: {str(e)}")


class ChannelNetworkThread(ChannelWorkerThread):
    """通道网络传输线程"""
    
    def __init__(self, channel_id: int, shared_memory: ChannelSharedMemory, 
                 network_config: Dict[str, Any], parent=None):
        """
        初始化网络传输线程
        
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
        
        # 连接网络器的信号
        self.network_worker.data_sent.connect(self._on_data_sent)
        self.network_worker.connection_status_changed.connect(self._on_connection_status_changed)
        self.network_worker.error_occurred.connect(self._on_error_occurred)
        self.network_worker.network_stats.connect(self._on_network_stats)
        
        # 配置网络器
        self._configure_network_worker()
        
        # 启动网络器线程
        self.network_worker.start()
        
    def set_config(self, collect_config=None, network_config=None, store_config=None):
        """
        设置网络配置
        
        Args:
            collect_config: 采集配置
            network_config: 网络配置
            store_config: 存储配置
        """
        try:
            # 更新配置参数
            if collect_config is not None:
                self.network_config['collect_config'] = collect_config
            if network_config is not None:
                self.network_config['network_config'] = network_config
            if store_config is not None:
                self.network_config['store_config'] = store_config
            
            # 如果网络器已经创建，更新其配置
            if hasattr(self, 'network_worker') and self.network_worker:
                self.network_worker.set_config(
                    collect_config=collect_config,
                    network_config=network_config,
                    store_config=store_config
                )
                print(f"通道 {self.channel_id} 网络器配置已更新")
                
        except Exception as e:
            print(f"通道 {self.channel_id} 设置网络配置异常: {str(e)}")
    
    def run(self):
        """线程主循环"""
        self.is_running = True
        print(f"通道 {self.channel_id} 网络传输线程启动")
        
        try:
            while not self.stop_requested:
                # 从共享内存读取数据
                data, header = self.shared_memory.read_data(max_samples=1024)
                
                if len(data) > 0:
                    # 将数据转换为网络传输格式并发送
                    network_data = self._prepare_network_data(data, header)
                    
                    if network_data:
                        # 将数据添加到发送队列
                        self.network_worker.send_data(network_data)
                        self.sent_count += len(data)
                        
                        # 发送传输完成信号
                        if hasattr(self.parent(), 'signals'):
                            self.parent().signals.data_sent.emit(
                                self.channel_id, len(data)
                            )
                else:
                    # 没有数据时短暂休眠
                    self.msleep(5)
                    
        except Exception as e:
            print(f"通道 {self.channel_id} 网络传输线程异常: {str(e)}")
            if hasattr(self.parent(), 'signals'):
                self.parent().signals.error_occurred.emit(
                    self.channel_id, ErrorCode.NETWORK_ERROR, str(e)
                )
        finally:
            # 停止网络器
            self.network_worker.stop()
            self.network_worker.wait()
            self.is_running = False
            print(f"通道 {self.channel_id} 网络传输线程停止")
    
    def _configure_network_worker(self):
        """配置网络器"""
        try:
            # 设置服务器地址和端口
            server_host = self.network_config.get('server_host', 'localhost')
            server_port = self.network_config.get('server_port', 8080)
            self.network_worker.set_server_address(server_host, server_port)
            
            # 设置协议类型
            protocol = self.network_config.get('protocol', 'tcp')
            self.network_worker.set_protocol(protocol)
            
            # 设置连接超时
            timeout = self.network_config.get('timeout', 30)
            self.network_worker.set_timeout(timeout)
            
            # 设置重连参数
            max_retries = self.network_config.get('max_retries', 3)
            retry_interval = self.network_config.get('retry_interval', 5)
            self.network_worker.set_retry_params(max_retries, retry_interval)
            
            # 设置数据格式
            data_format = self.network_config.get('data_format', 'json')
            self.network_worker.set_data_format(data_format)
            
            # 设置压缩选项
            compression = self.network_config.get('compression', False)
            self.network_worker.set_compression(compression)
            
            # 设置其他配置
            if 'buffer_size' in self.network_config:
                self.network_worker.set_buffer_size(self.network_config['buffer_size'])
                
            if 'batch_size' in self.network_config:
                self.network_worker.set_batch_size(self.network_config['batch_size'])
                
        except Exception as e:
            print(f"配置网络器异常: {str(e)}")
    
    def _prepare_network_data(self, data: List[int], header: DataHeader) -> Optional[Dict[str, Any]]:
        """
        准备网络传输数据
        
        Args:
            data: 原始数据
            header: 数据头信息
            
        Returns:
            Optional[Dict[str, Any]]: 准备好的网络数据
        """
        try:
            import numpy as np
            from datetime import datetime
            
            # 创建网络传输数据结构
            network_data = {
                'channel_id': self.channel_id,
                'timestamp': datetime.now().isoformat(),
                'sequence_number': header.sequence_number if header else 0,
                'sample_rate': header.sample_rate if header else 1000000,
                'data_type': 'raw_samples',
                'data_length': len(data),
                'data': data,  # 原始数据列表
                'metadata': {
                    'processing_flags': header.processing_flags if header else 0,
                    'error_flags': header.error_flags if header else 0,
                    'checksum': sum(data) % 65536  # 简单校验和
                }
            }
            
            return network_data
            
        except Exception as e:
            print(f"准备网络数据异常: {str(e)}")
            return None
    
    def _on_data_sent(self, data_size, destination):
        """处理数据发送完成信号"""
        print(f"通道 {self.channel_id} 数据已发送到: {destination}, 数据量: {data_size} 字节")
        
    def _on_connection_status_changed(self, connected, address):
        """处理连接状态变化信号"""
        status = "已连接" if connected else "已断开"
        print(f"通道 {self.channel_id} 网络连接状态: {status} ({address})")
        
        if hasattr(self.parent(), 'signals'):
            self.parent().signals.network_status_changed.emit(
                self.channel_id, connected, address
            )
    
    def _on_error_occurred(self, error_msg):
        """处理网络错误信号"""
        print(f"通道 {self.channel_id} 网络器错误: {error_msg}")
        if hasattr(self.parent(), 'signals'):
            self.parent().signals.error_occurred.emit(
                self.channel_id, ErrorCode.NETWORK_ERROR, error_msg
            )
    
    def _on_network_stats(self, stats):
        """处理网络统计信号"""
        try:
            # 更新共享内存中的网络统计信息
            if hasattr(self.shared_memory, 'update_network_stats'):
                self.shared_memory.update_network_stats(stats)
            
            # 检查网络统计并发送相应信号
            if isinstance(stats, dict):
                # 检查发送速度
                if 'send_speed' in stats:
                    print(f"通道 {self.channel_id} 网络发送速度: {stats['send_speed']:.2f} KB/s")
                
                # 检查连接状态
                if 'connection_count' in stats:
                    print(f"通道 {self.channel_id} 活跃连接数: {stats['connection_count']}")
                
                # 检查发送失败率
                if 'error_rate' in stats and stats['error_rate'] > 0.1:  # 错误率超过10%
                    if hasattr(self.parent(), 'signals'):
                        self.parent().signals.error_occurred.emit(
                            self.channel_id, ErrorCode.NETWORK_ERROR, 
                            f"网络发送错误率过高: {stats['error_rate']:.1%}"
                        )
                
                # 检查数据包丢失率
                if 'packet_loss' in stats and stats['packet_loss'] > 0.05:  # 丢包率超过5%
                    print(f"通道 {self.channel_id} 网络丢包率: {stats['packet_loss']:.1%}")
                
                # 检查延迟
                if 'latency' in stats and stats['latency'] > 100:  # 延迟超过100ms
                    print(f"通道 {self.channel_id} 网络延迟: {stats['latency']:.1f}ms")
            
            print(f"通道 {self.channel_id} 网络统计已更新: {stats}")
        except Exception as e:
            print(f"通道 {self.channel_id} 处理网络统计异常: {str(e)}")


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