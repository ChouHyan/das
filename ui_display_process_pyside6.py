#!/usr/bin/env python3
"""
界面显示进程实现 - PySide6版本

负责用户界面显示和交互，复用现有的PySide6界面组件
确保界面响应流畅，不受数据处理影响

新架构特点：
1. 使用UI数据缓存管理器实现与数据采集的完全分离
2. 固定30Hz频率读取数据，不受采集频率影响
3. 优化的内存管理和性能监控
"""

import os
import sys
import time
import threading
import numpy as np
from concurrent.futures import ThreadPoolExecutor
from queue import Queue, Empty, Full
from typing import Optional, Callable, Dict, Any, List
import psutil
from dataclasses import dataclass

from PySide6.QtCore import QTimer, QThread, Signal, QObject
from PySide6.QtWidgets import QApplication

from high_performance_multiprocess_architecture import (
    BaseProcess, ProcessType, ProcessConfig, SharedMemoryConfig
)
from ui.main_window import MainWindow
from utils.logger import get_logger

# 导入新的缓存系统
from multiprocess_ui_cache_manager import MultiprocessUICacheManager, MultiprocessCacheConfig, create_cache_manager
from ui_fixed_frequency_reader import UIFixedFrequencyReader, create_fixed_frequency_reader

logger = get_logger(__name__)


@dataclass
class UIConfig:
    """UI配置"""
    window_title: str = "DAS系统 - 多进程架构"
    window_size: tuple = (1200, 800)
    update_interval: int = 100  # 毫秒 - 从50ms调整到100ms，降低更新频率
    max_fps: float = 30.0  # 从60.0降低到30.0，减少渲染负载
    buffer_size: int = 500  # 从1000降低到500，减少内存使用
    
    # 新增缓存配置
    ui_refresh_freq: int = 30     # UI刷新频率
    data_channels: int = 8        # 数据通道数
    samples_per_frame: int = 1024 # 每帧样本数


class DataBridge(QObject):
    """数据桥接器 - 用于在Qt线程间传递数据"""
    
    # 定义信号
    display_data_ready = Signal(object)
    status_data_ready = Signal(object)
    
    def __init__(self):
        super().__init__()


