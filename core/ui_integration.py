"""
多通道数据采集系统的UI集成接口

该模块提供主界面与多进程数据采集系统的集成功能，包括：
- 多进程系统的初始化和管理
- 通道数据的实时读取和显示
- 用户界面控制接口
- 状态监控和错误处理
"""

from typing import Dict, Any, Optional, List, Callable
from PySide6.QtCore import QObject, QTimer, Signal

from .shared_memory_manager import  MultiChannelSharedMemoryManager
from .shared_memory_structure import (
    ChannelMemoryConfig)
from .process_communication import ProcessCommunicationManager

# 根据系统类型选择设备适配器
import platform
if platform.system().lower() == 'darwin':  # macOS
    from .mock_device_adapter import MockMultiProcessDeviceAdapter as MultiProcessDeviceAdapter
else:
    from .device_adapter import MultiProcessDeviceAdapter


class UIIntegrationSignals(QObject):
    """UI集成信号类"""
    system_started = Signal()
    system_stopped = Signal()
    channel_data_updated = Signal(int, list, dict)  # channel_id, data, header_info
    channel_status_changed = Signal(int, int)  # channel_id, status
    system_error_occurred = Signal(str)  # error_message


class MultiProcessDataSystem(QObject):
    """多进程数据采集系统主控制器"""
    
    def __init__(self, parent=None):
        """
        初始化多进程数据采集系统
        
        Args:
            parent: 父对象
        """
        super().__init__(parent)
        
        # 信号对象
        self.signals = UIIntegrationSignals()
        
        # 系统配置
        self.channel_count = 2
        self.buffer_size_kb = 100
        self.data_type = 'int16'
        self.sample_rate = 10000
        
        # 核心组件
        self.memory_manager = None
        self.communication_manager = None
        self.device_adapter = None  # 设备适配器
        self.ui_data_reader = None
        
        # 通道配置
        self.channel_configs = {}
        self.process_configs = {}
        
        # 系统状态
        self.is_initialized = False
        self.is_running = False
        self.current_channel = 1
        
        # 数据缓存
        self.channel_data_cache = {}
        
    def initialize_system(self, system_config: Dict[str, Any]) -> bool:
        """
        初始化多进程数据采集系统
        
        Args:
            system_config: 系统配置参数
            
        Returns:
            bool: 初始化成功返回True
        """
        try:
            # 更新配置
            self._update_system_config(system_config)
            
            # 创建通道配置
            self._create_channel_configs()
            
            # 初始化共享内存管理器
            self.memory_manager = MultiChannelSharedMemoryManager(
                list(self.channel_configs.values()), self
            )
            
            if not self.memory_manager.initialize_all_channels():
                raise Exception("共享内存初始化失败")
            
            # 初始化设备适配器
            self.device_adapter = MultiProcessDeviceAdapter(self)
            if not self.device_adapter.initialize(system_config):
                raise Exception("设备适配器初始化失败")
            
            # 初始化进程通信管理器
            self.communication_manager = ProcessCommunicationManager(self)
            
            # 初始化通道通信
            for channel_id in range(1, self.channel_count + 1):
                if not self.communication_manager.initialize_channel_communication(
                    channel_id, 
                    self.channel_configs[channel_id],
                    self.process_configs[channel_id]
                ):
                    raise Exception(f"通道 {channel_id} 通信初始化失败")
            
            # 连接信号
            self._connect_signals()
            
            # 创建UI数据读取器
            self.ui_data_reader = UIDataReader(self, self)
            
            self.is_initialized = True
            print("多进程数据采集系统初始化成功")
            return True
            
        except Exception as e:
            print(f"系统初始化失败: {str(e)}")
            self.signals.system_error_occurred.emit(f"系统初始化失败: {str(e)}")
            return False
    
    def start_system(self, system_config: Optional[Dict[str, Any]] = None) -> bool:
        """
        启动多进程数据采集系统
        
        Args:
            system_config: 系统配置参数，如果系统未初始化则必须提供
            
        Returns:
            bool: 启动成功返回True
        """
        # 如果系统未初始化，先进行初始化
        if not self.is_initialized:
            if system_config is None:
                self.signals.system_error_occurred.emit("系统未初始化且未提供配置参数")
                return False
            
            # 调用初始化方法
            if not self.initialize_system(system_config):
                return False
            
        if self.is_running:
            return True
            
        try:
            # 启动设备适配器（PCIe7820设备在主进程中运行）
            if not self.device_adapter.start_acquisition():
                raise Exception("设备适配器启动失败")
            
            # 启动所有通道进程
            if not self.communication_manager.start_all_processes():
                raise Exception("启动通道进程失败")
            
            # 启动所有通道的数据采集
            if not self.memory_manager.start_all_channels():
                raise Exception("启动通道数据采集失败")
            
            # 启动UI数据读取器
            if self.ui_data_reader:
                self.ui_data_reader.start_reading()
            
            self.is_running = True
            self.signals.system_started.emit()
            print("多进程数据采集系统启动成功")
            return True
            
        except Exception as e:
            print(f"系统启动失败: {str(e)}")
            self.signals.system_error_occurred.emit(f"系统启动失败: {str(e)}")
            return False
    
    def stop_system(self) -> bool:
        """
        停止多进程数据采集系统
        
        Returns:
            bool: 停止成功返回True
        """
        if not self.is_running:
            return True
            
        try:
            # 停止UI数据读取器
            if self.ui_data_reader:
                self.ui_data_reader.stop_reading()
            
            # 停止设备适配器
            if self.device_adapter:
                self.device_adapter.stop_acquisition()
            
            # 停止所有通道的数据采集
            if self.memory_manager:
                self.memory_manager.stop_all_channels()
            
            # 停止所有通道进程
            if self.communication_manager:
                self.communication_manager.stop_all_processes()
            
            self.is_running = False
            self.signals.system_stopped.emit()
            print("多进程数据采集系统停止成功")
            return True
            
        except Exception as e:
            print(f"系统停止失败: {str(e)}")
            self.signals.system_error_occurred.emit(f"系统停止失败: {str(e)}")
            return False
    
    def cleanup_system(self):
        """清理系统资源"""
        try:
            # 停止系统
            self.stop_system()
            
            # 清理设备适配器
            if self.device_adapter:
                self.device_adapter.cleanup()
            
            # 清理通信管理器
            if self.communication_manager:
                self.communication_manager.cleanup()
            
            # 清理内存管理器
            if self.memory_manager:
                self.memory_manager.cleanup_all_channels()
            
            # 清理数据缓存
            self.channel_data_cache.clear()
            
            self.is_initialized = False
            print("多进程数据采集系统清理完成")
            
        except Exception as e:
            print(f"系统清理异常: {str(e)}")
    
    def switch_channel(self, channel_id: int) -> bool:
        """
        切换当前显示通道
        
        Args:
            channel_id: 目标通道ID
            
        Returns:
            bool: 切换成功返回True
        """
        if channel_id < 1 or channel_id > self.channel_count:
            return False
            
        if channel_id == self.current_channel:
            return True
            
        try:
            self.current_channel = channel_id
            
            # 更新UI数据读取器的目标通道
            if self.ui_data_reader:
                self.ui_data_reader.set_target_channel(channel_id)
            
            print(f"切换到通道 {channel_id}")
            return True
            
        except Exception as e:
            print(f"切换通道失败: {str(e)}")
            return False
    
    def get_channel_data(self, channel_id: int, max_samples: int = -1) -> tuple:
        """
        获取指定通道的数据
        
        Args:
            channel_id: 通道ID
            max_samples: 最大样本数
            
        Returns:
            tuple: (data_list, header_dict)
        """
        if not self.is_initialized or channel_id not in self.channel_configs:
            return [], {}
            
        try:
            channel_memory = self.memory_manager.get_channel_memory(channel_id)
            if channel_memory:
                data, header = channel_memory.read_data(max_samples)
                header_dict = {
                    'timestamp': header.timestamp,
                    'sample_rate': header.sample_rate,
                    'channel_id': header.channel_id,
                    'data_length': header.data_length
                }
                return data, header_dict
            else:
                return [], {}
                
        except Exception as e:
            print(f"获取通道 {channel_id} 数据失败: {str(e)}")
            return [], {}
    
    def get_system_status(self) -> Dict[str, Any]:
        """获取系统状态信息"""
        try:
            status = {
                'is_initialized': self.is_initialized,
                'is_running': self.is_running,
                'current_channel': self.current_channel,
                'channel_count': self.channel_count,
                'channels': {}
            }
            
            if self.memory_manager:
                channel_status = self.memory_manager.get_all_channel_status()
                for channel_id, channel_stat in channel_status.items():
                    if channel_stat:
                        status['channels'][channel_id] = {
                            'status': channel_stat.channel_status,
                            'error_code': channel_stat.error_code,
                            'data_count': channel_stat.data_count,
                            'last_update': channel_stat.last_update
                        }
            
            return status
            
        except Exception as e:
            return {'error': str(e)}
    
    def update_channel_config(self, channel_id: int, config_updates: Dict[str, Any]) -> bool:
        """
        更新通道配置
        
        Args:
            channel_id: 通道ID
            config_updates: 配置更新
            
        Returns:
            bool: 更新成功返回True
        """
        try:
            if self.communication_manager:
                return self.communication_manager.update_channel_config(
                    channel_id, config_updates
                )
            return False
        except Exception as e:
            print(f"更新通道 {channel_id} 配置失败: {str(e)}")
            return False
    
    def _update_system_config(self, config: Dict[str, Any]):
        """更新系统配置"""
        self.channel_count = config.get('channel_count', 2)
        self.buffer_size_kb = config.get('buffer_size_kb', 100)
        self.data_type = config.get('data_type', 'int16')
        self.sample_rate = config.get('sample_rate', 10000)
    
    def _create_channel_configs(self):
        """创建通道配置"""
        for channel_id in range(1, self.channel_count + 1):
            # 创建通道内存配置
            self.channel_configs[channel_id] = ChannelMemoryConfig(
                channel_id=channel_id,
                buffer_size_kb=self.buffer_size_kb,
                data_type=self.data_type
            )
            
            # 创建进程配置
            self.process_configs[channel_id] = {
                'enable_data_processing': True,
                'enable_storage': True,
                'enable_network': True,
                'data_processing': {
                    'enable_filtering': True,
                    'enable_calibration': True,
                    'enable_phase_extraction': True
                },
                'storage': {
                    'enable_file_storage': True,
                    'storage_path': f'/tmp/channel_{channel_id}_data',
                    'file_format': 'binary'
                },
                'network': {
                    'enable_tcp_server': True,
                    'tcp_port': 8000 + channel_id,
                    'enable_udp_broadcast': False
                }
            }
    
    def _connect_signals(self):
        """连接信号槽"""
        if self.communication_manager:
            self.communication_manager.process_status_changed.connect(
                self.signals.channel_status_changed
            )
            self.communication_manager.process_error_occurred.connect(
                self._handle_process_error
            )
    
    def _handle_process_error(self, channel_id: int, error_code: int, message: str):
        """处理进程错误"""
        error_msg = f"通道 {channel_id} 错误 (代码: {error_code}): {message}"
        print(error_msg)
        self.signals.system_error_occurred.emit(error_msg)


