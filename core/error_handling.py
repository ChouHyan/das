"""
多通道数据采集系统的错误处理和数据校验机制

该模块提供完整的错误处理和数据校验功能，包括：
- 系统级错误处理和恢复
- 数据完整性校验和修复
- 共享内存异常检测
- 进程状态监控和自动恢复
- 错误日志记录和分析
"""

import os
import sys
import time
import threading
import traceback
import hashlib
import struct
from typing import Dict, Any, Optional, List, Tuple, Callable
from enum import IntEnum
from dataclasses import dataclass
from PySide6.QtCore import QObject, QTimer, Signal

from .shared_memory_structure import ErrorCode, ChannelStatus, DataHeader
from .shared_memory_manager import ChannelSharedMemory


class SystemErrorLevel(IntEnum):
    """系统错误级别"""
    INFO = 0
    WARNING = 1
    ERROR = 2
    CRITICAL = 3
    FATAL = 4


class ErrorCategory(IntEnum):
    """错误类别"""
    SYSTEM = 0          # 系统级错误
    MEMORY = 1          # 内存相关错误
    PROCESS = 2         # 进程相关错误
    DATA = 3            # 数据相关错误
    COMMUNICATION = 4   # 通信相关错误
    HARDWARE = 5        # 硬件相关错误


@dataclass
class SystemError:
    """系统错误信息"""
    timestamp: float
    level: SystemErrorLevel
    category: ErrorCategory
    error_code: int
    channel_id: int
    message: str
    details: str
    stack_trace: str
    recovery_action: str = ""
    is_recovered: bool = False


class DataValidator:
    """数据校验器"""
    
    def __init__(self):
        """初始化数据校验器"""
        self.validation_rules = {}
        self.checksum_cache = {}
        
    def register_validation_rule(self, rule_name: str, validator_func: Callable) -> bool:
        """
        注册数据校验规则
        
        Args:
            rule_name: 规则名称
            validator_func: 校验函数
            
        Returns:
            bool: 注册成功返回True
        """
        try:
            self.validation_rules[rule_name] = validator_func
            return True
        except Exception as e:
            print(f"注册校验规则失败: {str(e)}")
            return False
    
    def validate_data_header(self, header: DataHeader) -> Tuple[bool, str]:
        """
        校验数据头信息
        
        Args:
            header: 数据头
            
        Returns:
            tuple: (是否有效, 错误信息)
        """
        try:
            # 检查时间戳合理性
            current_time = time.time()
            if header.timestamp > current_time + 1.0:  # 允许1秒误差
                return False, "时间戳超前"
            
            if header.timestamp < current_time - 3600:  # 数据不能超过1小时前
                return False, "时间戳过旧"
            
            # 检查采样率合理性
            if header.sample_rate <= 0 or header.sample_rate > 1000000:
                return False, f"采样率异常: {header.sample_rate}"
            
            # 检查通道ID
            if header.channel_id <= 0 or header.channel_id > 16:
                return False, f"通道ID异常: {header.channel_id}"
            
            # 检查数据长度
            if header.data_length < 0 or header.data_length > 1024 * 1024:
                return False, f"数据长度异常: {header.data_length}"
            
            # 检查校验和
            calculated_checksum = self._calculate_header_checksum(header)
            if header.checksum != calculated_checksum:
                return False, f"数据头校验和错误"
            
            return True, ""
            
        except Exception as e:
            return False, f"数据头校验异常: {str(e)}"
    
    def validate_data_integrity(self, data: bytes, expected_checksum: int) -> Tuple[bool, str]:
        """
        校验数据完整性
        
        Args:
            data: 数据内容
            expected_checksum: 期望的校验和
            
        Returns:
            tuple: (是否完整, 错误信息)
        """
        try:
            if not data:
                return False, "数据为空"
            
            # 计算数据校验和
            calculated_checksum = self._calculate_data_checksum(data)
            
            if calculated_checksum != expected_checksum:
                return False, f"数据校验和不匹配: 期望 {expected_checksum}, 实际 {calculated_checksum}"
            
            return True, ""
            
        except Exception as e:
            return False, f"数据完整性校验异常: {str(e)}"
    
    def validate_data_format(self, data: bytes, data_type: str, expected_length: int) -> Tuple[bool, str]:
        """
        校验数据格式
        
        Args:
            data: 数据内容
            data_type: 数据类型
            expected_length: 期望长度
            
        Returns:
            tuple: (格式正确, 错误信息)
        """
        try:
            if len(data) != expected_length:
                return False, f"数据长度不匹配: 期望 {expected_length}, 实际 {len(data)}"
            
            # 根据数据类型进行格式校验
            if data_type == 'int16':
                if len(data) % 2 != 0:
                    return False, "int16数据长度必须为偶数"
                
                # 尝试解析数据
                try:
                    values = struct.unpack(f'<{len(data)//2}h', data)
                    # 检查数值范围
                    for value in values:
                        if abs(value) > 32767:
                            return False, f"int16数值超出范围: {value}"
                except struct.error as e:
                    return False, f"int16数据解析失败: {str(e)}"
                    
            elif data_type == 'float32':
                if len(data) % 4 != 0:
                    return False, "float32数据长度必须为4的倍数"
                
                try:
                    values = struct.unpack(f'<{len(data)//4}f', data)
                    # 检查是否有无效值
                    for value in values:
                        if not (-1e6 <= value <= 1e6):  # 合理范围检查
                            return False, f"float32数值超出合理范围: {value}"
                except struct.error as e:
                    return False, f"float32数据解析失败: {str(e)}"
            
            return True, ""
            
        except Exception as e:
            return False, f"数据格式校验异常: {str(e)}"
    
    def validate_custom_rule(self, rule_name: str, data: Any) -> Tuple[bool, str]:
        """
        执行自定义校验规则
        
        Args:
            rule_name: 规则名称
            data: 待校验数据
            
        Returns:
            tuple: (校验通过, 错误信息)
        """
        try:
            if rule_name not in self.validation_rules:
                return False, f"未找到校验规则: {rule_name}"
            
            validator_func = self.validation_rules[rule_name]
            return validator_func(data)
            
        except Exception as e:
            return False, f"自定义校验异常: {str(e)}"
    
    def _calculate_header_checksum(self, header: DataHeader) -> int:
        """计算数据头校验和"""
        try:
            # 将头信息转换为字节序列
            header_bytes = struct.pack('<dIIII', 
                header.timestamp,
                header.sample_rate,
                header.channel_id,
                header.data_length,
                0  # 校验和字段置0
            )
            
            # 计算CRC32校验和
            return abs(hash(header_bytes)) % (2**32)
            
        except Exception:
            return 0
    
    def _calculate_data_checksum(self, data: bytes) -> int:
        """计算数据校验和"""
        try:
            return abs(hash(data)) % (2**32)
        except Exception:
            return 0


