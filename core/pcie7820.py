#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CFFI绑定模块，用于访问PCIe7820硬件API
"""

import os
from ctypes import *
from typing import Any, Tuple

import numpy as np

from utils.annotation import singleton
from utils.app import get_absolute_path, get_platform, get_production_path
from utils.logger import get_logger

logger = get_logger(__name__)


@singleton
class PCIE7820:
    @staticmethod
    def load_library() -> Tuple[Any, bool, str]:
        system = get_platform()
        lib_dir = get_absolute_path("libs")

        production_path = get_production_path("libs")
        if production_path:
            lib_dir = production_path

        if system.startswith("win"):
            lib_name = "pcie7820_api.dll"
            lib_path = os.path.join(lib_dir, "win", lib_name)
        elif system.startswith("linux"):
            lib_name = "pcie7820_api.so"
            lib_path = os.path.join(lib_dir, "linux", lib_name)
        else:
            logger.warning(f"不支持的操作系统: {system}")
            return None, False, system

        try:
            lib = cdll.LoadLibrary(lib_path)
            logger.info(f"成功加载PCIe7820库: {lib_path}")
            return lib, True, system
        except OSError as e:
            raise OSError(f"加载PCIe7820库失败: {e}")

    def __init__(self) -> None:
        self.samples = 2048
        self.is_open: bool = False
        self.system_supported: bool = False
        self.system_type: str = ""
        self.lib, self.system_supported, self.system_type = self.load_library()

    def open(self) -> bool:
        """打开PCIe7820设备"""
        if not self.system_supported:
            logger.error(f"不支持的操作系统: {self.system_type}，无法打开设备")
            return False

        if self.lib.pcie7820_open() == 0:
            self.is_open = True
            return True
        else:
            logger.error("打开PCIe7820设备失败")
            return False

    def close(self) -> bool:
        """关闭PCIe7820设备"""
        if not self.system_supported:
            logger.warning(f"不支持的操作系统: {self.system_type}，无设备可关闭")
            return False

        if self.is_open:
            return self.lib.pcie7820_close() == 0
        else:
            logger.warning("设备未打开")
            return False

    def initialize(
        self, scan_rate: int, samples: int, pulse_width: int, upload_data_rate: int
    ) -> bool:
        self.samples = samples

        r1 = self.lib.pcie7820_set_trig_dir(c_uint(1))
        r2 = self.lib.pcie7820_set_scan_rate(c_double(scan_rate))
        r3 = self.lib.pcie7820_set_pusle_width(c_uint(pulse_width))
        r4 = self.lib.pcie7820_set_upload_data_param(
            c_uint(4), c_uint(3), c_uint(upload_data_rate)
        )
        r5 = self.lib.pcie7820_set_points_num_per_scan(c_uint(samples))
        r6 = self.lib.pcie7820_set_center_freq(c_uint(200000000))

        if r1 == 0 and r2 == 0 and r3 == 0 and r4 == 0 and r5 == 0 and r6 == 0:
            return True
        else:
            logger.error("初始化设备参数失败")
            return False

    def start(self) -> bool:
        if self.is_open:
            return self.lib.pcie7820_start() == 0
        else:
            logger.warning("设备未打开")
            return False

    def stop(self) -> bool:
        if self.is_open:
            return self.lib.pcie7820_stop() == 0
        else:
            logger.warning("设备未打开")
            return False

    def query_point_num_per_ch_in_buf(self) -> int:
        """查询缓冲区中每个通道的点数"""
        size = c_uint(0)
        self.lib.pcie7820_point_num_per_ch_in_buf_query(byref(size))
        return size.value

    def read_data(self, points: int) -> Tuple[np.ndarray, int]:
        """读取指定点数的数据"""
        size = c_uint(0)
        buf = (c_int16 * points * 4)()
        self.lib.pcie7820_read_data(c_uint(points), buf, byref(size))
        try:
            return (
                np.frombuffer(buf, dtype=np.int16).reshape(
                    (self.samples * 4, -1), order="F"
                ),
                size.value,
            )
        except Exception as e:
            logger.error(f"读取数据失败: {e}")
            return None, 0
