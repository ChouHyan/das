#!/usr/bin/env python3
"""
UI组件适配器

将现有的UI实现适配到新的架构接口，保持现有实现不变
"""

import threading
import time
from typing import Dict, List, Optional, Any, Callable
from dataclasses import dataclass
from queue import Queue
import numpy as np
from abc import ABCMeta

from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtWidgets import QApplication

from core.interfaces import (
    IUIComponent, ComponentType, ComponentStatus, ComponentConfig, ComponentMetrics,
    IDataConsumer, global_event_bus
)
from core.worker.performance_monitor import PerformanceMetrics
from ui.application import Application
from ui.main_window import MainWindow
from utils.logger import get_logger

logger = get_logger(__name__)


class QObjectABCMeta(type(QObject), ABCMeta):
    """解决QObject和ABC元类冲突的自定义元类"""
    pass


@dataclass
class UIAdapterConfig(ComponentConfig):
    """UI适配器配置"""
    window_title: str = "DAS系统"
    window_size: tuple = (1200, 800)
    theme: str = "default"
    auto_start_ui: bool = True
    update_interval_ms: int = 150  # 从100ms调整到150ms，降低UI更新频率
    
    def __init__(self, component_type: ComponentType = ComponentType.UI_DISPLAY, 
                 component_id: str = "ui_component", **kwargs):
        # 提取UI特定参数
        ui_params = {}
        for key in ['window_title', 'window_size', 'theme', 'auto_start_ui', 'update_interval_ms', 'max_queue_size']:
            if key in kwargs:
                ui_params[key] = kwargs.pop(key)
        
        # 调用父类构造函数，只传递基础参数
        super().__init__(component_type=component_type, component_id=component_id, **kwargs)
        
        # 设置UI特定参数
        self.window_title = ui_params.get('window_title', "DAS系统")
        self.window_size = ui_params.get('window_size', (1200, 800))
        self.theme = ui_params.get('theme', "default")
        self.auto_start_ui = ui_params.get('auto_start_ui', True)
        self.update_interval_ms = ui_params.get('update_interval_ms', 100)
        self.max_queue_size = ui_params.get('max_queue_size', 1000)


