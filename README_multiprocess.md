# 基于QSharedMemory的多通道数据采集系统

## 系统概述

本系统实现了基于QSharedMemory的多进程数据采集架构，将原有的单进程多线程架构升级为多进程架构，提供更好的性能隔离和系统稳定性。

## 架构设计

### 进程架构
```
主进程（UI线程+设备管理线程）
├── 通道1处理进程
│   ├── 数据处理线程
│   ├── 存储线程
│   └── 网络线程
└── 通道2处理进程
    ├── 数据处理线程
    ├── 存储线程
    └── 网络线程
```

### 核心组件

#### 1. 共享内存管理 (`core/shared_memory_manager.py`)
- **ChannelSharedMemory**: 单通道共享内存管理
- **MultiChannelSharedMemoryManager**: 多通道共享内存统一管理
- 支持环形缓冲区、数据同步、状态监控

#### 2. 数据结构定义 (`core/shared_memory_structure.py`)
- **DataHeader**: 数据头信息结构
- **StatusFlags**: 状态标志位定义
- **ChannelMemoryConfig**: 通道内存配置
- **SharedMemoryLayout**: 内存布局计算器

#### 3. 进程通信机制 (`core/process_communication.py`)
- **ProcessCommunicationManager**: 进程间通信管理
- **ProcessMessage**: 消息结构定义
- 支持命令发送、状态监控、配置更新

#### 4. 通道处理进程 (`core/channel_process_worker.py`)
- **ChannelProcessWorker**: 通道处理进程主类
- 集成数据处理、存储、网络功能
- 支持进程生命周期管理

#### 5. UI集成接口 (`core/ui_integration.py`)
- **MultiProcessDataSystem**: 多进程系统主控制器
- **UIDataReader**: UI数据读取器
- **MultiProcessSystemAdapter**: 系统适配器

#### 6. 错误处理机制 (`core/error_handling.py`)
- **SystemErrorHandler**: 系统错误处理器
- **DataValidator**: 数据校验器
- **SharedMemoryMonitor**: 共享内存监控器

## 使用方法

### 1. 基本使用示例

```python
from core import MultiProcessSystemAdapter

# 创建系统适配器
adapter = MultiProcessSystemAdapter()

# 系统配置
config = {
    'channel_count': 2,
    'buffer_size_kb': 100,
    'data_type': 'int16',
    'sample_rate': 10000
}

# 初始化系统
if adapter.initialize(config):
    # 启动系统
    if adapter.start():
        print("系统启动成功")
        
        # 切换通道
        adapter.switch_channel(1)
        
        # 获取数据
        data, header = adapter.get_current_data(1024)
        
        # 停止系统
        adapter.stop()
    
    # 清理资源
    adapter.cleanup()
```

### 2. 集成到现有UI

```python
from core.ui_integration import MultiProcessDataSystem

class ExistingMainWindow:
    def __init__(self):
        # 创建多进程系统
        self.data_system = MultiProcessDataSystem()
        
        # 连接信号
        self.data_system.channel_data_updated.connect(self.on_data_updated)
        self.data_system.system_error_occurred.connect(self.on_error_occurred)
        
    def start_acquisition(self):
        config = {...}  # 系统配置
        
        if self.data_system.initialize_system(config):
            self.data_system.start_system()
    
    def on_data_updated(self, channel_id, data, header_info):
        # 处理数据更新
        self.update_chart(data)
    
    def on_error_occurred(self, error_message):
        # 处理错误
        self.show_error_message(error_message)
```

### 3. 运行测试程序

```bash
# 运行测试和演示程序
python test_multiprocess_system.py
```

## 共享内存结构

### 内存布局
```
Channel_${N}_Data 共享内存块:
├── 数据头信息 (DataHeader, 32字节)
├── 状态标志位 (StatusFlags, 32字节)
├── 环形缓冲区 (可配置大小，默认100KB)
└── 校验和区域 (4字节)
```

### 数据头信息
- **timestamp**: 时间戳 (double, 8字节)
- **sample_rate**: 采样率 (uint32, 4字节)
- **channel_id**: 通道ID (uint32, 4字节)
- **data_length**: 数据长度 (uint32, 4字节)
- **checksum**: 校验和 (uint32, 4字节)

### 状态标志位
- **channel_status**: 通道状态 (uint32, 4字节)
- **error_code**: 错误代码 (uint32, 4字节)
- **data_count**: 数据计数 (uint64, 8字节)
- **last_update**: 最后更新时间 (double, 8字节)

## 进程间通信

### 命令类型
- **START**: 启动通道
- **STOP**: 停止通道
- **PAUSE**: 暂停通道
- **RESUME**: 恢复通道
- **UPDATE_CONFIG**: 更新配置
- **GET_STATUS**: 获取状态

