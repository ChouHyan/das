"""
多通道数据采集系统核心模块

该模块包含基于QSharedMemory的多进程数据采集系统的核心组件：
- 共享内存数据结构和管理
- 多进程通信和同步控制
- UI集成接口和数据读取
- 错误处理和数据校验
"""

from .shared_memory_structure import (
    ChannelStatus, ErrorCode, DataHeader, StatusFlags, 
    ChannelMemoryConfig, SharedMemoryLayout, SharedMemoryFormatter
)

from .shared_memory_manager import (
    ChannelSharedMemory, MultiChannelSharedMemoryManager
)

from .channel_process_worker import (
    ChannelProcessWorker
)

from .process_communication import (
    ProcessCommand, MessageType, ProcessMessage,
    ProcessCommunicationManager
)

from .ui_integration import (
    MultiProcessDataSystem, UIDataReader
)

from .error_handling import (
    SystemErrorLevel, ErrorCategory, SystemError,
    DataValidator, SharedMemoryMonitor, SystemErrorHandler,
    create_system_error
)

__version__ = "1.0.0"
__author__ = "DAS Team"
__description__ = "基于QSharedMemory的多通道数据采集系统"

# 导出主要类和函数
__all__ = [
    # 数据结构
    'ChannelStatus', 'ErrorCode', 'DataHeader', 'StatusFlags',
    'ChannelMemoryConfig', 'SharedMemoryLayout', 'DataFormatter',
    
    # 共享内存管理
    'ChannelSharedMemory', 'MultiChannelSharedMemoryManager',
    
    # 进程工作器
    'ChannelProcessWorker',
    
    # 进程通信
    'ProcessCommand', 'MessageType', 'ProcessMessage',
    'ProcessCommunicationManager',
    
    # UI集成
    'MultiProcessDataSystem', 'UIDataReader',
    
    # 错误处理
    'SystemErrorLevel', 'ErrorCategory', 'SystemError',
    'DataValidator', 'SharedMemoryMonitor', 'SystemErrorHandler',
    'create_system_error'
]