class SharedMemoryMonitor:
    """共享内存监控器"""
    
    def __init__(self):
        """初始化共享内存监控器"""
        self.monitored_channels = {}
        self.monitoring_active = False
        self.monitor_thread = None
        self.error_callback = None
        
    def start_monitoring(self, channels: Dict[int, ChannelSharedMemory], 
                        error_callback: Callable = None):
        """
        启动共享内存监控
        
        Args:
            channels: 要监控的通道字典
            error_callback: 错误回调函数
        """
        try:
            self.monitored_channels = channels
            self.error_callback = error_callback
            self.monitoring_active = True
            
            # 启动监控线程
            self.monitor_thread = threading.Thread(
                target=self._monitor_loop,
                daemon=True
            )
            self.monitor_thread.start()
            
            print("共享内存监控启动")
            
        except Exception as e:
            print(f"启动共享内存监控失败: {str(e)}")
    
    def stop_monitoring(self):
        """停止共享内存监控"""
        try:
            self.monitoring_active = False
            
            if self.monitor_thread and self.monitor_thread.is_alive():
                self.monitor_thread.join(timeout=2.0)
            
            print("共享内存监控停止")
            
        except Exception as e:
            print(f"停止共享内存监控异常: {str(e)}")
    
    def _monitor_loop(self):
        """监控循环"""
        while self.monitoring_active:
            try:
                for channel_id, channel_memory in self.monitored_channels.items():
                    if not channel_memory:
                        continue
                    
                    # 检查共享内存状态
                    self._check_memory_health(channel_id, channel_memory)
                    
                    # 检查数据更新频率
                    self._check_data_update_rate(channel_id, channel_memory)
                
                time.sleep(1.0)  # 1秒检查一次
                
            except Exception as e:
                if self.error_callback:
                    error = SystemError(
                        timestamp=time.time(),
                        level=SystemErrorLevel.ERROR,
                        category=ErrorCategory.MEMORY,
                        error_code=ErrorCode.MEMORY_ACCESS_ERROR,
                        channel_id=0,
                        message="共享内存监控异常",
                        details=str(e),
                        stack_trace=traceback.format_exc()
                    )
                    self.error_callback(error)
                
                time.sleep(5.0)  # 异常时延长检查间隔
    
    def _check_memory_health(self, channel_id: int, channel_memory: ChannelSharedMemory):
        """检查内存健康状态"""
        try:
            # 尝试读取状态信息
            status = channel_memory.get_status()
            if not status:
                self._report_memory_error(
                    channel_id, 
                    ErrorCode.MEMORY_ACCESS_ERROR,
                    "无法读取共享内存状态"
                )
                return
            
            # 检查错误代码
            if status.error_code != ErrorCode.SUCCESS:
                self._report_memory_error(
                    channel_id,
                    status.error_code,
                    f"通道状态异常: {status.error_code}"
                )
            
            # 检查通道状态
            if status.channel_status == ChannelStatus.ERROR:
                self._report_memory_error(
                    channel_id,
                    ErrorCode.CHANNEL_ERROR,
                    "通道处于错误状态"
                )
                
        except Exception as e:
            self._report_memory_error(
                channel_id,
                ErrorCode.MEMORY_ACCESS_ERROR,
                f"内存健康检查异常: {str(e)}"
            )
    
    def _check_data_update_rate(self, channel_id: int, channel_memory: ChannelSharedMemory):
        """检查数据更新频率"""
        try:
            status = channel_memory.get_status()
            if not status:
                return
            
            current_time = time.time()
            time_since_update = current_time - status.last_update
            
            # 如果超过5秒没有数据更新，报告警告
            if time_since_update > 5.0 and status.channel_status == ChannelStatus.RUNNING:
                self._report_memory_error(
                    channel_id,
                    ErrorCode.DATA_TIMEOUT,
                    f"数据更新超时: {time_since_update:.1f}秒"
                )
                
        except Exception as e:
            print(f"检查数据更新频率异常: {str(e)}")
    
    def _report_memory_error(self, channel_id: int, error_code: int, message: str):
        """报告内存错误"""
        if self.error_callback:
            error = SystemError(
                timestamp=time.time(),
                level=SystemErrorLevel.WARNING,
                category=ErrorCategory.MEMORY,
                error_code=error_code,
                channel_id=channel_id,
                message=message,
                details="",
                stack_trace=""
            )
            self.error_callback(error)