### 消息格式
```python
ProcessMessage = {
    'command': ProcessCommand,
    'channel_id': int,
    'timestamp': float,
    'data': dict,
    'response_required': bool
}
```

## 错误处理

### 错误级别
- **INFO**: 信息
- **WARNING**: 警告
- **ERROR**: 错误
- **CRITICAL**: 严重错误
- **FATAL**: 致命错误

### 错误类别
- **SYSTEM**: 系统级错误
- **MEMORY**: 内存相关错误
- **PROCESS**: 进程相关错误
- **DATA**: 数据相关错误
- **COMMUNICATION**: 通信相关错误
- **HARDWARE**: 硬件相关错误

### 自动恢复机制
系统提供自动错误恢复功能：
- 内存访问错误自动重试
- 数据超时自动重启采集
- 进程崩溃自动重启

## 性能特性

### 优势
1. **进程隔离**: 通道间相互独立，单通道故障不影响其他通道
2. **并行处理**: 多进程并行处理，充分利用多核CPU
3. **内存效率**: 共享内存避免数据拷贝，提高效率
4. **实时性**: 环形缓冲区设计，支持实时数据流
5. **可扩展性**: 支持动态增加通道数量

### 性能指标
- **数据吞吐量**: 单通道支持100KB/s数据流
- **延迟**: 数据处理延迟 < 10ms
- **内存占用**: 每通道约100KB共享内存
- **CPU占用**: 多进程分布式处理，降低单核负载

## 配置参数

### 系统配置
```python
system_config = {
    'channel_count': 2,           # 通道数量
    'buffer_size_kb': 100,        # 缓冲区大小(KB)
    'data_type': 'int16',         # 数据类型
    'sample_rate': 10000,         # 采样率
}
```

### 通道配置
```python
channel_config = {
    'enable_data_processing': True,    # 启用数据处理
    'enable_storage': True,            # 启用存储
    'enable_network': True,            # 启用网络
    'data_processing': {
        'enable_filtering': True,      # 启用滤波
        'enable_calibration': True,    # 启用校准
        'enable_phase_extraction': True # 启用相位提取
    },
    'storage': {
        'enable_file_storage': True,   # 启用文件存储
        'storage_path': '/tmp/data',   # 存储路径
        'file_format': 'binary'        # 文件格式
    },
    'network': {
        'enable_tcp_server': True,     # 启用TCP服务器
        'tcp_port': 8001,              # TCP端口
        'enable_udp_broadcast': False  # 启用UDP广播
    }
}
```

## 注意事项

### 1. 系统要求
- Python 3.8+
- PySide6
- 支持QSharedMemory的操作系统

### 2. 内存管理
- 确保系统有足够的共享内存空间
- 及时清理不使用的共享内存块
- 监控内存使用情况

### 3. 进程管理
- 正确处理进程启动和停止
- 监控进程状态，及时处理异常
- 确保进程间通信的可靠性

### 4. 数据同步
- 使用QSharedMemory的lock/unlock机制
- 避免读写冲突
- 确保数据完整性

## 故障排除

### 常见问题

1. **共享内存创建失败**
   - 检查系统共享内存限制
   - 确保内存块名称唯一
   - 检查权限设置

2. **进程启动失败**
   - 检查Python路径和模块导入
   - 确认进程参数正确
   - 查看进程错误日志

3. **数据读取异常**
   - 检查共享内存状态
   - 验证数据格式
   - 确认同步机制

4. **性能问题**
   - 调整缓冲区大小
   - 优化数据处理算法
   - 监控系统资源使用

### 调试方法

1. **启用详细日志**
```python
import logging
logging.basicConfig(level=logging.DEBUG)
```

2. **使用测试程序**
```bash
python test_multiprocess_system.py
```

3. **监控系统资源**
```bash
# 查看共享内存
ipcs -m

# 监控进程
ps aux | grep python

# 监控内存使用
top -p <pid>
```

## 扩展开发

### 添加新的数据处理功能
1. 在`ChannelProcessWorker`中添加处理线程
2. 实现数据处理算法
3. 更新配置参数
4. 测试功能

### 支持新的数据格式
1. 在`shared_memory_structure.py`中定义新格式
2. 更新`DataValidator`校验规则
3. 修改数据读写接口
4. 更新文档

### 集成新的通信协议
1. 在`process_communication.py`中添加协议支持
2. 实现协议编解码
3. 更新消息路由
4. 测试通信功能

## 版本历史

- **v1.0.0**: 初始版本，实现基本多进程架构
- 支持双通道数据采集
- 实现共享内存管理
- 提供UI集成接口
- 包含错误处理机制