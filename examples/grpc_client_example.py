#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
gRPC客户端示例

此示例演示如何创建gRPC客户端连接到DAS服务器并实时接收数据
"""

import argparse
import sys
import time
from pathlib import Path

import grpc
import numpy as np

# 添加项目根目录到Python路径
project_root = Path(__file__).parent.parent.absolute()
sys.path.append(str(project_root))

# 导入生成的protobuf模块
try:
    from protos import das_pb2, das_pb2_grpc
except ImportError:
    print("错误: 未找到生成的protobuf模块。请先运行: python scripts/generate_grpc.py")
    sys.exit(1)


def decode_phase_data(phase_data_bytes, rows, cols):
    """解码相位数据

    Args:
        phase_data_bytes: 二进制相位数据
        rows: 行数
        cols: 列数

    Returns:
        numpy.ndarray: 解码后的相位数据矩阵
    """
    try:
        # 将二进制数据转换为float32数组
        flat_data = np.frombuffer(phase_data_bytes, dtype=np.float32)

        # 重塑为矩阵
        if len(flat_data) == rows * cols:
            matrix_data = flat_data.reshape(rows, cols)
            return matrix_data
        else:
            print(
                f"警告: 数据大小不匹配 (期望 {rows}x{cols}={rows*cols}, 实际 {len(flat_data)})"
            )
            return None
    except Exception as e:
        print(f"解码数据错误: {e}")
        return None


def process_data_request(response, frame_count, save_data=False, output_dir=None):
    """处理DataRequest数据响应

    Args:
        response: DataRequest响应对象
        frame_count: 帧计数
        save_data: 是否保存数据
        output_dir: 保存目录
    """
    try:
        # 获取header信息
        header = response.header
        timestamp = f"{header.year}/{header.month}/{header.day} {header.hour}:{header.minute}:{header.second}"

        print(f"\n接收到第 {frame_count} 帧数据:")
        print(f"时间戳: {timestamp}")
        print(f"工作模式: {'弱光栅' if header.work_mode == 1 else '强光栅'}")
        print(f"数据维度: {header.rows}x{header.cols}")
        print(f"扫描速率: {header.scan_rate}Hz, 脉冲宽度: {header.pulse_width}ns")

        # 解码相位数据
        phase_data_bytes = response.phase_data
        if phase_data_bytes:
            print(f"相位数据大小: {len(phase_data_bytes)} 字节")
            data = decode_phase_data(phase_data_bytes, header.rows, header.cols)
            if data is not None:
                print(f"相位数据形状: {data.shape}, 数据类型: {data.dtype}")
                print(
                    f"数据范围: [{data.min():.4f}, {data.max():.4f}], 均值: {data.mean():.4f}"
                )
        else:
            print("未接收到相位数据")
            data = None

        # 处理峰值结果
        peak_result = response.peak_result
        if peak_result:
            peak_count = len(peak_result.peak_indices)
            print(f"检测到 {peak_count} 个峰值")
            print(f"局部评估值: {peak_result.local_evaluate:.4f}")
            print(
                f"切割索引: {peak_result.cut_index_for} -> {peak_result.cut_index_be}"
            )

        # 保存数据
        if save_data and data is not None and output_dir:
            output_path = Path(output_dir)
            timestamp_str = time.strftime("%Y%m%d_%H%M%S")
            filename = f"das_data_{timestamp_str}_{frame_count}.npy"
            filepath = output_path / filename
            np.save(filepath, data)
            print(f"数据已保存到: {filepath}")

        print("-" * 50)

    except Exception as e:
        print(f"处理DataRequest数据时发生错误: {e}")


def get_single_data(host, port, debug=False):
    """获取单帧数据示例

    连接到gRPC服务器，获取单帧数据并反序列化DataRequest对象

    Args:
        host: 服务器主机地址
        port: 服务器端口
        debug: 是否开启调试模式
    """
    print(f"连接到服务器 {host}:{port} 获取单帧数据")

    try:
        # 创建gRPC通道并设置更大的消息大小限制(200MB)
        channel_options = [
            ("grpc.max_receive_message_length", 200 * 1024 * 1024),
            ("grpc.max_send_message_length", 200 * 1024 * 1024),
        ]

        with grpc.insecure_channel(
            f"{host}:{port}", options=channel_options
        ) as channel:
            # 创建stub
            stub = das_pb2_grpc.DasDataServiceStub(channel)

            print(f"已连接到服务器 {host}:{port}，正在请求数据...")

            # 发送请求
            empty_request = das_pb2.EmptyRequest()
            response = stub.GetData(empty_request)

            # 处理响应
            if debug:
                print(f"收到响应类型: {type(response)}")

            process_data_request(response, 1)

    except grpc.RpcError as e:
        print(f"RPC错误: 代码={e.code()}, 详情={e.details()}")
    except Exception as e:
        print(f"发生错误: {e}")


def realtime_data_stream(
    host, port, save_data=False, output_dir="./output", debug=False
):
    """实时接收数据流示例

    连接到gRPC服务器，实时接收数据并反序列化DataRequest对象

    Args:
        host: 服务器主机地址
        port: 服务器端口
        save_data: 是否保存接收到的数据
        output_dir: 数据保存目录
        debug: 是否开启调试模式
    """
    print(f"连接到服务器 {host}:{port} 实时接收数据")

    # 如果需要保存数据，创建输出目录
    if save_data:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        print(f"数据将保存到: {output_path}")

    try:
        # 创建gRPC通道并设置更大的消息大小限制(200MB)
        channel_options = [
            ("grpc.max_receive_message_length", 200 * 1024 * 1024),
            ("grpc.max_send_message_length", 200 * 1024 * 1024),
            ("grpc.enable_retries", 1),
            ("grpc.keepalive_time_ms", 30000),  # 30秒发送一次keepalive ping
        ]

        print(f"创建gRPC通道，连接到 {host}:{port}...")

        with grpc.insecure_channel(
            f"{host}:{port}", options=channel_options
        ) as channel:
            # 创建stub
            stub = das_pb2_grpc.DasDataServiceStub(channel)

            print(f"已连接到服务器 {host}:{port}，等待数据...")

            # 获取数据流
            frame_count = 0
            print("开始接收数据流，按Ctrl+C停止...")

            try:
                # 发送空请求开始流式传输
                empty_request = das_pb2.EmptyRequest()
                responses = stub.StreamData(empty_request)

                # 处理接收到的数据
                for response in responses:
                    if debug:
                        print(f"收到响应类型: {type(response)}")

                    frame_count += 1
                    process_data_request(
                        response,
                        frame_count,
                        save_data,
                        output_dir if save_data else None,
                    )

            except grpc.RpcError as e:
                error_code = e.code()
                error_details = e.details()
                print(f"RPC错误: 代码={error_code}, 详情={error_details}")

                if "Exception deserializing response" in error_details:
                    print("\n可能的原因:")
                    print("1. 服务器返回的数据类型与客户端期望的不一致")
                    print("2. 数据太大，超出了gRPC消息大小限制")
                    print("3. protobuf版本不匹配或.proto文件定义不一致")
                    print("\n建议:")
                    print("- 检查服务器代码中StreamData方法的返回类型")
                    print("- 确保服务器和客户端使用相同版本的.proto文件")
                    print("- 尝试检查服务器日志查看更多信息")

            except Exception as e:
                print(f"处理响应时发生错误: {e}")

    except KeyboardInterrupt:
        print("\n数据接收已停止")
    except Exception as e:
        print(f"发生错误: {e}")


def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="DAS gRPC客户端示例")
    parser.add_argument("--host", default="localhost", help="服务器主机地址")
    parser.add_argument("--port", type=int, default=50051, help="服务器端口")
    parser.add_argument("--save", action="store_true", help="是否保存接收到的数据")
    parser.add_argument("--output", default="./output", help="数据保存目录")
    parser.add_argument("--debug", action="store_true", help="启用调试模式")
    parser.add_argument(
        "--single", action="store_true", help="获取单帧数据而不是数据流"
    )

    args = parser.parse_args()

    # 运行示例
    if args.single:
        get_single_data(args.host, args.port, args.debug)
    else:
        realtime_data_stream(args.host, args.port, args.save, args.output, args.debug)


if __name__ == "__main__":
    main()
