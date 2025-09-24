"""
多通道数据采集系统的进程间通信机制

该模块实现主进程与通道处理进程之间的通信功能，包括：
- 进程控制命令传递
- 状态信息同步
- 错误信息传递
- 配置参数更新
"""

import os
import sys
import time
import threading
import multiprocessing as mp
from typing import Dict, Any, Optional, List, Callable
from enum import IntEnum
from dataclasses import dataclass
from queue import Queue, Empty
from PySide6.QtCore import QObject, QTimer, Signal, QThread

from .shared_memory_structure import ChannelMemoryConfig, ChannelStatus, ErrorCode


class ProcessCommand(IntEnum):
    """进程控制命令枚举"""
    START = 1           # 启动处理
    STOP = 2            # 停止处理
    PAUSE = 3           # 暂停处理
    RESUME = 4          # 恢复处理
    UPDATE_CONFIG = 5   # 更新配置
    GET_STATUS = 6      # 获取状态
    SHUTDOWN = 7        # 关闭进程


class MessageType(IntEnum):
    """消息类型枚举"""
    COMMAND = 1         # 控制命令
    STATUS = 2          # 状态信息
    ERROR = 3           # 错误信息
    DATA = 4            # 数据信息
    CONFIG = 5          # 配置信息


@dataclass
class ProcessMessage:
    """进程间消息结构"""
    message_type: MessageType
    channel_id: int
    command: Optional[ProcessCommand] = None
    data: Optional[Dict[str, Any]] = None
    timestamp: float = 0.0
    
    def __post_init__(self):
        if self.timestamp == 0.0:
            self.timestamp = time.time()


