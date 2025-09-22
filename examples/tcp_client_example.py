#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
TCP客户端示例：连接到DAS TCP服务器，接收数据并写入文件
与core/worker/network_worker.py中的TCP服务器配合使用
"""

import argparse
import glob
import os
import shutil
import socket
import struct
import sys
import time
from datetime import datetime


def create_parser():
    """创建命令行参数解析器"""
    parser = argparse.ArgumentParser(description="DAS TCP 客户端示例")
    parser.add_argument(
        "--host", default="127.0.0.1", help="服务器地址，默认为127.0.0.1"
    )
    parser.add_argument("--port", type=int, default=8000, help="服务器端口，默认为8000")
    parser.add_argument(
        "--output-dir", default="./data", help="数据保存目录，默认为'./data'"
    )
    parser.add_argument(
        "--reconnect", action="store_true", help="断开连接后是否自动重连"
    )
    parser.add_argument(
        "--reconnect-delay", type=int, default=5, help="重连延迟(秒)，默认为5秒"
    )
    parser.add_argument("--verbose", action="store_true", help="显示详细日志")
    return parser


def ensure_directory(directory):
    """确保目录存在，如果不存在则创建"""
    if not os.path.exists(directory):
        os.makedirs(directory, exist_ok=True)
        print(f"创建目录: {directory}")


def connect_to_server(host, port):
    """连接到服务器

    Args:
        host: 服务器地址
        port: 服务器端口

    Returns:
        socket: 连接的套接字或None（如果连接失败）
    """
    try:
        # 创建套接字
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(10)  # 设置连接超时
        print(f"正在连接到服务器 {host}:{port}...")
        sock.connect((host, port))
        print(f"已连接到服务器 {host}:{port}")
        # 连接成功后设置更长的超时时间
        sock.settimeout(60)
        return sock
    except socket.error as e:
        print(f"连接服务器失败: {e}")
        return None


def receive_data(sock):
    """从套接字接收固定长度的数据

    Args:
        sock: 连接的套接字
        length: 要接收的数据长度

    Returns:
        bytes: 接收到的数据或None（如果接收失败）
    """
    try:
        # 首先接收4字节的包长度
        length_data = sock.recv(4)
        if not length_data or len(length_data) != 4:
            print("接收数据包长度失败")
            return None

        # 解析包长度
        packet_length = struct.unpack("<I", length_data)[0]
        print(f"接收到数据包长度: {packet_length} 字节")

        # 接收实际数据
        received_data = bytearray()
        remaining = packet_length

        while remaining > 0:
            chunk = sock.recv(min(4096, remaining))
            if not chunk:
                print("连接断开")
                return None

            received_data.extend(chunk)
            remaining -= len(chunk)

            if remaining > 0:
                print(
                    f"已接收 {len(received_data)}/{packet_length} 字节，剩余 {remaining} 字节"
                )

        print(f"成功接收 {len(received_data)} 字节数据")
        return received_data

    except socket.timeout:
        print("接收数据超时")
        return None
    except socket.error as e:
        print(f"接收数据时发生错误: {e}")
        return None


def parse_header(data):
    """解析数据包头部

    Args:
        data: 收到的完整数据包

    Returns:
        dict: 包含头部信息的字典
    """
    if len(data) < 56:  # 头部大小为14个4字节浮点数
        print("数据包太小，无法解析头部")
        return None

    header = {}
    # 解析14个4字节的浮点数
    values = struct.unpack("<14f", data[:56])

    header["year"] = int(values[0])
    header["month"] = int(values[1])
    header["day"] = int(values[2])
    header["hour"] = int(values[3])
    header["minute"] = int(values[4])
    header["second"] = int(values[5])
    header["work_mode"] = "弱光栅" if int(values[6]) == 1 else "强光栅"
    header["rows"] = int(values[7])
    header["cols"] = int(values[8])
    header["scan_rate"] = values[9]
    header["pulse_width"] = values[10]
    header["fbg_length"] = values[11]
    header["group_count"] = values[12]
    header["reserved"] = values[13]

    return header


def ensure_free_space(directory, min_free_gb=100):
    """确保磁盘有足够的可用空间，如果空间不足则删除最早的文件

    Args:
        directory: 要检查的目录
        min_free_gb: 最小可用空间(GB)
    """
    try:
        # 获取磁盘使用情况
        disk_total, disk_used, disk_free = shutil.disk_usage(directory)
        disk_free_gb = disk_free / (1024 * 1024 * 1024)

        print(f"磁盘可用空间: {disk_free_gb:.2f} GB")

        # 如果可用空间足够，直接返回
        if disk_free_gb >= min_free_gb:
            return

        print(
            f"磁盘可用空间({disk_free_gb:.2f}GB)小于预留空间({min_free_gb}GB)，开始清理最早的文件"
        )

        # 查找所有数据文件
        all_files = []
        for root, dirs, files in os.walk(directory):
            for file in files:
                if file.endswith(".bin"):
                    file_path = os.path.join(root, file)
                    all_files.append((file_path, os.path.getmtime(file_path)))

        if not all_files:
            print("目录中没有可删除的数据文件")
            return

        # 按修改时间排序
        all_files.sort(key=lambda x: x[1])

        # 删除最早的文件
        oldest_file = all_files[0][0]
        try:
            os.remove(oldest_file)
            print(f"已删除最早的文件: {oldest_file}")
        except Exception as e:
            print(f"删除文件失败: {e}")

    except Exception as e:
        print(f"检查目录空间时发生错误: {e}")


def save_data_to_file(data, header, output_dir):
    """将数据保存到文件，按年月日分目录存储

    Args:
        data: 要保存的数据
        header: 数据头部信息
        output_dir: 输出目录

    Returns:
        str: 保存的文件路径
    """
    # 确保目录存在
    ensure_directory(output_dir)

    # 获取时间信息
    year = header["year"]
    month = header["month"]
    day = header["day"]
    hour = header["hour"]
    minute = header["minute"]
    second = header["second"]

    # 创建基于年月日的子目录
    date_dir = f"{year:04d}{month:02d}{day:02d}"
    save_dir = os.path.join(output_dir, date_dir)
    ensure_directory(save_dir)

    # 检查磁盘空间
    ensure_free_space(output_dir, min_free_gb=100)

    # 创建文件名
    filename = f"phase_data_{year:04d}-{month:02d}-{day:02d}_{hour:02d}-{minute:02d}-{second:02d}.bin"
    filepath = os.path.join(save_dir, filename)

    # 写入文件
    with open(filepath, "wb") as f:
        f.write(data)

    print(f"数据已保存到文件: {filepath}")
    return filepath


def print_data_info(header):
    """打印数据信息

    Args:
        header: 数据头部信息
    """
    print("\n=== 数据信息 ===")
    print(
        f"时间戳: {header['year']:04d}-{header['month']:02d}-{header['day']:02d} {header['hour']:02d}:{header['minute']:02d}:{header['second']:02d}"
    )
    print(f"工作模式: {header['work_mode']}")
    print(f"数据维度: {header['rows']} 行 × {header['cols']} 列")
    print(f"扫描频率: {header['scan_rate']} Hz")
    print(f"脉冲宽度: {header['pulse_width']}")
    print(f"光栅长度: {header['fbg_length']}")
    print(f"组数: {header['group_count']}")
    print("===============\n")


def main():
    """主函数"""
    # 解析命令行参数
    parser = create_parser()
    args = parser.parse_args()

    # 确保输出目录存在
    ensure_directory(args.output_dir)

    # 主循环
    while True:
        # 连接服务器
        sock = connect_to_server(args.host, args.port)
        if not sock:
            if not args.reconnect:
                print("无法连接到服务器，退出程序")
                sys.exit(1)
            else:
                print(f"将在 {args.reconnect_delay} 秒后尝试重新连接...")
                time.sleep(args.reconnect_delay)
                continue

        try:
            # 接收数据循环
            while True:
                # 接收数据
                data = receive_data(sock)
                if not data:
                    break

                # 解析头部
                header = parse_header(data)
                if not header:
                    print("解析数据头部失败")
                    break

                if args.verbose:
                    print_data_info(header)

                # 保存数据到文件
                save_data_to_file(data, header, args.output_dir)

        except KeyboardInterrupt:
            print("\n接收到中断信号，退出程序")
            break

        finally:
            # 关闭套接字
            if sock:
                sock.close()
                print("已断开与服务器的连接")

        # 如果不需要重连，退出循环
        if not args.reconnect:
            break

        print(f"将在 {args.reconnect_delay} 秒后尝试重新连接...")
        time.sleep(args.reconnect_delay)

    print("程序结束")


if __name__ == "__main__":
    main()
