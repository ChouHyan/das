#!/usr/bin/env python3
"""
高性能多核多进程多线程DAS系统主程序 - UI主线程版本

新架构设计：
- UI界面在主线程运行（PySide6要求）
- 数据采集和处理在独立子进程运行
- 通过共享内存和队列进行进程间通信
"""

import os
import sys
import time
import signal
import argparse
import multiprocessing as mp
import threading
from typing import Dict, List, Optional, Any
import json
import logging
from pathlib import Path
from queue import Queue, Empty

# 添加项目路径
sys.path.append(str(Path(__file__).parent))

# PySide6导入
from PySide6.QtCore import QTimer, QThread, Signal, QObject
from PySide6.QtWidgets import QApplication

from high_performance_multiprocess_architecture import LockFreeRingBuffer, ProcessConfig, ProcessType, Priority
from data_acquisition_process import DataAcquisitionProcess
from data_processing_process import DataProcessingProcess
from performance_monitor import PerformanceMonitor
from resource_scheduler import ProcessResourceManager
from ipc_optimization import IPCManager
from ui.main_window import MainWindow
from utils.logger import get_logger

logger = get_logger(__name__)


class DASSystemManagerUIMain:
    """DAS系统管理器 - UI主线程版本"""
    
    def __init__(self, config_file: str = None):
        self.config = self._load_config(config_file)
        self.running = False
        
        # Qt应用程序
        self.app = None
        self.main_window = None
        
        # 子进程
        self.data_processes = {}
        self.process_manager = None
        
        # 进程间通信
        self.ipc_manager = None
        self.shared_manager = None
        self.control_queue = None
        self.data_queue = None
        
        # 监控组件
        self.performance_monitor = None
        self.resource_scheduler = None
        
        # 数据更新定时器
        self.data_timer = None
        
        # 停止事件
        self.stop_event = mp.Event()
        
        # 测试模式标志
        self.test_mode = False
        
        logger.info("DAS系统管理器初始化完成（UI主线程版本）")
    
    def set_test_mode(self, enabled: bool):
        """设置测试模式"""
        self.test_mode = enabled
        logger.info(f"测试模式设置为: {enabled}")
    
    def _load_config(self, config_file: str = None) -> Dict[str, Any]:
        """加载配置"""
        default_config = {
            # 数据采集配置
            "data_acquisition": {
                "enabled": True,
                "sample_rate": 5000,
                "channels": 256,
                "buffer_size": 8192,
                "cpu_cores": [0, 1],
                "priority": "high",
                "memory_limit_mb": 512
            },
            
            # 数据处理配置
            "data_processing": {
                "enabled": True,
                "processing_threads": 4,
                "fft_size": 1024,
                "overlap": 0.5,
                "cpu_cores": [2, 3, 4, 5],
                "priority": "high",
                "memory_limit_mb": 1024
            },
            
            # UI显示配置
            "ui_display": {
                "enabled": True,
                "update_interval": 100,  # ms - 从50ms调整到100ms，降低UI更新频率
                "max_display_points": 500,  # 从1000降低到500，减少渲染负载
                "window_title": "DAS高性能数据采集系统",
                "window_size": [1200, 800]
            },
            
            # 性能监控配置
            "performance_monitor": {
                "enabled": True,
                "collection_interval": 1.0,
                "alert_thresholds": {
                    "cpu_warning": 80.0,
                    "cpu_critical": 95.0,
                    "memory_warning": 80.0,
                    "memory_critical": 95.0
                }
            },
            
            # 资源调度配置
            "resource_scheduler": {
                "enabled": True,
                "auto_scaling": True,
                "cpu_reserve_percent": 20,
                "memory_reserve_percent": 20
            },
            
            # IPC配置
            "ipc": {
                "shared_memory_size": 64 * 1024 * 1024,  # 64MB
                "ring_buffer_size": 16384,
                "message_queue_size": 1000
            }
        }
        
        if config_file and os.path.exists(config_file):
            try:
                with open(config_file, 'r', encoding='utf-8') as f:
                    user_config = json.load(f)
                    default_config.update(user_config)
                    logger.info(f"加载配置文件: {config_file}")
            except Exception as e:
                logger.error(f"加载配置文件错误: {e}")
        
        return default_config
    
    def _signal_handler(self, signum, frame):
        """信号处理器"""
        logger.info(f"接收到信号 {signum}，开始关闭系统...")
        self.shutdown()
        sys.exit(0)
    
    def initialize(self):
        """初始化系统"""
        try:
            logger.info("开始初始化DAS系统（UI主线程版本）")
            
            # 初始化Qt应用程序
            if QApplication.instance() is None:
                self.app = QApplication(sys.argv)
            else:
                self.app = QApplication.instance()
            
            # 设置应用程序属性
            ui_config = self.config['ui_display']
            self.app.setApplicationName(ui_config['window_title'])
            
            # 初始化多进程管理器
            self.shared_manager = mp.Manager()
            
            # 初始化IPC管理器
            ipc_config = {
                'shared_memory_size': self.config['ipc']['shared_memory_size'],
                'ring_buffer_size': self.config['ipc']['ring_buffer_size'],
                'message_queue_size': self.config['ipc']['message_queue_size']
            }
            self.ipc_manager = IPCManager(ipc_config)
            
            # 创建进程间通信队列
            self.control_queue = self.shared_manager.Queue(maxsize=100)
            self.data_queue = self.shared_manager.Queue(maxsize=1000)
            
            # 初始化资源调度器
            if self.config['resource_scheduler']['enabled']:
                self.resource_scheduler = ProcessResourceManager()
            
            # 初始化性能监控
            if self.config['performance_monitor']['enabled']:
                monitor_config = {
                    'collection_interval': self.config['performance_monitor']['collection_interval'],
                    'db_path': 'das_performance.db'
                }
                self.performance_monitor = PerformanceMonitor(monitor_config)
            
            # 创建主窗口
            self.main_window = MainWindow()
            self.main_window.setWindowTitle(ui_config['window_title'])
            self.main_window.resize(*ui_config['window_size'])
            
            # 启用多进程模式
            self.main_window.set_multiprocess_mode(True)
            
            # 设置控制回调函数
            self.main_window._control_callback = self._handle_ui_control
            
            # 创建数据更新定时器
            self.data_timer = QTimer()
            self.data_timer.timeout.connect(self._update_ui_data)
            self.data_timer.setInterval(ui_config['update_interval'])
            
            logger.info("DAS系统初始化完成（UI主线程版本）")
            return True
            
        except Exception as e:
            logger.error(f"系统初始化错误: {e}")
            return False
    
    def start_data_processes(self):
        """启动数据处理子进程"""
        try:
            logger.info("启动数据处理子进程")
            
            # 启动数据采集进程
            if self.config['data_acquisition']['enabled']:
                acq_process = mp.Process(
                    target=self._run_data_acquisition_process,
                    args=(self.config, self.stop_event, self.data_queue),
                    name="DataAcquisition",
                    daemon=False
                )
                acq_process.start()
                self.data_processes['acquisition'] = acq_process
                logger.info("数据采集进程已启动")
            
            # 启动数据处理进程
            if self.config['data_processing']['enabled']:
                proc_process = mp.Process(
                    target=self._run_data_processing_process,
                    args=(self.config, self.stop_event, self.data_queue, self.control_queue),
                    name="DataProcessing",
                    daemon=False
                )
                proc_process.start()
                self.data_processes['processing'] = proc_process
                logger.info("数据处理进程已启动")
            
            logger.info("所有数据处理子进程启动完成")
            
        except Exception as e:
            logger.error(f"启动数据处理子进程错误: {e}")
            raise
    
    @staticmethod
    def _run_data_acquisition_process(config, stop_event, data_queue):
        """运行数据采集进程"""
        try:
            logger.info("数据采集进程开始运行")
            
            # 这里实现数据采集逻辑
            # 模拟数据采集
            import numpy as np
            
            sample_rate = config['data_acquisition']['sample_rate']
            channels = config['data_acquisition']['channels']
            
            while not stop_event.is_set():
                try:
                    # 生成模拟数据
                    data = np.random.randn(channels, 100).astype(np.float32)
                    
                    # 发送数据到处理进程
                    data_msg = {
                        'type': 'raw_data',
                        'data': data,
                        'timestamp': time.time(),
                        'sample_rate': sample_rate,
                        'channels': channels
                    }
                    
                    try:
                        data_queue.put(data_msg, timeout=0.1)
                    except:
                        pass  # 队列满时跳过
                    
                    time.sleep(1.0 / sample_rate * 100)  # 模拟采集间隔
                    
                except Exception as e:
                    logger.error(f"数据采集错误: {e}")
                    time.sleep(0.1)
            
            logger.info("数据采集进程正常退出")
            
        except Exception as e:
            logger.error(f"数据采集进程错误: {e}")
    
    @staticmethod
    def _run_data_processing_process(config, stop_event, data_queue, control_queue):
        """运行数据处理进程"""
        try:
            logger.info("数据处理进程开始运行")
            
            # 这里实现数据处理逻辑
            import numpy as np
            
            while not stop_event.is_set():
                try:
                    # 从数据队列获取数据
                    try:
                        data_msg = data_queue.get(timeout=1.0)
                    except:
                        continue
                    
                    if data_msg['type'] == 'raw_data':
                        # 处理数据（简单的FFT示例）
                        raw_data = data_msg['data']
                        fft_data = np.fft.fft(raw_data, axis=1)
                        
                        # 发送处理结果到UI
                        processed_msg = {
                            'type': 'processed_data',
                            'raw_data': raw_data,
                            'fft_data': np.abs(fft_data),
                            'timestamp': data_msg['timestamp'],
                            'sample_rate': data_msg['sample_rate'],
                            'channels': data_msg['channels']
                        }
                        
                        # 这里可以通过共享内存或其他方式传递给UI
                        # 暂时使用控制队列传递小量数据
                        try:
                            control_queue.put(processed_msg, timeout=0.1)
                        except:
                            pass  # 队列满时跳过
                    
                except Exception as e:
                    logger.error(f"数据处理错误: {e}")
                    time.sleep(0.1)
            
            logger.info("数据处理进程正常退出")
            
        except Exception as e:
            logger.error(f"数据处理进程错误: {e}")
    
    def _update_ui_data(self):
        """更新UI数据"""
        try:
            # 从控制队列获取处理后的数据
            while True:
                try:
                    msg = self.control_queue.get_nowait()
                    
                    if msg['type'] == 'processed_data':
                        # 更新UI显示
                        if hasattr(self.main_window, 'update_data'):
                            self.main_window.update_data(msg)
                        elif hasattr(self.main_window, 'update_display_data'):
                            # 转换数据格式以匹配UI接口
                            display_data = {
                                'waveform': msg.get('raw_data'),
                                'spectrum': msg.get('fft_data'),
                                'timestamp': msg.get('timestamp'),
                                'sample_rate': msg.get('sample_rate'),
                                'channels': msg.get('channels')
                            }
                            self.main_window.update_display_data(display_data)
                    
                except Empty:
                    break
                except Exception as e:
                    logger.error(f"处理UI数据更新错误: {e}")
                    break
                    
        except Exception as e:
            logger.error(f"UI数据更新错误: {e}")
    
    def _handle_ui_control(self, command: str):
        """处理UI控制指令"""
        try:
            logger.info(f"UI控制指令: {command}")
            
            if command in ['shutdown', 'ui_shutdown']:
                logger.info(f"收到{command}指令，正在关闭系统...")
                self.shutdown()
            
        except Exception as e:
            logger.error(f"处理UI控制指令错误: {e}")
    
    def start(self):
        """启动系统"""
        try:
            if self.running:
                logger.warning("系统已在运行中")
                return
            
            logger.info("启动DAS系统（UI主线程版本）")
            
            # 启动性能监控
            if self.performance_monitor:
                self.performance_monitor.start_monitoring()
                logger.info("性能监控已启动")
            
            # 启动数据处理子进程
            self.start_data_processes()
            
            # 启动UI数据更新定时器
            self.data_timer.start()
            
            # 显示主窗口
            self.main_window.show()
            
            self.running = True
            logger.info("DAS系统启动完成（UI主线程版本）")
            
            # 运行Qt事件循环（阻塞）
            exit_code = self.app.exec()
            logger.info(f"Qt应用程序退出，退出码: {exit_code}")
            
        except Exception as e:
            logger.error(f"系统启动错误: {e}")
            self.shutdown()
            raise
    
    def shutdown(self):
        """关闭系统"""
        try:
            if not self.running:
                return
            
            logger.info("开始关闭DAS系统")
            self.running = False
            
            # 设置停止事件
            self.stop_event.set()
            
            # 停止UI更新定时器
            if self.data_timer:
                self.data_timer.stop()
            
            # 关闭主窗口
            if self.main_window:
                self.main_window.close()
            
            # 等待子进程结束
            for name, process in self.data_processes.items():
                if process.is_alive():
                    logger.info(f"等待{name}进程结束...")
                    process.join(timeout=5.0)
                    if process.is_alive():
                        logger.warning(f"强制终止{name}进程")
                        process.terminate()
                        process.join(timeout=2.0)
            
            # 停止性能监控
            if self.performance_monitor:
                self.performance_monitor.stop_monitoring()
            
            # 退出Qt应用程序
            if self.app:
                self.app.quit()
            
            logger.info("DAS系统关闭完成")
            
        except Exception as e:
            logger.error(f"系统关闭错误: {e}")