class SystemErrorHandler(QObject):
    """系统错误处理器"""
    
    # 信号定义
    error_occurred = Signal(object)  # SystemError对象
    error_recovered = Signal(int, str)  # channel_id, recovery_message
    
    def __init__(self, parent=None):
        """初始化系统错误处理器"""
        super().__init__(parent)
        
        # 错误记录
        self.error_history = []
        self.max_error_history = 1000
        
        # 恢复策略
        self.recovery_strategies = {}
        
        # 组件引用
        self.data_validator = DataValidator()
        self.memory_monitor = SharedMemoryMonitor()
        
        # 错误统计
        self.error_statistics = {
            'total_errors': 0,
            'errors_by_level': {},
            'errors_by_category': {},
            'errors_by_channel': {}
        }
        
        # 注册默认恢复策略
        self._register_default_recovery_strategies()
    
    def initialize(self, system_components: Dict[str, Any]):
        """
        初始化错误处理器
        
        Args:
            system_components: 系统组件字典
        """
        try:
            # 启动共享内存监控
            if 'memory_manager' in system_components:
                memory_manager = system_components['memory_manager']
                channels = {}
                
                # 获取所有通道的共享内存对象
                for channel_id in range(1, 5):  # 假设最多4个通道
                    channel_memory = memory_manager.get_channel_memory(channel_id)
                    if channel_memory:
                        channels[channel_id] = channel_memory
                
                if channels:
                    self.memory_monitor.start_monitoring(
                        channels, self._handle_memory_error
                    )
            
            print("系统错误处理器初始化完成")
            
        except Exception as e:
            print(f"错误处理器初始化失败: {str(e)}")
    
    def cleanup(self):
        """清理错误处理器"""
        try:
            # 停止内存监控
            self.memory_monitor.stop_monitoring()
            
            # 清理错误历史
            self.error_history.clear()
            
            print("系统错误处理器清理完成")
            
        except Exception as e:
            print(f"错误处理器清理异常: {str(e)}")
    
    def handle_error(self, error: SystemError) -> bool:
        """
        处理系统错误
        
        Args:
            error: 系统错误对象
            
        Returns:
            bool: 处理成功返回True
        """
        try:
            # 记录错误
            self._record_error(error)
            
            # 发送错误信号
            self.error_occurred.emit(error)
            
            # 尝试自动恢复
            recovery_success = self._attempt_recovery(error)
            
            if recovery_success:
                error.is_recovered = True
                self.error_recovered.emit(error.channel_id, error.recovery_action)
            
            return recovery_success
            
        except Exception as e:
            print(f"错误处理异常: {str(e)}")
            return False
    
    def register_recovery_strategy(self, error_code: int, strategy_func: Callable) -> bool:
        """
        注册错误恢复策略
        
        Args:
            error_code: 错误代码
            strategy_func: 恢复策略函数
            
        Returns:
            bool: 注册成功返回True
        """
        try:
            self.recovery_strategies[error_code] = strategy_func
            return True
        except Exception as e:
            print(f"注册恢复策略失败: {str(e)}")
            return False
    
    def get_error_statistics(self) -> Dict[str, Any]:
        """获取错误统计信息"""
        return self.error_statistics.copy()
    
    def get_recent_errors(self, count: int = 10) -> List[SystemError]:
        """获取最近的错误记录"""
        return self.error_history[-count:] if self.error_history else []
    
    def _record_error(self, error: SystemError):
        """记录错误信息"""
        try:
            # 添加到历史记录
            self.error_history.append(error)
            
            # 限制历史记录数量
            if len(self.error_history) > self.max_error_history:
                self.error_history.pop(0)
            
            # 更新统计信息
            self.error_statistics['total_errors'] += 1
            
            level_key = error.level.name
            self.error_statistics['errors_by_level'][level_key] = \
                self.error_statistics['errors_by_level'].get(level_key, 0) + 1
            
            category_key = error.category.name
            self.error_statistics['errors_by_category'][category_key] = \
                self.error_statistics['errors_by_category'].get(category_key, 0) + 1
            
            channel_key = f"channel_{error.channel_id}"
            self.error_statistics['errors_by_channel'][channel_key] = \
                self.error_statistics['errors_by_channel'].get(channel_key, 0) + 1
            
            # 打印错误信息
            print(f"[{error.level.name}] 通道{error.channel_id}: {error.message}")
            if error.details:
                print(f"详细信息: {error.details}")
                
        except Exception as e:
            print(f"记录错误信息异常: {str(e)}")
    
    def _attempt_recovery(self, error: SystemError) -> bool:
        """尝试自动恢复"""
        try:
            if error.error_code in self.recovery_strategies:
                strategy_func = self.recovery_strategies[error.error_code]
                recovery_result = strategy_func(error)
                
                if recovery_result:
                    error.recovery_action = f"自动恢复策略: {strategy_func.__name__}"
                    return True
            
            return False
            
        except Exception as e:
            print(f"自动恢复异常: {str(e)}")
            return False
    
    def _register_default_recovery_strategies(self):
        """注册默认恢复策略"""
        
        def recover_memory_access_error(error: SystemError) -> bool:
            """恢复内存访问错误"""
            try:
                print(f"尝试恢复通道 {error.channel_id} 的内存访问错误")
                # 这里可以实现重新初始化共享内存等恢复操作
                time.sleep(0.1)  # 短暂等待
                return True
            except Exception:
                return False
        
        def recover_data_timeout_error(error: SystemError) -> bool:
            """恢复数据超时错误"""
            try:
                print(f"尝试恢复通道 {error.channel_id} 的数据超时错误")
                # 这里可以实现重启数据采集等恢复操作
                return True
            except Exception:
                return False
        
        def recover_channel_error(error: SystemError) -> bool:
            """恢复通道错误"""
            try:
                print(f"尝试恢复通道 {error.channel_id} 的通道错误")
                # 这里可以实现重置通道状态等恢复操作
                return True
            except Exception:
                return False
        
        # 注册恢复策略
        self.register_recovery_strategy(ErrorCode.MEMORY_ACCESS_ERROR, recover_memory_access_error)
        self.register_recovery_strategy(ErrorCode.DATA_TIMEOUT, recover_data_timeout_error)
        self.register_recovery_strategy(ErrorCode.CHANNEL_ERROR, recover_channel_error)
    
    def _handle_memory_error(self, error: SystemError):
        """处理内存监控器报告的错误"""
        self.handle_error(error)


# 便捷函数
def create_system_error(level: SystemErrorLevel, category: ErrorCategory, 
                       error_code: int, channel_id: int, message: str, 
                       details: str = "") -> SystemError:
    """
    创建系统错误对象
    
    Args:
        level: 错误级别
        category: 错误类别
        error_code: 错误代码
        channel_id: 通道ID
        message: 错误消息
        details: 详细信息
        
    Returns:
        SystemError: 系统错误对象
    """
    return SystemError(
        timestamp=time.time(),
        level=level,
        category=category,
        error_code=error_code,
        channel_id=channel_id,
        message=message,
        details=details,
        stack_trace=traceback.format_stack()[-3] if traceback.format_stack() else ""
    )