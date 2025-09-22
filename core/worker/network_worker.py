#!/usr/bin/env python
# -*- coding: utf-8 -*-

import socket
import struct
import threading
import time
from typing import Dict, Optional

import numpy as np
from PySide6.QtCore import QThread, Signal

from core.config_manager import CollectConfig, NetworkConfig, StoreConfig
from core.worker.data_buffer import DasDataBuffer
from utils.data import PeaksResult
from utils.logger import get_logger

# 获取日志记录器
logger = get_logger(__name__)


class NetworkWorker(QThread):
    """网络数据传输线程，作为TCP服务器接收客户端连接，在达到阈值时发送数据"""

    # 定义信号
    send_started = Signal()  # 数据发送开始信号
    send_completed = Signal(str)  # 数据发送完成信号，参数为目标信息
    send_error = Signal(str)  # 发送错误信号
    buffer_status = Signal(int)  # 缓冲区状态信号
    client_connected = Signal(str)  # 客户端连接信号
    client_disconnected = Signal(str)  # 客户端断开连接信号
    server_started = Signal(str, int)  # 服务器启动信号 (host, port)
    server_error = Signal(str)  # 服务器错误信号

    def __init__(self, channel: int = 1):
        """初始化网络传输线程
        
        参数:
            channel: 通道号，1或2
        """
        super().__init__()

        # 通道号
        self.channel = channel

        # 线程状态
        self._running = False
        self._tcp_server_running = False

        # 数据缓冲
        self.data_buffer = DasDataBuffer()

        # 配置
        self.collect_config: Optional[CollectConfig] = None
        self.network_config: Optional[NetworkConfig] = None
        self.store_config: Optional[StoreConfig] = None

        # TCP服务器
        self.server_socket = None
        self.client_sockets: Dict[str, socket.socket] = {}  # 客户端连接字典
        self.accept_thread = None  # 接受连接的线程

    def set_config(
        self,
        collect_config: CollectConfig = None,
        network_config: NetworkConfig = None,
        store_config: StoreConfig = None,
    ):
        """设置配置

        参数:
            collect_config: 采集配置
            network_config: 网络配置
            store_config: 存储配置
        """
        if collect_config is not None:
            self.collect_config = collect_config
        if network_config is not None:
            self.network_config = network_config

            # 如果网络配置更改，需要重启服务器
            if self._tcp_server_running:
                self._stop_tcp_server()
                if network_config.enabled:
                    self._start_tcp_server()

        if store_config is not None:
            self.store_config = store_config

        # 更新数据缓冲区配置
        self.data_buffer.set_config(collect_config, store_config)

    def set_data(self, data: np.ndarray, peaks_result: PeaksResult):
        """设置要发送的数据

        参数:
            data: 要发送的数据数组
            peaks_result: 峰值结果
        """
        logger.debug(
            f"设置要发送的数据: {data.shape}, {len(peaks_result.peak_indices)} 个峰值点"
        )

        try:
            # 添加数据到缓冲区
            self.data_buffer.add_data(data, peaks_result)
        except Exception as e:
            logger.error(f"添加数据到缓冲区失败: {e}")
            self.send_error.emit(f"添加数据到缓冲区失败: {e}")

    def stop(self):
        """停止工作线程"""
        self._running = False
        logger.debug(f"请求停止通道{self.channel}网络传输线程")

    def _start_tcp_server(self):
        """启动TCP服务器"""
        if (
            self._tcp_server_running
            or not self.network_config
            or not self.network_config.enabled
        ):
            return

        try:
            host = self.network_config.host
            # 通道2的端口为通道1端口+1
            port = self.network_config.port + (self.channel - 1)

            # 创建服务器套接字
            self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.server_socket.bind((host, port))
            self.server_socket.listen(5)  # 最多5个等待连接

            # 启动接受客户端连接的线程
            self._tcp_server_running = True
            self.accept_thread = threading.Thread(target=self._accept_clients)
            self.accept_thread.daemon = True
            self.accept_thread.start()

            logger.info(f"通道{self.channel} TCP服务器已启动，监听 {host}:{port}")
            self.server_started.emit(host, port)

        except Exception as e:
            logger.error(f"启动TCP服务器失败: {e}")
            self.server_error.emit(f"启动TCP服务器失败: {e}")
            self._tcp_server_running = False

    def _stop_tcp_server(self):
        """停止TCP服务器"""
        self._tcp_server_running = False

        # 关闭所有客户端连接
        for addr, client_socket in list(self.client_sockets.items()):
            try:
                client_socket.close()
                logger.info(f"关闭客户端连接: {addr}")
                self.client_disconnected.emit(addr)
            except Exception as e:
                logger.error(f"关闭客户端连接失败 {addr}: {e}")

        self.client_sockets.clear()

        # 关闭服务器套接字
        if self.server_socket:
            try:
                self.server_socket.close()
            except Exception as e:
                logger.error(f"关闭服务器套接字失败: {e}")

            self.server_socket = None

        logger.info(f"通道{self.channel} TCP服务器已停止")

    def _accept_clients(self):
        """接受客户端连接的线程函数"""
        logger.info(f"通道{self.channel}开始接受客户端连接")

        while self._tcp_server_running and self.server_socket:
            try:
                # 设置超时，以便可以检查线程是否应该退出
                self.server_socket.settimeout(1.0)
                try:
                    client_socket, addr = self.server_socket.accept()
                    client_addr = f"{addr[0]}:{addr[1]}"

                    # 保存客户端连接
                    self.client_sockets[client_addr] = client_socket
                    logger.info(f"客户端连接: {client_addr}")
                    self.client_connected.emit(client_addr)

                except socket.timeout:
                    continue

            except Exception as e:
                if self._tcp_server_running:
                    logger.error(f"接受客户端连接时发生错误: {e}")
                    time.sleep(1)  # 避免错误循环太快

        logger.info(f"通道{self.channel}停止接受客户端连接")

    def _send_data(self):
        """发送数据到所有连接的客户端"""
        # 检查配置是否已设置
        if self.network_config is None or self.collect_config is None:
            logger.warning("无法发送数据，配置未设置")
            return

        if not self.network_config.enabled or not self._tcp_server_running:
            logger.debug("网络传输未启用或TCP服务器未运行")
            return

        if not self.client_sockets:
            logger.debug("没有客户端连接，不发送数据")
            # 重置缓冲区以避免数据堆积
            self.data_buffer.reset()
            return

        try:
            # 发送开始信号
            self.send_started.emit()

            # 创建数据包
            data_packet = self.data_buffer.create_binary_packet()
            if not data_packet:
                logger.warning("创建数据包失败，无法发送")
                return

            # 创建包头，包含数据包长度
            packet_size = len(data_packet)
            header = struct.pack("<I", packet_size)

            # 发送给所有连接的客户端
            disconnected_clients = []

            for addr, client_socket in self.client_sockets.items():
                try:
                    # 发送长度头和数据包
                    client_socket.sendall(header)
                    client_socket.sendall(data_packet)
                    logger.debug(f"已发送 {packet_size} 字节数据到客户端: {addr}")

                except (
                    BrokenPipeError,
                    ConnectionResetError,
                    ConnectionRefusedError,
                ) as e:
                    logger.warning(f"客户端连接已断开: {addr}, 错误: {e}")
                    disconnected_clients.append(addr)

                except Exception as e:
                    logger.error(f"发送数据到客户端 {addr} 失败: {e}")
                    disconnected_clients.append(addr)

            # 处理断开的客户端
            for addr in disconnected_clients:
                try:
                    self.client_sockets[addr].close()
                except:
                    pass
                del self.client_sockets[addr]
                logger.info(f"移除断开连接的客户端: {addr}")
                self.client_disconnected.emit(addr)

            # 如果有至少一个成功发送，发送完成信号
            if len(disconnected_clients) < len(self.client_sockets) + len(
                disconnected_clients
            ):
                logger.info(f"成功发送数据到 {len(self.client_sockets)} 个客户端")
                self.send_completed.emit(f"{len(self.client_sockets)} 个客户端")

            # 重置缓冲区
            self.data_buffer.reset()

        except Exception as e:
            logger.error(f"发送数据失败: {e}")
            self.send_error.emit(f"发送数据失败: {e}")

    def run(self):
        """线程运行函数"""
        logger.info(f"通道{self.channel}网络传输线程启动")

        self._running = True

        # 如果配置允许，启动TCP服务器
        if self.network_config and self.network_config.enabled:
            self._start_tcp_server()

        try:
            # 主循环
            while self._running:
                # 如果配置更改，检查服务器状态
                if (
                    self.network_config
                    and self.network_config.enabled
                    and not self._tcp_server_running
                ):
                    self._start_tcp_server()
                elif (
                    not self.network_config or not self.network_config.enabled
                ) and self._tcp_server_running:
                    self._stop_tcp_server()

                # 检查是否应该发送数据
                if (
                    self.data_buffer.should_process()
                    and self.network_config
                    and self.network_config.enabled
                ):
                    # 处理并发送数据
                    self._send_data()
                else:
                    # 如果没有数据，短暂休眠
                    time.sleep(0.01)
        except Exception as e:
            logger.error(f"网络传输线程异常: {e}")
            self.send_error.emit(f"网络传输线程异常: {e}")
        finally:
            # 停止TCP服务器
            self._stop_tcp_server()

            # 处理剩余的缓冲区数据
            try:
                if self.data_buffer.should_process() and self.client_sockets:
                    self._send_data()
                self.data_buffer.reset()
            except Exception as e:
                logger.error(f"处理剩余数据时发生错误: {e}")
                self.send_error.emit(f"处理剩余数据时发生错误: {e}")

            logger.info(f"通道{self.channel}网络传输线程停止")
