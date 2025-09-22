#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import shutil
import time
from typing import Optional

import numpy as np
from PySide6.QtCore import QThread, Signal

from core.config_manager import CollectConfig, StoreConfig
from core.worker.data_buffer import DasDataBuffer
from utils.data import PeaksResult
from utils.logger import get_logger

# 获取日志记录器
logger = get_logger(__name__)


class StorageWorker(QThread):
    """数据存储线程，负责将数据保存到文件"""

    # 定义信号
    save_started = Signal()  # 保存开始信号
    save_completed = Signal(str)  # 保存完成信号，参数为文件路径
    save_error = Signal(str)  # 保存错误信号
    buffer_status = Signal(int)  # 缓冲区状态信号

    def __init__(self, channel: int = 1):
        """初始化存储线程

        参数:
            channel: 通道号，1或2
        """
        super().__init__()

        # 通道号
        self.channel = channel

        # 线程状态
        self._running = False

        # 数据缓冲
        self.data_buffer = DasDataBuffer()

        # 配置
        self.collect_config: Optional[CollectConfig] = None
        self.store_config: Optional[StoreConfig] = None

    def set_config(
        self, collect_config: CollectConfig = None, store_config: StoreConfig = None
    ):
        """设置配置

        参数:
            collect_config: 采集配置
            store_config: 存储配置
        """
        if collect_config is not None:
            self.collect_config = collect_config
        if store_config is not None:
            self.store_config = store_config

        # 更新数据缓冲区配置
        self.data_buffer.set_config(collect_config, store_config)

    def set_data(self, data: np.ndarray, peaks_result: PeaksResult):
        """设置要保存的数据

        参数:
            data: 要保存的数据数组（二维数组，形状为(采样点数,数据帧数)）
            peaks_result: 峰值结果
        """
        logger.debug(
            f"设置要保存的数据: {data.shape}, {len(peaks_result.peak_indices)} 个峰值点"
        )

        try:
            # 添加数据到缓冲区
            self.data_buffer.add_data(data, peaks_result)
        except Exception as e:
            logger.error(f"添加数据到缓冲区失败: {e}")
            self.save_error.emit(f"添加数据到缓冲区失败: {e}")

    def stop(self):
        """停止工作线程"""
        self._running = False
        logger.debug(f"请求停止通道{self.channel}数据保存线程")

    def _save_data_to_file(self):
        """保存数据到文件"""
        # 检查配置是否已设置
        if self.store_config is None or self.collect_config is None:
            logger.warning("无法保存数据，配置未设置")
            return

        # 确保有足够的磁盘空间
        self._ensure_free_dir()

        # 获取保存配置
        save_dir = self.store_config.save_directory

        # 确保保存目录存在
        if not os.path.exists(save_dir):
            try:
                os.makedirs(save_dir, exist_ok=True)
            except Exception as e:
                logger.error(f"创建保存目录失败: {e}")
                self.save_error.emit(f"创建保存目录失败: {e}")
                return

        # 创建新文件名
        now = time.localtime()
        year, month, day = now.tm_year, now.tm_mon, now.tm_mday
        hour, minute, second = now.tm_hour, now.tm_min, now.tm_sec

        file_name = f"ch{self.channel}#{year:04d}-{month:02d}-{day:02d}-{hour:02d}-{minute:02d}-{second:02d}.bin"
        file_path = os.path.join(save_dir, file_name)

        try:
            # 发送保存开始信号
            self.save_started.emit()

            # 创建二进制数据包
            data_packet = self.data_buffer.create_binary_packet()
            if not data_packet:
                logger.warning("创建数据包失败，无法保存")
                return

            # 写入文件
            with open(file_path, "wb") as f:
                f.write(data_packet)

            logger.info(f"保存数据到: {file_path}")
            # 发送保存完成信号
            self.save_completed.emit(file_path)

            # 重置缓冲区
            self.data_buffer.reset()
        except Exception as e:
            logger.error(f"保存数据到文件失败: {e}")
            self.save_error.emit(f"保存数据到文件失败: {e}")

    def _ensure_free_dir(self):
        """确保保存目录有足够的空间"""
        if self.store_config is None:
            logger.warning("无法检查保存目录空间，配置未设置")
            return

        save_dir = self.store_config.save_directory
        free_size = self.store_config.dir_reserve_free_size

        try:
            # 获取目录总大小（GB）
            total_size = 0
            for dirpath, dirnames, filenames in os.walk(save_dir):
                for f in filenames:
                    fp = os.path.join(dirpath, f)
                    total_size += os.path.getsize(fp)
            total_size_gb = total_size / (1024 * 1024 * 1024)

            # 获取磁盘总空间和可用空间（GB）
            disk_total, disk_used, disk_free = shutil.disk_usage(save_dir)
            disk_free_gb = disk_free / (1024 * 1024 * 1024)

            # 如果可用空间小于预留空间，删除最早的文件
            if disk_free_gb < free_size:
                logger.warning(
                    f"磁盘可用空间({disk_free_gb:.2f}GB)小于预留空间({free_size}GB)，开始清理最早的文件"
                )

                # 获取所有文件及其修改时间
                files = []
                for f in os.listdir(save_dir):
                    if f.endswith(".bin"):  # 只处理数据文件
                        file_path = os.path.join(save_dir, f)
                        files.append((file_path, os.path.getmtime(file_path)))

                if files:
                    # 按修改时间排序
                    files.sort(key=lambda x: x[1])
                    # 删除最早的文件
                    oldest_file = files[0][0]
                    try:
                        os.remove(oldest_file)
                        logger.info(
                            f"已删除最早的文件: {os.path.basename(oldest_file)}"
                        )
                    except Exception as e:
                        logger.error(f"删除文件失败: {e}")
                else:
                    logger.warning("目录中没有可删除的数据文件")
        except Exception as e:
            logger.error(f"检查目录空间时发生错误: {e}")

    def run(self):
        """线程运行函数"""
        logger.info(f"通道{self.channel}数据保存线程启动")

        self._running = True

        try:
            # 主循环
            while self._running:
                if self.data_buffer.should_process():
                    # 处理并保存数据
                    self._save_data_to_file()
                else:
                    # 如果没有数据，短暂休眠
                    time.sleep(0.01)
        except Exception as e:
            logger.error(f"数据保存线程异常: {e}")
            self.save_error.emit(f"数据保存线程异常: {e}")
        finally:
            # 处理剩余的缓冲区数据
            try:
                if self.data_buffer.should_process():
                    self._save_data_to_file()
                self.data_buffer.reset()
            except Exception as e:
                logger.error(f"保存剩余数据时发生错误: {e}")
                self.save_error.emit(f"保存剩余数据时发生错误: {e}")

            logger.info(f"通道{self.channel}数据保存线程停止")