class UIComponentAdapter(QObject, IUIComponent, IDataConsumer, metaclass=QObjectABCMeta):
    """UI组件适配器"""
    
    # 定义信号
    data_received = Signal(object)
    status_changed = Signal(ComponentStatus)
    
    def __init__(self, config: UIAdapterConfig = None):
        super().__init__()
        self._config = config or UIAdapterConfig()
        self._status = ComponentStatus.STOPPED
        self._ui_worker = None
        self._data_queue = Queue(maxsize=self._config.max_queue_size)
        self._performance_metrics = PerformanceMetrics()
        self._lock = threading.RLock()
        
        # UI状态
        self._window = None
        self._is_visible = False
        self._update_timer = None  # 初始化更新定时器
        self._main_window = None  # 初始化主窗口
        
        # 性能统计
        self._updates_count = 0
        self._last_update_time = time.time()
        
        # 事件回调
        self._event_callbacks = {}
    
    def initialize(self, config: ComponentConfig) -> bool:
        """初始化组件"""
        try:
            if not isinstance(config, UIAdapterConfig):
                # 转换为UI适配器配置
                ui_config = UIAdapterConfig(
                    component_type=ComponentType.UI_DISPLAY,
                    component_id=config.component_id,
                    enabled=config.enabled,
                    priority=config.priority,
                    max_memory_mb=config.max_memory_mb,
                    max_cpu_percent=config.max_cpu_percent,
                    config_params=config.config_params or {}
                )
                
                # 从配置参数中提取UI特定配置
                params = config.config_params or {}
                ui_config.window_title = params.get('window_title', ui_config.window_title)
                ui_config.window_size = params.get('window_size', ui_config.window_size)
                ui_config.theme = params.get('theme', ui_config.theme)
                ui_config.auto_start_ui = params.get('auto_start_ui', ui_config.auto_start_ui)
                ui_config.update_interval_ms = params.get('update_interval_ms', ui_config.update_interval_ms)
                
                config = ui_config
            
            self._config = config
            
            # 初始化Qt应用程序（如果还没有）
            if QApplication.instance() is None:
                self._app = QApplication([])
            else:
                self._app = QApplication.instance()
            
            # 设置数据处理器
            self._setup_data_handlers()
            
            # 连接信号
            self.data_received.connect(self._handle_data_received)
            self.status_changed.connect(self._on_status_changed)
            
            self._status = ComponentStatus.IDLE
            logger.info("UI组件适配器初始化成功")
            return True
            
        except Exception as e:
            logger.error(f"UI组件适配器初始化失败: {e}")
            self._status = ComponentStatus.ERROR
            return False
    
    def start(self) -> bool:
        """启动组件"""
        try:
            with self._lock:
                if self._status == ComponentStatus.RUNNING:
                    logger.warning("UI组件已在运行")
                    return True
                
                # 创建主窗口
                if self._main_window is None:
                    self._main_window = MainWindow()
                    
                    # 应用配置
                    if self._config:
                        self._main_window.setWindowTitle(self._config.window_title)
                        width, height = self._config.window_size
                        self._main_window.resize(width, height)
                
                # 显示主窗口
                if self._config and self._config.auto_start_ui:
                    self._main_window.show()
                
                # 启动更新定时器
                self._start_update_timer()
                
                # 更新状态
                self._status = ComponentStatus.RUNNING
                self._start_time = time.time()
                self.status_changed.emit(self._status)
                
                logger.info("UI组件适配器启动成功")
                return True
                
        except Exception as e:
            logger.error(f"UI组件适配器启动失败: {e}")
            self._status = ComponentStatus.ERROR
            self.status_changed.emit(self._status)
            return False
    
    def stop(self) -> bool:
        """停止组件"""
        try:
            with self._lock:
                if self._status == ComponentStatus.STOPPED:
                    logger.warning("UI组件已停止")
                    return True
                
                # 停止更新定时器
                self._stop_update_timer()
                
                # 隐藏主窗口
                if self._main_window:
                    self._main_window.hide()
                
                # 更新状态
                self._status = ComponentStatus.STOPPED
                self.status_changed.emit(self._status)
                
                logger.info("UI组件适配器停止成功")
                return True
                
        except Exception as e:
            logger.error(f"UI组件适配器停止失败: {e}")
            self._status = ComponentStatus.ERROR
            self.status_changed.emit(self._status)
            return False
    
    def pause(self) -> bool:
        """暂停组件"""
        try:
            with self._lock:
                if self._status != ComponentStatus.RUNNING:
                    logger.warning("UI组件未在运行，无法暂停")
                    return False
                
                # 停止更新定时器
                self._stop_update_timer()
                
                # 更新状态
                self._status = ComponentStatus.PAUSED
                self.status_changed.emit(self._status)
                
                logger.info("UI组件适配器暂停成功")
                return True
                
        except Exception as e:
            logger.error(f"UI组件适配器暂停失败: {e}")
            return False
    
    def resume(self) -> bool:
        """恢复组件"""
        try:
            with self._lock:
                if self._status != ComponentStatus.PAUSED:
                    logger.warning("UI组件未暂停，无法恢复")
                    return False
                
                # 重启更新定时器
                self._start_update_timer()
                
                # 更新状态
                self._status = ComponentStatus.RUNNING
                self.status_changed.emit(self._status)
                
                logger.info("UI组件适配器恢复成功")
                return True
                
        except Exception as e:
            logger.error(f"UI组件适配器恢复失败: {e}")
            return False
    
    def get_status(self) -> ComponentStatus:
        """获取组件状态"""
        return self._status
    
    def get_metrics(self) -> ComponentMetrics:
        """获取组件性能指标"""
        try:
            current_time = time.time()
            
            # 更新运行时间
            if self._start_time > 0:
                self._metrics.uptime_seconds = current_time - self._start_time
            
            # 计算FPS
            if self._last_update_time > 0:
                time_diff = current_time - self._last_update_time
                if time_diff > 0:
                    self._metrics.throughput_per_sec = 1.0 / time_diff
            
            # 获取内存使用情况
            import psutil
            process = psutil.Process()
            self._metrics.memory_usage_mb = process.memory_info().rss / 1024 / 1024
            self._metrics.cpu_usage_percent = process.cpu_percent()
            
            return self._metrics
            
        except Exception as e:
            logger.error(f"获取UI组件指标失败: {e}")
            return ComponentMetrics()
    
    def update_config(self, config: ComponentConfig) -> bool:
        """更新组件配置"""
        try:
            if not isinstance(config, UIAdapterConfig):
                logger.error("配置类型不匹配")
                return False
            
            old_config = self._config
            self._config = config
            
            # 应用新配置
            if self._main_window:
                self._main_window.setWindowTitle(config.window_title)
                width, height = config.window_size
                self._main_window.resize(width, height)
            
            # 更新定时器间隔
            if self._update_timer and old_config:
                if old_config.update_interval_ms != config.update_interval_ms:
                    self._stop_update_timer()
                    self._start_update_timer()
            
            logger.info("UI组件配置更新成功")
            return True
            
        except Exception as e:
            logger.error(f"UI组件配置更新失败: {e}")
            return False
    
    # IUIComponent接口实现
    def show_widget(self) -> bool:
        """显示界面组件"""
        try:
            if self._main_window:
                self._main_window.show()
                return True
            return False
        except Exception as e:
            logger.error(f"显示UI组件失败: {e}")
            return False
    
    def hide_widget(self) -> bool:
        """隐藏界面组件"""
        try:
            if self._main_window:
                self._main_window.hide()
                return True
            return False
        except Exception as e:
            logger.error(f"隐藏UI组件失败: {e}")
            return False
    
    def update_display(self, data: Any) -> bool:
        """更新显示内容"""
        try:
            if self._main_window and self._status == ComponentStatus.RUNNING:
                # 将数据传递给主窗口进行显示
                # 这里需要根据数据类型调用相应的更新方法
                if hasattr(self._main_window, 'update_charts'):
                    self._main_window.update_charts(data)
                
                self._frame_count += 1
                self._last_update_time = time.time()
                return True
            return False
        except Exception as e:
            logger.error(f"更新UI显示失败: {e}")
            return False
    
    def register_event_handler(self, event_type: str, handler: Callable) -> bool:
        """注册事件处理器"""
        try:
            if event_type not in self._event_handlers:
                self._event_handlers[event_type] = []
            self._event_handlers[event_type].append(handler)
            return True
        except Exception as e:
            logger.error(f"注册事件处理器失败: {e}")
            return False
    
    # IDataConsumer接口实现
    def consume_data(self, data: Any, data_type: str = "default", source_id: str = "") -> bool:
        """消费数据"""
        try:
            # 发射信号，在主线程中处理数据
            self.data_received.emit(data, data_type)
            return True
        except Exception as e:
            logger.error(f"消费数据失败: {e}")
            return False
    
    def get_supported_data_types(self) -> List[str]:
        """获取支持的数据类型"""
        return [
            "phase_data",
            "amplitude_data", 
            "spectrum_data",
            "waveform_data",
            "status_data",
            "metrics_data"
        ]
    
    def _setup_data_handlers(self):
        """设置数据处理器"""
        self._data_handlers = {
            "phase_data": self._handle_phase_data,
            "amplitude_data": self._handle_amplitude_data,
            "spectrum_data": self._handle_spectrum_data,
            "waveform_data": self._handle_waveform_data,
            "status_data": self._handle_status_data,
            "metrics_data": self._handle_metrics_data
        }
    
    def _handle_data_received(self, data: Any, data_type: str):
        """处理接收到的数据"""
        try:
            if data_type in self._data_handlers:
                self._data_handlers[data_type](data)
            else:
                # 通用数据处理
                self.update_display(data)
        except Exception as e:
            logger.error(f"处理数据失败: {e}")
    
    def _handle_phase_data(self, data: Any):
        """处理相位数据"""
        if self._main_window and hasattr(self._main_window, 'update_phase_chart'):
            self._main_window.update_phase_chart(data)
    
    def _handle_amplitude_data(self, data: Any):
        """处理幅值数据"""
        if self._main_window and hasattr(self._main_window, 'update_amplitude_chart'):
            self._main_window.update_amplitude_chart(data)
    
    def _handle_spectrum_data(self, data: Any):
        """处理频谱数据"""
        if self._main_window and hasattr(self._main_window, 'update_spectrum_chart'):
            self._main_window.update_spectrum_chart(data)
    
    def _handle_waveform_data(self, data: Any):
        """处理波形数据"""
        if self._main_window and hasattr(self._main_window, 'update_waveform_chart'):
            self._main_window.update_waveform_chart(data)
    
    def _handle_status_data(self, data: Any):
        """处理状态数据"""
        if self._main_window and hasattr(self._main_window, 'update_status'):
            self._main_window.update_status(data)
    
    def _handle_metrics_data(self, data: Any):
        """处理指标数据"""
        if self._main_window and hasattr(self._main_window, 'update_metrics'):
            self._main_window.update_metrics(data)
    
    def _start_update_timer(self):
        """启动更新定时器"""
        if self._config and self._config.update_interval_ms > 0:
            self._update_timer = QTimer()
            self._update_timer.timeout.connect(self._on_update_timer)
            self._update_timer.start(self._config.update_interval_ms)
    
    def _stop_update_timer(self):
        """停止更新定时器"""
        if self._update_timer:
            self._update_timer.stop()
            self._update_timer = None
    
    def _on_update_timer(self):
        """更新定时器回调"""
        try:
            # 更新性能指标
            self.get_metrics()
            
            # 触发事件处理器
            if "timer_update" in self._event_handlers:
                for handler in self._event_handlers["timer_update"]:
                    handler()
                    
        except Exception as e:
            logger.error(f"更新定时器回调失败: {e}")
    
    def _on_status_changed(self, status: ComponentStatus):
        """状态变化回调"""
        try:
            # 发布状态变化事件
            global_event_bus.component_status_changed.emit(
                self._config.component_id if self._config else "ui_adapter",
                status
            )
        except Exception as e:
            logger.error(f"状态变化回调失败: {e}")
    
    def get_main_window(self) -> Optional[MainWindow]:
        """获取主窗口实例"""
        return self._main_window