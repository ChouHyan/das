#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
模拟设备适配器模块
用于在不支持PCIe7820设备的系统上测试多进程架构
"""

import time
import threading
import random
from typing import Dict, Any, Optional
import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal, QMutex, QMutexLocker, QThread

from .shared_memory_manager import MultiChannelSharedMemoryManager, ChannelSharedMemory
from .shared_memory_structure import ChannelMemoryConfig, DataHeader, ChannelStatus
from utils.logger import get_logger

logger = get_logger(__name__)


class MockCollectWorker(QThread):
    """模拟数据采集工作线程"""
    
    data_ready = Signal(np.ndarray, int)  # 数据就绪信号
    error_occurred = Signal(str)  # 错误发生信号
    
    def __init__(self, config: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.config = config
        self.is_collecting = False
        self.sample_rate = config.get('scan_rate', 2000)
        self.channel_count = config.get('channel_count', 2)
        self.batch_size = config.get('batch_size', 1000)
        
    def start_collecting(self):
        """开始采集"""
        self.is_collecting = True
        self.start()
        
    def stop_collecting(self):
        """停止采集"""
        self.is_collecting = False
        self.wait()
        
    def run(self):
        """运行采集循环"""
        logger.info("模拟数据采集开始")
        
        while self.is_collecting:
            try:
                # 生成模拟数据
                data = self._generate_mock_data()
                
                # 发出数据信号
                self.data_ready.emit(data, len(data))
                
                # 根据采样率计算延时
                delay = self.batch_size / self.sample_rate
                time.sleep(delay)
                
            except Exception as e:
                logger.error(f"模拟数据采集异常: {str(e)}")
                self.error_occurred.emit(str(e))
                break
        
        logger.info("模拟数据采集结束")
    
    def _generate_mock_data(self) -> np.ndarray:
        """生成模拟数据"""
        # 生成多通道交错的模拟数据
        total_points = self.batch_size * self.channel_count
        
        # 生成基础信号（正弦波 + 噪声）
        t = np.linspace(0, self.batch_size / self.sample_rate, self.batch_size)
        
        data = []
        for ch in range(self.channel_count):
            # 每个通道不同频率的正弦波
            freq = 50 + ch * 25  # 50Hz, 75Hz, ...
            amplitude = 1000 + ch * 500  # 不同幅度
            
            # 正弦波 + 随机噪声
            signal = amplitude * np.sin(2 * np.pi * freq * t)
            noise = np.random.normal(0, 50, len(t))  # 噪声
            channel_data = signal + noise
            
            data.extend(channel_data.astype(np.int16))
        
        return np.array(data, dtype=np.int16)


class MockDeviceManager(QObject):
    """模拟设备管理器"""
    
    work_status_changed = Signal(object)
    init_status_changed = Signal(object)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.config = {}
        self.collect_worker: Optional[MockCollectWorker] = None
        self.is_initialized = False
        self.is_acquiring = False
        
    def set_config(self, config: Dict[str, Any]):
        """设置配置"""
        self.config.update(config)
        logger.info("模拟设备配置已更新")
        
    def initialize(self) -> bool:
        """初始化设备"""
        try:
            logger.info("初始化模拟设备")
            self.is_initialized = True
            return True
        except Exception as e:
            logger.error(f"模拟设备初始化失败: {str(e)}")
            return False
    
    def start_acquisition(self) -> bool:
        """开始采集"""
        if not self.is_initialized:
            logger.warning("模拟设备未初始化")
            return False
            
        try:
            # 创建采集工作线程
            self.collect_worker = MockCollectWorker(self.config, self)
            self.collect_worker.start_collecting()
            
            self.is_acquiring = True
            logger.info("模拟设备采集已启动")
            return True
            
        except Exception as e:
            logger.error(f"模拟设备采集启动失败: {str(e)}")
            return False
    
    def stop_acquisition(self) -> bool:
        """停止采集"""
        try:
            if self.collect_worker:
                self.collect_worker.stop_collecting()
                self.collect_worker = None
                
            self.is_acquiring = False
            logger.info("模拟设备采集已停止")
            return True
            
        except Exception as e:
            logger.error(f"模拟设备采集停止失败: {str(e)}")
            return False
    
    def close_device(self) -> bool:
        """关闭设备"""
        try:
            if self.is_acquiring:
                self.stop_acquisition()
                
            self.is_initialized = False
            logger.info("模拟设备已关闭")
            return True
            
        except Exception as e:
            logger.error(f"模拟设备关闭失败: {str(e)}")
            return False


class MockDeviceDataBridge(QObject):
    """模拟设备数据桥接器"""
    
    data_bridged = Signal(int, int)  # channel_id, data_count
    bridge_error = Signal(str)  # error_message
    
    def __init__(self, device_manager: MockDeviceManager, 
                 memory_manager: MultiChannelSharedMemoryManager, 
                 parent=None):
        super().__init__(parent)
        
        self.device_manager = device_manager
        self.memory_manager = memory_manager
        self.is_bridging = False
        self.mutex = QMutex()
        
        # 数据分发配置
        self.channel_mapping = {}
        
    def configure_channel_mapping(self, mapping: Dict[int, int]):
        """配置通道映射关系"""
        with QMutexLocker(self.mutex):
            self.channel_mapping = mapping.copy()
            logger.info(f"模拟设备通道映射已配置: {self.channel_mapping}")
    
    def start_bridging(self) -> bool:
        """开始数据桥接"""
        with QMutexLocker(self.mutex):
            if self.is_bridging:
                logger.warning("模拟数据桥接已在运行")
                return True
                
            # 连接设备管理器的数据信号
            if self.device_manager.collect_worker:
                self.device_manager.collect_worker.data_ready.connect(
                    self._on_device_data_received
                )
                
            self.is_bridging = True
            logger.info("模拟设备数据桥接已启动")
            return True
    
    def stop_bridging(self):
        """停止数据桥接"""
        with QMutexLocker(self.mutex):
            # 断开数据信号连接
            if self.device_manager.collect_worker:
                try:
                    self.device_manager.collect_worker.data_ready.disconnect(
                        self._on_device_data_received
                    )
                except:
                    pass
                    
            self.is_bridging = False
            logger.info("模拟设备数据桥接已停止")
    
    def _on_device_data_received(self, data: np.ndarray, points_count: int):
        """处理设备数据接收事件"""
        if not self.is_bridging:
            return
            
        try:
            self._distribute_data_to_channels(data, points_count)
        except Exception as e:
            logger.error(f"模拟数据桥接处理异常: {str(e)}")
            self.bridge_error.emit(str(e))
    
    def _distribute_data_to_channels(self, data: np.ndarray, points_count: int):
        """将数据分发到各个通道的共享内存"""
        num_channels = len(self.channel_mapping)
        if num_channels == 0:
            return
            
        points_per_channel = points_count // num_channels
        
        for device_channel, memory_channel in self.channel_mapping.items():
            try:
                # 提取对应通道的数据
                channel_data = self._extract_channel_data(
                    data, device_channel, num_channels, points_per_channel
                )
                
                # 写入共享内存
                self._write_to_shared_memory(memory_channel, channel_data)
                
                # 发出数据桥接信号
                self.data_bridged.emit(memory_channel, len(channel_data))
                
            except Exception as e:
                logger.error(f"通道 {memory_channel} 模拟数据分发失败: {str(e)}")
    
    def _extract_channel_data(self, data: np.ndarray, channel_index: int, 
                            num_channels: int, points_per_channel: int) -> np.ndarray:
        """从多通道交错数据中提取指定通道的数据"""
        channel_data = data[channel_index::num_channels]
        return channel_data[:points_per_channel]
    
    def _write_to_shared_memory(self, channel_id: int, data: np.ndarray):
        """将数据写入指定通道的共享内存"""
        channel_memory = self.memory_manager.get_channel_memory(channel_id)
        if not channel_memory:
            logger.error(f"通道 {channel_id} 共享内存不存在")
            return
            
        # 创建数据头
        header = DataHeader(
            timestamp=time.time(),
            sample_rate=self.device_manager.config.get('scan_rate', 2000),
            channel_id=channel_id,
            data_length=len(data),
            data_type='int16',
            reserved=0
        )
        
        # 写入数据
        success = channel_memory.write_data(data, header)
        if not success:
            logger.warning(f"通道 {channel_id} 模拟数据写入失败")


class MockMultiProcessDeviceAdapter(QObject):
    """模拟多进程设备适配器"""
    
    adapter_started = Signal()
    adapter_stopped = Signal()
    adapter_error = Signal(str)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        
        # 核心组件
        self.device_manager: Optional[MockDeviceManager] = None
        self.memory_manager: Optional[MultiChannelSharedMemoryManager] = None
        self.data_bridge: Optional[MockDeviceDataBridge] = None
        
        # 状态标志
        self.is_initialized = False
        self.is_running = False
        
        # 配置参数
        self.adapter_config = {}
        self.channel_configs = {}
        
    def initialize(self, system_config: Dict[str, Any]) -> bool:
        """初始化适配器"""
        try:
            logger.info("开始初始化模拟多进程设备适配器")
            
            # 保存配置
            self.adapter_config = system_config.copy()
            
            # 初始化模拟设备管理器
            self.device_manager = MockDeviceManager()
            
            # 配置设备参数
            device_config = system_config.get('device', {})
            if device_config:
                self.device_manager.set_config(device_config)
            
            # 初始化设备
            if not self.device_manager.initialize():
                raise Exception("模拟设备初始化失败")
            
            # 创建通道配置
            self._create_channel_configs(system_config)
            
            # 初始化共享内存管理器
            self.memory_manager = MultiChannelSharedMemoryManager(
                list(self.channel_configs.values())
            )
            
            if not self.memory_manager.initialize_all_channels():
                raise Exception("共享内存初始化失败")
            
            # 创建数据桥接器
            self.data_bridge = MockDeviceDataBridge(
                self.device_manager, self.memory_manager, self
            )
            
            # 配置通道映射
            channel_mapping = self._create_channel_mapping(system_config)
            self.data_bridge.configure_channel_mapping(channel_mapping)
            
            # 连接信号
            self._connect_signals()
            
            self.is_initialized = True
            logger.info("模拟多进程设备适配器初始化成功")
            return True
            
        except Exception as e:
            logger.error(f"模拟设备适配器初始化失败: {str(e)}")
            self.adapter_error.emit(str(e))
            return False
    
    def start_acquisition(self) -> bool:
        """开始数据采集"""
        if not self.is_initialized:
            logger.error("模拟适配器未初始化，无法启动采集")
            return False
            
        if self.is_running:
            logger.warning("模拟适配器已在运行")
            return True
            
        try:
            # 启动数据桥接
            if not self.data_bridge.start_bridging():
                raise Exception("模拟数据桥接启动失败")
            
            # 设置所有通道状态为运行
            self.memory_manager.start_all_channels()
            
            # 启动设备采集
            if not self.device_manager.start_acquisition():
                raise Exception("模拟设备采集启动失败")
            
            self.is_running = True
            self.adapter_started.emit()
            logger.info("模拟多进程设备适配器启动成功")
            return True
            
        except Exception as e:
            logger.error(f"模拟设备适配器启动失败: {str(e)}")
            self.adapter_error.emit(str(e))
            return False
    
    def stop_acquisition(self) -> bool:
        """停止数据采集"""
        if not self.is_running:
            logger.warning("模拟适配器未在运行")
            return True
            
        try:
            # 停止设备采集
            self.device_manager.stop_acquisition()
            
            # 停止数据桥接
            self.data_bridge.stop_bridging()
            
            # 设置所有通道状态为停止
            self.memory_manager.stop_all_channels()
            
            self.is_running = False
            self.adapter_stopped.emit()
            logger.info("模拟多进程设备适配器停止成功")
            return True
            
        except Exception as e:
            logger.error(f"模拟设备适配器停止失败: {str(e)}")
            self.adapter_error.emit(str(e))
            return False
    
    def cleanup(self):
        """清理适配器资源"""
        try:
            # 停止采集
            if self.is_running:
                self.stop_acquisition()
            
            # 关闭设备
            if self.device_manager:
                self.device_manager.close_device()
            
            # 清理共享内存
            if self.memory_manager:
                self.memory_manager.cleanup_all_channels()
            
            self.is_initialized = False
            logger.info("模拟多进程设备适配器清理完成")
            
        except Exception as e:
            logger.error(f"模拟设备适配器清理异常: {str(e)}")
    
    def get_channel_memory(self, channel_id: int) -> Optional[ChannelSharedMemory]:
        """获取指定通道的共享内存管理器"""
        if self.memory_manager:
            return self.memory_manager.get_channel_memory(channel_id)
        return None
    
    def get_device_status(self) -> Dict[str, Any]:
        """获取设备状态信息"""
        if not self.device_manager:
            return {'status': 'not_initialized'}
            
        return {
            'work_status': 'acquiring' if self.device_manager.is_acquiring else 'stopped',
            'init_status': 'initialized' if self.device_manager.is_initialized else 'uninitialized',
            'is_running': self.is_running,
            'is_initialized': self.is_initialized
        }
    
    def _create_channel_configs(self, system_config: Dict[str, Any]):
        """创建通道配置"""
        channel_count = system_config.get('channel_count', 2)
        buffer_size_kb = system_config.get('buffer_size_kb', 100)
        data_type = system_config.get('data_type', 'int16')
        
        for channel_id in range(1, channel_count + 1):
            self.channel_configs[channel_id] = ChannelMemoryConfig(
                channel_id=channel_id,
                buffer_size_kb=buffer_size_kb,
                data_type=data_type
            )
    
    def _create_channel_mapping(self, system_config: Dict[str, Any]) -> Dict[int, int]:
        """创建通道映射关系"""
        channel_count = system_config.get('channel_count', 2)
        mapping = {}
        
        for i in range(channel_count):
            device_channel = i
            memory_channel = i + 1
            mapping[device_channel] = memory_channel
            
        return mapping
    
    def _connect_signals(self):
        """连接信号"""
        if self.data_bridge:
            self.data_bridge.bridge_error.connect(
                lambda msg: self.adapter_error.emit(f"模拟数据桥接错误: {msg}")
            )