# 为了兼容性，创建别名
MultiprocessDASSystem = DASSystemManagerUIMain


class MultiprocessDASSystem(DASSystemManagerUIMain):
    """多进程DAS系统 - 兼容性包装类"""
    
    def __init__(self, config_file: str = None):
        super().__init__(config_file)
        self.initialized = False
    
    def run(self):
        """运行系统"""
        try:
            # 初始化系统
            if not self.initialize():
                logger.error("系统初始化失败")
                return 1
            
            self.initialized = True
            
            # 启动系统
            self.start()
            return 0
            
        except KeyboardInterrupt:
            logger.info("用户中断程序")
            self.close_system()
            return 0
        except Exception as e:
            logger.error(f"系统运行错误: {e}")
            self.close_system()
            return 1
    
    def close_system(self):
        """关闭系统"""
        try:
            logger.info("开始关闭多进程DAS系统")
            
            # 设置停止事件
            if hasattr(self, 'stop_event'):
                self.stop_event.set()
            
            # 强制终止所有子进程
            for name, process in self.data_processes.items():
                if process.is_alive():
                    logger.info(f"强制终止{name}进程")
                    process.terminate()
                    process.join(timeout=1.0)
                    if process.is_alive():
                        process.kill()
                        logger.warning(f"已强制杀死{name}进程")
            
            # 调用父类关闭方法
            self.shutdown()
            
            # 确保Qt应用程序退出
            if self.app and self.app.instance():
                self.app.quit()
                self.app.processEvents()
            
            logger.info("多进程DAS系统关闭完成")
            
        except Exception as e:
            logger.error(f"关闭系统时发生错误: {e}")


def main():
    """主函数"""
    parser = argparse.ArgumentParser(description='高性能多核多进程多线程DAS系统（UI主线程版本）')
    parser.add_argument('--config', '-c', type=str, help='配置文件路径')
    parser.add_argument('--log-level', '-l', type=str, default='INFO', 
                       choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'],
                       help='日志级别')
    
    args = parser.parse_args()
    
    # 设置信号处理
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    
    try:
        # 创建系统管理器
        manager = DASSystemManagerUIMain(args.config)
        
        logger.info("启动高性能多核多进程多线程DAS系统（UI主线程版本）")
        
        # 初始化系统
        if not manager.initialize():
            logger.error("系统初始化失败")
            return 1
        
        # 启动系统
        manager.start()
        
    except KeyboardInterrupt:
        logger.info("用户中断程序")
    except Exception as e:
        logger.error(f"程序运行错误: {e}")
        return 1
    
    return 0


if __name__ == "__main__":
    # 设置多进程启动方法
    mp.set_start_method('spawn', force=True)
    
    sys.exit(main())