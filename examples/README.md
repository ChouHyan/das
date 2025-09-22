# DAS 客户端示例代码

本目录包含了DAS客户端的各种使用示例，帮助开发者快速了解和集成DAS系统。

## gRPC客户端示例

`grpc_client_example.py` 提供了如何通过gRPC协议连接DAS服务器并接收数据的示例。

### 前置条件

在运行示例前，请确保已安装所需依赖：

```bash
pip install grpcio grpcio-tools numpy
```

并且已经生成了protobuf代码：

```bash
python scripts/generate_grpc.py
```

### 使用方法

客户端示例支持多种运行模式，所有模式均作为客户端连接到DAS服务器：

1. **单次请求模式** - 连接服务器获取一次数据

```bash
python examples/grpc_client_example.py --host localhost --port 50051 --mode single
```

2. **流式接收模式** - 建立长连接，持续从服务器接收数据流

```bash
python examples/grpc_client_example.py --host localhost --port 50051 --mode stream
```

3. **持续接收模式** - 定期向服务器发送请求获取最新数据

```bash
python examples/grpc_client_example.py --host localhost --port 50051 --mode receive
```

4. **数据保存模式** - 接收数据并保存到本地文件

```bash
python examples/grpc_client_example.py --host localhost --port 50051 --mode save --output ./output_data
```

## 参数说明

- `--host`: 服务器主机地址，默认为localhost
- `--port`: 服务器端口，默认为50051
- `--mode`: 运行模式，可选值为single、stream、receive、save，默认为receive
- `--output`: 数据保存目录，仅在save模式下有效，默认为./output

## 客户端模式说明

示例客户端支持以下几种连接模式：

1. **单次请求模式 (single)**: 
   - 连接服务器并发送一次请求
   - 接收一次响应后断开连接
   - 适合测试连接是否正常

2. **流式接收模式 (stream)**:
   - 建立长连接，启动流式传输
   - 服务器端可以持续推送数据
   - 客户端定期发送心跳请求保持连接
   - 适合需要实时数据的应用

3. **持续接收模式 (receive)**:
   - 每秒向服务器发送一次请求
   - 获取最新数据
   - 通过短连接方式工作
   - 适合一般监控应用

4. **数据保存模式 (save)**:
   - 持续接收数据并保存到本地文件
   - 自动管理文件名和计数
   - 适合数据采集和离线分析

## 与服务器的集成

此客户端示例设计为与DAS系统的服务端组件配合使用。DAS系统的网络工作线程已配置为服务端模式，可以提供以下功能：

- 持续更新最新的相位数据
- 支持多客户端并发连接
- 提供单次请求和流式传输接口

您可以根据自己的需求修改客户端示例，实现特定功能。

## 示例代码说明

示例代码展示了以下几种常见的gRPC应用场景：

1. 建立连接并发送单次请求
2. 使用流式传输连续发送数据
3. 监听并接收服务器发送的数据
4. 接收、解码并保存数据

您可以基于这些示例，根据具体需求开发自己的应用程序。

## 其他说明

- 示例中的数据结构与DAS系统的实际数据结构一致
- 数据保存使用NumPy的.npy格式，可以使用numpy.load()加载

## TCP客户端示例

`tcp_client_example.py` 是一个TCP客户端示例，它连接到DAS系统中的TCP服务器（即NetworkWorker），从服务器接收数据并将其保存到本地文件。

### 使用方法

```bash
python examples/tcp_client_example.py --host 127.0.0.1 --port 8000 --output-dir ./data --reconnect --verbose
```

### 命令行参数

- `--host`: 服务器地址，默认为127.0.0.1
- `--port`: 服务器端口，默认为8000
- `--output-dir`: 数据保存目录，默认为'./data'
- `--reconnect`: 断开连接后是否自动重连
- `--reconnect-delay`: 重连延迟(秒)，默认为5秒
- `--verbose`: 显示详细日志

### 功能说明

1. 连接到TCP服务器
2. 接收服务器发送的数据（包括包长度和实际数据包）
3. 解析数据头部信息
4. 将完整数据保存为二进制文件
5. 支持自动重连功能

接收的数据格式与储存模块保存的数据格式完全一致，可以使用相同的工具进行解析和处理。

文件命名规则：`phase_data_YYYY-MM-DD_HH-MM-SS.bin`，其中时间戳来自数据包头部信息。 