class UIDisplayProcessPySide6(BaseProcess):
    """界面显示进程实现 - PySide6版本
    
    新架构实现：
    1. 集成UI数据缓存管理器
    2. 使用固定频率读取器
    3. 完全与数据采集进程解耦合
    """
    
    def __init__(self, process_type: ProcessType, config: ProcessConfig):
        super().__init__(process_type, config)
        
        # UI配置
        self.ui_config = UIConfig()
        
        # Qt应用程序和主窗口
        self.app = None
        self.main_window = None
        
        # 新的缓存系统组件
        self.cache_manager: Optional[MultiprocessUICacheManager] = None
        self.frequency_reader: Optional[UIFixedFrequencyReader] = None
        
        # 数据队列（保留用于兼容性）
        self.display_queue = Queue(maxsize=100)
        self.status_queue = Queue(maxsize=50)
        
        # 数据桥接器
        self.data_bridge = DataBridge()
        
        # 线程池
        self.thread_pool = None
        
        # 更新定时器
        self.update_timer = None
        
        # 停止事件 - 添加对全局停止事件的支持
        self.stop_event = None
        
        # 性能统计
        self.performance_stats = {
            'frames_rendered': 0,
            'fps': 0.0,
            'ui_response_time': 0.0,
            'memory_usage_mb': 0.0,
            'cache_hit_rate': 0.0,
            'reader_fps': 0.0
        }
        
        logger.info("PySide6界面显示进程初始化完成 - 使用新的缓存架构")

    def initialize(self):
        """初始化进程"""
        try:
            # 设置进程优先级
            current_process = psutil.Process()
            current_process.nice(psutil.NORMAL_PRIORITY_CLASS if os.name == 'nt' else 0)
            
            # 初始化线程池
            self.thread_pool = ThreadPoolExecutor(
                max_workers=2,
                thread_name_prefix="UIDisplay"
            )
            
            # 初始化UI数据缓存管理器
            cache_config = MultiprocessCacheConfig(
                high_freq_buffer_size=500,  # 高频缓存500个数据包
                ui_cache_size=50,  # UI缓存50个数据包
                data_channels=self.ui_config.data_channels,
                samples_per_frame=self.ui_config.samples_per_frame,
                cache_update_freq=float(self.ui_config.ui_refresh_freq)
            )
            self.cache_manager = create_cache_manager(cache_config)
            
            # 初始化固定频率读取器
            self.frequency_reader = create_fixed_frequency_reader(
                cache_manager=self.cache_manager,
                target_fps=self.ui_config.ui_refresh_freq,
                data_callback=self._on_cache_data_received
            )
            
            # 启动缓存管理器
            self.cache_manager.start()
            
            logger.info("UI显示进程初始化完成 - 缓存系统已启动")
            
        except Exception as e:
            logger.error(f"UI显示进程初始化失败: {e}")
            raise

    def run(self):
        """运行进程主循环"""
        try:
            logger.info("启动UI显示进程")
            
            # 初始化Qt应用程序
            self.app = QApplication(sys.argv)
            self.app.setApplicationName(self.ui_config.window_title)
            
            # 创建主窗口
            self.main_window = MainWindow()
            self.main_window.setWindowTitle(self.ui_config.window_title)
            self.main_window.resize(*self.ui_config.window_size)
            
            # 连接数据桥接器信号
            self.data_bridge.display_data_ready.connect(self._on_display_data_ready)
            self.data_bridge.status_data_ready.connect(self._on_status_data_ready)
            
            # 启动固定频率读取器
            if self.frequency_reader:
                self.frequency_reader.start(self._on_cache_data_received)
            
            # 启动后台线程
            self.thread_pool.submit(self._status_update_loop)
            self.thread_pool.submit(self._performance_monitoring_loop)
            
            # 设置UI更新定时器
            self.update_timer = QTimer()
            self.update_timer.timeout.connect(self._update_ui)
            self.update_timer.start(self.ui_config.update_interval)
            
            # 显示主窗口
            self.main_window.show()
            
            # 运行Qt事件循环
            exit_code = self.app.exec()
            
            logger.info(f"UI显示进程退出，退出码: {exit_code}")
            
        except Exception as e:
            logger.error(f"UI显示进程运行错误: {e}")
            raise

    def cleanup(self):
        """清理资源"""
        try:
            logger.info("开始清理UI显示进程资源")
            
            # 停止固定频率读取器
            if self.frequency_reader:
                self.frequency_reader.stop()
            
            # 停止缓存管理器
            if self.cache_manager:
                self.cache_manager.stop()
            
            # 停止定时器
            if self.update_timer:
                self.update_timer.stop()
            
            # 关闭主窗口
            if self.main_window:
                self.main_window.close()
            
            # 退出Qt应用程序
            if self.app:
                self.app.quit()
            
            # 关闭线程池
            if self.thread_pool:
                self.thread_pool.shutdown(wait=True, timeout=5.0)
            
            logger.info("UI显示进程资源清理完成")
            
        except Exception as e:
            logger.error(f"UI显示进程清理错误: {e}")

    def _on_cache_data_received(self, data: Dict[str, Any]):
        """处理从缓存接收到的数据
        
        Args:
            data: 从固定频率读取器接收的数据
        """
        try:
            # 将缓存数据转换为显示数据格式
            display_data = {
                'data': data['data'],
                'timestamp': data['timestamp'],
                'frame_number': data['frame_number'],
                'sample_rate': data['sample_rate'],
                'channels': data['channels'],
                'source': 'cache'  # 标识数据来源
            }
            
            # 通过数据桥接器发送到UI线程
            self.data_bridge.display_data_ready.emit(display_data)
            
        except Exception as e:
            logger.error(f"处理缓存数据失败: {e}")

    def _status_update_loop(self):
        """状态更新循环"""
        logger.info("启动状态更新循环")
        
        while self.running:
            try:
                # 检查全局停止事件
                if self.stop_event and self.stop_event.is_set():
                    logger.info("状态更新循环接收到停止信号")
                    break
                
                # 收集系统状态信息
                status_data = {
                    'timestamp': time.time(),
                    'fps': self.performance_stats['fps'],
                    'memory_usage': self.performance_stats['memory_usage_mb'],
                    'frames_rendered': self.performance_stats['frames_rendered'],
                    'queue_size': self.display_queue.qsize(),
                    'cache_hit_rate': self.performance_stats['cache_hit_rate'],
                    'reader_fps': self.performance_stats['reader_fps']
                }
                
                # 发送状态数据
                try:
                    self.status_queue.put(status_data, timeout=0.01)
                except Full:
                    # 队列满时丢弃最旧的状态
                    try:
                        self.status_queue.get_nowait()
                        self.status_queue.put(status_data, timeout=0.01)
                    except (Empty, Full):
                        pass
                
                time.sleep(1.0)  # 每秒更新一次状态
                
            except Exception as e:
                logger.error(f"状态更新循环错误: {e}")
                time.sleep(1.0)
        
        logger.info("状态更新循环已停止")

    def _performance_monitoring_loop(self):
        """性能监控循环"""
        logger.info("启动性能监控循环")
        
        last_frame_count = 0
        last_time = time.time()
        
        while self.running:
            try:
                # 检查全局停止事件
                if self.stop_event and self.stop_event.is_set():
                    logger.info("性能监控循环接收到停止信号")
                    break
                
                current_time = time.time()
                time_delta = current_time - last_time
                
                if time_delta >= 1.0:  # 每秒更新一次
                    # 计算FPS
                    frame_delta = self.performance_stats['frames_rendered'] - last_frame_count
                    self.performance_stats['fps'] = frame_delta / time_delta
                    
                    # 更新内存使用
                    process = psutil.Process()
                    self.performance_stats['memory_usage_mb'] = process.memory_info().rss / 1024 / 1024
                    
                    # 获取缓存系统统计
                    if self.cache_manager:
                        cache_stats = self.cache_manager.get_cache_stats()
                        self.performance_stats['cache_hit_rate'] = cache_stats.get('cache_hit_rate', 0.0)
                    
                    # 获取读取器统计
                    if self.frequency_reader:
                        reader_stats = self.frequency_reader.get_stats()
                        self.performance_stats['reader_fps'] = reader_stats.get('actual_fps', 0.0)
                    
                    # 更新计数器
                    last_frame_count = self.performance_stats['frames_rendered']
                    last_time = current_time
                
                time.sleep(1.0)
                
            except Exception as e:
                logger.error(f"性能监控循环错误: {e}")
                time.sleep(1.0)
        
        logger.info("性能监控循环已停止")

    def _on_display_data_ready(self, data):
        """处理显示数据就绪信号"""
        try:
            if self.main_window:
                # 更新主窗口显示
                self.main_window.update_display_data(data)
                self.performance_stats['frames_rendered'] += 1
                
        except Exception as e:
            logger.error(f"更新显示数据失败: {e}")

    def _on_status_data_ready(self, data):
        """处理状态数据就绪信号"""
        try:
            if self.main_window:
                # 更新状态显示
                self.main_window.update_status_display(data)
                
        except Exception as e:
            logger.error(f"更新状态显示失败: {e}")

    def _process_display_data(self, raw_data):
        """处理显示数据（保留用于兼容性）"""
        try:
            # 数据预处理
            processed_data = {
                'timestamp': time.time(),
                'data': raw_data,
                'frame_count': self.performance_stats['frames_rendered']
            }
            
            return processed_data
            
        except Exception as e:
            logger.error(f"处理显示数据失败: {e}")
            return None


def main():
    """主函数"""
    try:
        # 创建进程配置
        config = ProcessConfig(
            process_type=ProcessType.UI_DISPLAY,
            priority=Priority.NORMAL,
            cpu_affinity=[],
            memory_limit_mb=512,
            thread_count=2,
            buffer_size=1000
        )
        
        # 创建并运行UI显示进程
        ui_process = UIDisplayProcessPySide6(ProcessType.UI_DISPLAY, config)
        ui_process.initialize()
        ui_process.run()
        
    except KeyboardInterrupt:
        logger.info("接收到中断信号，正在退出...")
    except Exception as e:
        logger.error(f"UI显示进程主函数错误: {e}")
    finally:
        if 'ui_process' in locals():
            ui_process.cleanup()


if __name__ == "__main__":
    main()