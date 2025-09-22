#!/usr/bin/env python
# -*- coding: utf-8 -*-

import struct
import time
from typing import Optional, Tuple

import numpy as np

from core.config_manager import CollectConfig, StoreConfig
from utils.data import PeaksResult
from utils.logger import get_logger

# 获取日志记录器
logger = get_logger(__name__)


class DasDataBuffer:
    """DAS数据缓冲区类，用于管理数据积攒和打包，被NetworkWorker和StorageWorker共享使用"""

    def __init__(self):
        """初始化数据缓冲区"""
        # 数据缓冲
        self.data_buffer: Optional[np.ndarray] = None
        self.peaks_result: Optional[PeaksResult] = None

        # 阈值设置
        self._threshold = 0
        self._should_process = False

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

        # 如果两个配置都存在，更新阈值
        if self.collect_config is not None and self.store_config is not None:
            self._update_threshold()

    def _update_threshold(self):
        """更新处理阈值"""
        if self.store_config is None or self.collect_config is None:
            logger.warning("无法更新阈值，配置未设置")
            return

        # 计算阈值：保存间隔(秒) * 扫描频率(Hz)
        save_interval = self.store_config.save_interval
        scan_rate = self.collect_config.scan_rate

        self._threshold = int(save_interval * scan_rate)

        logger.info(
            f"更新数据处理阈值: {self._threshold} 行 (间隔: {save_interval}秒, 频率: {scan_rate}Hz)"
        )

    def add_data(self, data: np.ndarray, peaks_result: PeaksResult) -> bool:
        """添加数据到缓冲区，并判断是否达到处理阈值

        参数:
            data: 要添加的数据数组
            peaks_result: 峰值结果

        返回:
            bool: 是否达到处理阈值
        """
        logger.debug(
            f"添加数据到缓冲区: {data.shape}, {len(peaks_result.peak_indices)} 个峰值点"
        )

        try:
            # 检查峰值索引是否发生变化
            peak_indices_changed = False
            if self.peaks_result is not None:
                peak_indices_changed = not np.array_equal(
                    self.peaks_result.peak_indices, peaks_result.peak_indices
                )

            # 更新峰值结果
            self.peaks_result = peaks_result

            # 如果缓冲区为空或峰值索引改变，创建新缓冲区
            if self.data_buffer is None or peak_indices_changed:
                self.data_buffer = data
            else:
                # 追加数据到现有缓冲区
                self.data_buffer = np.vstack((self.data_buffer, data))

            # 检查是否达到处理阈值
            self._should_process = self.data_buffer.shape[0] >= self._threshold

            return self._should_process

        except Exception as e:
            logger.error(f"添加数据到缓冲区失败: {e}")
            return False

    def should_process(self) -> bool:
        """检查是否应该处理数据

        返回:
            bool: 是否应该处理数据
        """
        return self._should_process and self.data_buffer is not None

    def reset(self):
        """重置缓冲区"""
        self.data_buffer = None
        self._should_process = False

    def get_buffer_data(self) -> Tuple[np.ndarray, PeaksResult]:
        """获取缓冲区中的数据

        返回:
            tuple: (数据数组, 峰值结果)
        """
        return self.data_buffer, self.peaks_result

    def create_binary_packet(self) -> bytes:
        """创建二进制数据包，格式与StorageWorker保存格式一致

        返回:
            bytes: 二进制数据包
        """
        if (
            self.data_buffer is None
            or self.peaks_result is None
            or self.collect_config is None
        ):
            return None

        try:
            # 获取当前时间
            now = time.localtime()
            year, month, day = now.tm_year, now.tm_mon, now.tm_mday
            hour, minute, second = now.tm_hour, now.tm_min, now.tm_sec

            # 创建二进制数据包
            packet = bytearray()

            # 添加头部信息 (14个4字节浮点数 = 56字节)
            packet.extend(struct.pack("<f", float(year)))
            packet.extend(struct.pack("<f", float(month)))
            packet.extend(struct.pack("<f", float(day)))
            packet.extend(struct.pack("<f", float(hour)))
            packet.extend(struct.pack("<f", float(minute)))
            packet.extend(struct.pack("<f", float(second)))
            packet.extend(
                struct.pack(
                    "<f", float(1 if self.collect_config.work_mode == "弱光栅" else 2)
                )
            )
            packet.extend(struct.pack("<f", float(self.data_buffer.shape[0])))
            packet.extend(struct.pack("<f", float(self.data_buffer.shape[1])))
            packet.extend(struct.pack("<f", float(self.collect_config.scan_rate)))
            packet.extend(struct.pack("<f", float(self.collect_config.pulse_width)))
            packet.extend(struct.pack("<f", float(self.collect_config.fbg_length)))
            packet.extend(struct.pack("<f", float(self.collect_config.group_count)))
            packet.extend(
                struct.pack("<f", float(self.collect_config.upload_data_rate))
            )  # 保留字段
            packet.extend(struct.pack("<f", float(self.collect_config.phase_mode)))

            # 添加5个零值，与StorageWorker保存格式一致
            zeros = np.zeros(5)
            # 将zeros和data_buffer数据合并并转换为字节
            data_bytes = (
                np.concatenate((zeros, self.data_buffer.T.flatten()))
                .astype("<f4")
                .tobytes()
            )
            packet.extend(data_bytes)

            return bytes(packet)

        except Exception as e:
            logger.error(f"创建数据包失败: {e}")
            return None
