#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备适配器模块
将DeviceManager的单线程采集逻辑适配到多进程架构中
确保PCIe7820设备在主进程中运行，避免多进程访问冲突
"""

import time
import threading
from typing import Dict, Any, Optional, Callable
import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal, QMutex, QMutexLocker

from .device_manager import DeviceManager, DeviceWorkStatus, DeviceInitStatus
from .shared_memory_manager import MultiChannelSharedMemoryManager, ChannelSharedMemory
from .shared_memory_structure import ChannelMemoryConfig, DataHeader, ChannelStatus
from utils.logger import get_logger

logger = get_logger(__name__)


class DeviceDataBridge(QObject):
    """
    设备数据桥接器
    负责将DeviceManager采集的数据传输到共享内存中
    """
    
    # 信号定义
    data_bridged = Signal(int, int)  # channel_id, data_count
    bridge_error = Signal(str)  # error_message
    
    def __init__(self, device_manager: DeviceManager, 
                 memory_manager: MultiChannelSharedMemoryManager, 
                 parent=None):
        """
        初始化设备数据桥接器
        
        Args:
            device_manager: 设备管理器实例
            memory_manager: 共享内存管理器实例
            parent: 父对象
        """
        super().__init__(parent)
        
        self.device_manager = device_manager
        self.memory_manager = memory_manager
        self.is_bridging = False
        self.mutex = QMutex()
        
        # 数据分发配置
        self.channel_mapping = {}  # 数据通道映射
        self.data_buffer = []  # 数据缓冲区
        
        # 连接设备管理器的数据信号（通过CollectWorker的data_ready信号）
        # 注意：实际连接将在start_bridging时建立
        
    def configure_channel_mapping(self, mapping: Dict[int, int]):
        """
        配置通道映射关系
        
        Args:
            mapping: 通道映射字典 {设备通道: 共享内存通道}
        """
        with QMutexLocker(self.mutex):
            self.channel_mapping = mapping.copy()
            logger.info(f"设备通道映射已配置: {self.channel_mapping}")
    
    def start_bridging(self) -> bool:
        """
        开始数据桥接
        
        Returns:
            bool: 启动成功返回True
        """
        with QMutexLocker(self.mutex):
            if self.is_bridging:
                logger.warning("数据桥接已在运行")
                return True
                
            # 连接设备管理器的数据信号
            if hasattr(self.device_manager, 'collect_worker') and self.device_manager.collect_worker:
                self.device_manager.collect_worker.data_ready.connect(
                    self._on_device_data_received
                )
                
            self.is_bridging = True
            logger.info("设备数据桥接已启动")
            return True
    
    def stop_bridging(self):
        """停止数据桥接"""
        with QMutexLocker(self.mutex):
            # 断开数据信号连接
            if hasattr(self.device_manager, 'collect_worker') and self.device_manager.collect_worker:
                try:
                    self.device_manager.collect_worker.data_ready.disconnect(
                        self._on_device_data_received
                    )
                except:
                    pass  # 忽略断开连接的错误
                    
            self.is_bridging = False
            self.data_buffer.clear()
            logger.info("设备数据桥接已停止")
    
    def _on_device_data_received(self, data: np.ndarray, points_count: int):
        """
        处理设备数据接收事件
        
        Args:
            data: 接收到的数据数组
            points_count: 数据点数
        """
        if not self.is_bridging:
            return
            
        try:
            # 将数据分发到对应的共享内存通道
            self._distribute_data_to_channels(data, points_count)
            
        except Exception as e:
            logger.error(f"数据桥接处理异常: {str(e)}")
            self.bridge_error.emit(str(e))
    
    def _distribute_data_to_channels(self, data: np.ndarray, points_count: int):
        """
        将数据分发到各个通道的共享内存
        
        Args:
            data: 数据数组
            points_count: 数据点数
        """
        # 假设数据是多通道交错格式，需要按通道分离
        num_channels = len(self.channel_mapping)
        if num_channels == 0:
            logger.warning("未配置通道映射，跳过数据分发")
            return
            
        # 计算每个通道的数据点数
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
                logger.error(f"通道 {memory_channel} 数据分发失败: {str(e)}")
    
    def _extract_channel_data(self, data: np.ndarray, channel_index: int, 
                            num_channels: int, points_per_channel: int) -> np.ndarray:
        """
        从多通道交错数据中提取指定通道的数据
        
        Args:
            data: 原始数据数组
            channel_index: 通道索引
            num_channels: 总通道数
            points_per_channel: 每通道数据点数
            
        Returns:
            np.ndarray: 提取的通道数据
        """
        # 从交错数据中提取指定通道的数据
        # 假设数据格式为: [ch0, ch1, ch2, ..., ch0, ch1, ch2, ...]
        channel_data = data[channel_index::num_channels]
        return channel_data[:points_per_channel]
    
    def _write_to_shared_memory(self, channel_id: int, data: np.ndarray):
        """
        将数据写入指定通道的共享内存
        
        Args:
            channel_id: 通道ID
            data: 要写入的数据
        """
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
            logger.warning(f"通道 {channel_id} 数据写入失败")


class MultiProcessDeviceAdapter(QObject):
    """
    多进程设备适配器
    将DeviceManager的单线程采集逻辑完美适配到多进程架构
    """
    
    # 信号定义
    adapter_started = Signal()
    adapter_stopped = Signal()
    adapter_error = Signal(str)
    
    def __init__(self, parent=None):
        """初始化多进程设备适配器"""
        super().__init__(parent)
        
        # 核心组件
        self.device_manager: Optional[DeviceManager] = None
        self.memory_manager: Optional[MultiChannelSharedMemoryManager] = None
        self.data_bridge: Optional[DeviceDataBridge] = None
        
        # 状态标志
        self.is_initialized = False
        self.is_running = False
        
        # 配置参数
        self.adapter_config = {}
        self.channel_configs = {}
        
    def initialize(self, system_config: Dict[str, Any]) -> bool:
        """
        初始化适配器
        
        Args:
            system_config: 系统配置参数
            
        Returns:
            bool: 初始化成功返回True
        """
        try:
            logger.info("开始初始化多进程设备适配器")
            
            # 保存配置
            self.adapter_config = system_config.copy()
            
            # 初始化设备管理器
            self.device_manager = DeviceManager()
            
            # 配置设备参数
            device_config = system_config.get('device', {})
            if device_config:
                self.device_manager.set_config(device_config)
            
            # 初始化设备
            if not self.device_manager.initialize():
                raise Exception("设备初始化失败")
            
            # 创建通道配置
            self._create_channel_configs(system_config)
            
            # 初始化共享内存管理器
            self.memory_manager = MultiChannelSharedMemoryManager(
                list(self.channel_configs.values())
            )
            
            if not self.memory_manager.initialize_all_channels():
                raise Exception("共享内存初始化失败")
            
            # 创建数据桥接器
            self.data_bridge = DeviceDataBridge(
                self.device_manager, self.memory_manager, self
            )
            
            # 配置通道映射
            channel_mapping = self._create_channel_mapping(system_config)
            self.data_bridge.configure_channel_mapping(channel_mapping)
            
            # 连接信号
            self._connect_signals()
            
            self.is_initialized = True
            logger.info("多进程设备适配器初始化成功")
            return True
            
        except Exception as e:
            logger.error(f"设备适配器初始化失败: {str(e)}")
            self.adapter_error.emit(str(e))
            return False
    
    def start_acquisition(self) -> bool:
        """
        开始数据采集
        
        Returns:
            bool: 启动成功返回True
        """
        if not self.is_initialized:
            logger.error("适配器未初始化，无法启动采集")
            return False
            
        if self.is_running:
            logger.warning("适配器已在运行")
            return True
            
        try:
            # 启动数据桥接
            if not self.data_bridge.start_bridging():
                raise Exception("数据桥接启动失败")
            
            # 设置所有通道状态为运行
            self.memory_manager.start_all_channels()
            
            # 启动设备采集
            if not self.device_manager.start_acquisition():
                raise Exception("设备采集启动失败")
            
            self.is_running = True
            self.adapter_started.emit()
            logger.info("多进程设备适配器启动成功")
            return True
            
        except Exception as e:
            logger.error(f"设备适配器启动失败: {str(e)}")
            self.adapter_error.emit(str(e))
            return False
    
    def stop_acquisition(self) -> bool:
        """
        停止数据采集
        
        Returns:
            bool: 停止成功返回True
        """
        if not self.is_running:
            logger.warning("适配器未在运行")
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
            logger.info("多进程设备适配器停止成功")
            return True
            
        except Exception as e:
            logger.error(f"设备适配器停止失败: {str(e)}")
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
            logger.info("多进程设备适配器清理完成")
            
        except Exception as e:
            logger.error(f"设备适配器清理异常: {str(e)}")
    
    def get_channel_memory(self, channel_id: int) -> Optional[ChannelSharedMemory]:
        """
        获取指定通道的共享内存管理器
        
        Args:
            channel_id: 通道ID
            
        Returns:
            Optional[ChannelSharedMemory]: 通道共享内存管理器
        """
        if self.memory_manager:
            return self.memory_manager.get_channel_memory(channel_id)
        return None
    
    def get_device_status(self) -> Dict[str, Any]:
        """
        获取设备状态信息
        
        Returns:
            Dict[str, Any]: 设备状态字典
        """
        if not self.device_manager:
            return {'status': 'not_initialized'}
            
        return {
            'work_status': self.device_manager.device_work_status.value,
            'init_status': self.device_manager.device_init_status.value,
            'is_running': self.is_running,
            'is_initialized': self.is_initialized
        }
    
    def _create_channel_configs(self, system_config: Dict[str, Any]):
        """
        创建通道配置
        
        Args:
            system_config: 系统配置
        """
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
        """
        创建通道映射关系
        
        Args:
            system_config: 系统配置
            
        Returns:
            Dict[int, int]: 通道映射字典
        """
        # 默认映射：设备通道0->共享内存通道1，设备通道1->共享内存通道2
        channel_count = system_config.get('channel_count', 2)
        mapping = {}
        
        for i in range(channel_count):
            device_channel = i  # 设备通道从0开始
            memory_channel = i + 1  # 共享内存通道从1开始
            mapping[device_channel] = memory_channel
            
        return mapping
    
    def _connect_signals(self):
        """连接信号"""
        if self.data_bridge:
            self.data_bridge.bridge_error.connect(
                lambda msg: self.adapter_error.emit(f"数据桥接错误: {msg}")
            )