class UIDataReader(QObject):
    """UI数据读取器"""
    
    def __init__(self, data_system: MultiProcessDataSystem, parent=None):
        """
        初始化UI数据读取器
        
        Args:
            data_system: 数据系统引用
            parent: 父对象
        """
        super().__init__(parent)
        self.data_system = data_system
        self.target_channel = 1
        self.is_reading = False
        
        # 创建定时器
        self.read_timer = QTimer(self)
        self.read_timer.timeout.connect(self._read_channel_data)
        self.read_timer.setInterval(50)  # 20Hz刷新率
        
    def start_reading(self):
        """启动数据读取"""
        if not self.is_reading:
            self.is_reading = True
            self.read_timer.start()
            print("UI数据读取器启动")
    
    def stop_reading(self):
        """停止数据读取"""
        if self.is_reading:
            self.is_reading = False
            self.read_timer.stop()
            print("UI数据读取器停止")
    
    def set_target_channel(self, channel_id: int):
        """设置目标读取通道"""
        self.target_channel = channel_id
    
    def _read_channel_data(self):
        """读取通道数据"""
        try:
            if not self.data_system.is_running:
                return
                
            # 读取当前通道数据
            data, header_info = self.data_system.get_channel_data(
                self.target_channel, max_samples=1024
            )
            
            if len(data) > 0:
                # 发送数据更新信号
                self.data_system.signals.channel_data_updated.emit(
                    self.target_channel, data, header_info
                )
                
        except Exception as e:
            print(f"UI数据读取异常: {str(e)}")