class ProcessCommunicationManager(QObject):
    """进程间通信管理器"""
    
    # 信号定义
    process_status_changed = Signal(int, int)  # channel_id, status
    process_error_occurred = Signal(int, int, str)  # channel_id, error_code, message
    process_data_updated = Signal(int, dict)  # channel_id, data
    
    def __init__(self, parent=None):
        """
        初始化进程通信管理器
        
        Args:
            parent: 父对象
        """
        super().__init__(parent)
        
        # 进程管理
        self.processes = {}  # channel_id -> Process
        self.command_queues = {}  # channel_id -> Queue (主进程 -> 子进程)
        self.status_queues = {}  # channel_id -> Queue (子进程 -> 主进程)
        self.stop_events = {}  # channel_id -> Event
        
        # 状态监控线程
        self.status_monitor_thread = None
        self.is_monitoring = False
        
        # 配置缓存
        self.channel_configs = {}
        self.process_configs = {}
        
    def initialize_channel_communication(self, channel_id: int, 
                                       channel_config: ChannelMemoryConfig,
                                       process_config: Dict[str, Any]) -> bool:
        """
        初始化通道通信
        
        Args:
            channel_id: 通道ID
            channel_config: 通道内存配置
            process_config: 进程配置
            
        Returns:
            bool: 初始化成功返回True
        """
        try:
            # 创建通信队列
            self.command_queues[channel_id] = mp.Queue()
            self.status_queues[channel_id] = mp.Queue()
            self.stop_events[channel_id] = mp.Event()
            
            # 缓存配置
            self.channel_configs[channel_id] = channel_config
            self.process_configs[channel_id] = process_config
            
            print(f"通道 {channel_id} 通信初始化成功")
            return True
            
        except Exception as e:
            print(f"通道 {channel_id} 通信初始化失败: {str(e)}")
            return False
    
    def start_channel_process(self, channel_id: int) -> bool:
        """
        启动通道处理进程
        
        Args:
            channel_id: 通道ID
            
        Returns:
            bool: 启动成功返回True
        """
        if channel_id not in self.channel_configs:
            print(f"通道 {channel_id} 配置不存在")
            return False
            
        try:
            # 创建进程
            process = mp.Process(
                target=self._run_channel_process,
                args=(
                    channel_id,
                    self.channel_configs[channel_id],
                    self.process_configs[channel_id],
                    self.command_queues[channel_id],
                    self.status_queues[channel_id],
                    self.stop_events[channel_id]
                )
            )
            
            # 启动进程
            process.start()
            self.processes[channel_id] = process
            
            # 启动状态监控（如果尚未启动）
            if not self.is_monitoring:
                self._start_status_monitoring()
            
            print(f"通道 {channel_id} 进程启动成功，PID: {process.pid}")
            return True
            
        except Exception as e:
            print(f"通道 {channel_id} 进程启动失败: {str(e)}")
            return False
    
    def stop_channel_process(self, channel_id: int, timeout: float = 10.0) -> bool:
        """
        停止通道处理进程
        
        Args:
            channel_id: 通道ID
            timeout: 超时时间（秒）
            
        Returns:
            bool: 停止成功返回True
        """
        if channel_id not in self.processes:
            return True
            
        try:
            process = self.processes[channel_id]
            
            # 发送停止命令
            self.send_command(channel_id, ProcessCommand.SHUTDOWN)
            
            # 设置停止事件
            if channel_id in self.stop_events:
                self.stop_events[channel_id].set()
            
            # 等待进程结束
            process.join(timeout)
            
            if process.is_alive():
                print(f"通道 {channel_id} 进程未能正常停止，强制终止")
                process.terminate()
                process.join(2.0)
                
                if process.is_alive():
                    print(f"通道 {channel_id} 进程强制终止失败，使用kill")
                    process.kill()
            
            # 清理资源
            del self.processes[channel_id]
            print(f"通道 {channel_id} 进程停止成功")
            return True
            
        except Exception as e:
            print(f"通道 {channel_id} 进程停止失败: {str(e)}")
            return False
    
    def send_command(self, channel_id: int, command: ProcessCommand, 
                    data: Optional[Dict[str, Any]] = None) -> bool:
        """
        发送控制命令到通道进程
        
        Args:
            channel_id: 通道ID
            command: 控制命令
            data: 附加数据
            
        Returns:
            bool: 发送成功返回True
        """
        if channel_id not in self.command_queues:
            return False
            
        try:
            message = ProcessMessage(
                message_type=MessageType.COMMAND,
                channel_id=channel_id,
                command=command,
                data=data
            )
            
            self.command_queues[channel_id].put(message, timeout=1.0)
            return True
            
        except Exception as e:
            print(f"发送命令到通道 {channel_id} 失败: {str(e)}")
            return False
    
    def get_channel_status(self, channel_id: int) -> Optional[Dict[str, Any]]:
        """
        获取通道状态信息
        
        Args:
            channel_id: 通道ID
            
        Returns:
            Optional[Dict[str, Any]]: 状态信息
        """
        # 发送状态查询命令
        if not self.send_command(channel_id, ProcessCommand.GET_STATUS):
            return None
            
        # 等待状态响应
        try:
            if channel_id in self.status_queues:
                message = self.status_queues[channel_id].get(timeout=2.0)
                if message.message_type == MessageType.STATUS:
                    return message.data
        except Empty:
            pass
        except Exception as e:
            print(f"获取通道 {channel_id} 状态失败: {str(e)}")
            
        return None
    
    def update_channel_config(self, channel_id: int, 
                            config_updates: Dict[str, Any]) -> bool:
        """
        更新通道配置
        
        Args:
            channel_id: 通道ID
            config_updates: 配置更新
            
        Returns:
            bool: 更新成功返回True
        """
        # 更新本地配置缓存
        if channel_id in self.process_configs:
            self.process_configs[channel_id].update(config_updates)
        
        # 发送配置更新命令
        return self.send_command(channel_id, ProcessCommand.UPDATE_CONFIG, config_updates)
    
    def start_all_processes(self) -> bool:
        """启动所有通道进程"""
        success = True
        for channel_id in self.channel_configs.keys():
            if not self.start_channel_process(channel_id):
                success = False
        return success
    
    def stop_all_processes(self, timeout: float = 10.0) -> bool:
        """停止所有通道进程"""
        success = True
        
        # 停止状态监控
        self._stop_status_monitoring()
        
        # 停止所有进程
        for channel_id in list(self.processes.keys()):
            if not self.stop_channel_process(channel_id, timeout):
                success = False
        
        return success
    
    def cleanup(self):
        """清理所有资源"""
        try:
            # 停止所有进程
            self.stop_all_processes()
            
            # 清理队列和事件
            for queue in self.command_queues.values():
                try:
                    queue.close()
                except:
                    pass
                    
            for queue in self.status_queues.values():
                try:
                    queue.close()
                except:
                    pass
            
            # 清理字典
            self.processes.clear()
            self.command_queues.clear()
            self.status_queues.clear()
            self.stop_events.clear()
            self.channel_configs.clear()
            self.process_configs.clear()
            
            print("进程通信管理器清理完成")
            
        except Exception as e:
            print(f"进程通信管理器清理异常: {str(e)}")
    
    def _run_channel_process(self, channel_id: int, 
                           channel_config: ChannelMemoryConfig,
                           process_config: Dict[str, Any],
                           command_queue: mp.Queue,
                           status_queue: mp.Queue,
                           stop_event: mp.Event):
        """
        通道进程主函数
        
        Args:
            channel_id: 通道ID
            channel_config: 通道配置
            process_config: 进程配置
            command_queue: 命令队列
            status_queue: 状态队列
            stop_event: 停止事件
        """
        try:
            # 导入通道处理器（避免循环导入）
            from .channel_process_worker import ChannelProcessWorker
            from PySide6.QtWidgets import QApplication
            
            # 创建Qt应用程序实例
            app = QApplication.instance()
            if app is None:
                app = QApplication(sys.argv)
            
            # 创建通道处理器
            worker = ChannelProcessWorker(channel_config, process_config)
            
            # 初始化处理器
            if not worker.initialize():
                status_queue.put(ProcessMessage(
                    MessageType.ERROR,
                    channel_id,
                    data={'error': '处理器初始化失败'}
                ))
                return
            
            # 发送初始化完成状态
            status_queue.put(ProcessMessage(
                MessageType.STATUS,
                channel_id,
                data={'status': 'initialized'}
            ))
            
            # 主循环
            while not stop_event.is_set():
                try:
                    # 处理命令
                    try:
                        message = command_queue.get(timeout=0.1)
                        self._handle_process_command(worker, message, status_queue)
                    except Empty:
                        pass
                    
                    # 处理Qt事件
                    app.processEvents()
                    
                    # 定期发送状态更新
                    if time.time() % 5 < 0.1:  # 每5秒发送一次状态
                        status_info = worker.get_status()
                        status_queue.put(ProcessMessage(
                            MessageType.STATUS,
                            channel_id,
                            data=status_info
                        ))
                    
                    time.sleep(0.01)
                    
                except Exception as e:
                    status_queue.put(ProcessMessage(
                        MessageType.ERROR,
                        channel_id,
                        data={'error': str(e)}
                    ))
                    break
            
        except Exception as e:
            try:
                status_queue.put(ProcessMessage(
                    MessageType.ERROR,
                    channel_id,
                    data={'error': f'进程异常: {str(e)}'}
                ))
            except:
                pass
        finally:
            # 清理资源
            try:
                worker.cleanup()
            except:
                pass
            print(f"通道 {channel_id} 进程退出")
    
    def _handle_process_command(self, worker, message: ProcessMessage, 
                              status_queue: mp.Queue):
        """
        处理进程命令
        
        Args:
            worker: 通道处理器
            message: 命令消息
            status_queue: 状态队列
        """
        try:
            if message.command == ProcessCommand.START:
                success = worker.start_processing()
                status_queue.put(ProcessMessage(
                    MessageType.STATUS,
                    message.channel_id,
                    data={'command_result': 'start', 'success': success}
                ))
                
            elif message.command == ProcessCommand.STOP:
                success = worker.stop_processing()
                status_queue.put(ProcessMessage(
                    MessageType.STATUS,
                    message.channel_id,
                    data={'command_result': 'stop', 'success': success}
                ))
                
            elif message.command == ProcessCommand.GET_STATUS:
                status_info = worker.get_status()
                status_queue.put(ProcessMessage(
                    MessageType.STATUS,
                    message.channel_id,
                    data=status_info
                ))
                
            elif message.command == ProcessCommand.UPDATE_CONFIG:
                # 更新配置（这里可以扩展具体的配置更新逻辑）
                status_queue.put(ProcessMessage(
                    MessageType.STATUS,
                    message.channel_id,
                    data={'command_result': 'config_updated', 'success': True}
                ))
                
        except Exception as e:
            status_queue.put(ProcessMessage(
                MessageType.ERROR,
                message.channel_id,
                data={'error': f'命令处理异常: {str(e)}'}
            ))
    
    def _start_status_monitoring(self):
        """启动状态监控线程"""
        if self.is_monitoring:
            return
            
        self.status_monitor_thread = threading.Thread(
            target=self._status_monitor_loop,
            daemon=True
        )
        self.is_monitoring = True
        self.status_monitor_thread.start()
        print("状态监控线程启动")
    
    def _stop_status_monitoring(self):
        """停止状态监控线程"""
        self.is_monitoring = False
        if self.status_monitor_thread and self.status_monitor_thread.is_alive():
            self.status_monitor_thread.join(timeout=2.0)
        print("状态监控线程停止")
    
    def _status_monitor_loop(self):
        """状态监控循环"""
        while self.is_monitoring:
            try:
                # 检查所有状态队列
                for channel_id, status_queue in self.status_queues.items():
                    try:
                        message = status_queue.get(timeout=0.1)
                        self._handle_status_message(message)
                    except Empty:
                        continue
                    except Exception as e:
                        print(f"处理通道 {channel_id} 状态消息异常: {str(e)}")
                        
            except Exception as e:
                print(f"状态监控循环异常: {str(e)}")
                
            time.sleep(0.01)
    
    def _handle_status_message(self, message: ProcessMessage):
        """
        处理状态消息
        
        Args:
            message: 状态消息
        """
        try:
            if message.message_type == MessageType.STATUS:
                self.process_status_changed.emit(message.channel_id, 0)
                self.process_data_updated.emit(message.channel_id, message.data or {})
                
            elif message.message_type == MessageType.ERROR:
                error_info = message.data or {}
                self.process_error_occurred.emit(
                    message.channel_id,
                    ErrorCode.PROCESS_CRASH,
                    error_info.get('error', '未知错误')
                )
                
        except Exception as e:
            print(f"处理状态消息异常: {str(e)}")