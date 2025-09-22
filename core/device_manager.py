#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PCIe7820设备管理模块
提供对PCIe7820设备的高级管理功能
"""

from enum import Enum
from typing import Any, Callable, Dict, Optional

import numpy as np
from PySide6.QtCore import (
    QMutex,
    QMutexLocker,
    QObject,
    Qt,
    QThread,
    QThreadPool,
    Signal,
)

from core.constant import batch_size
from core.pcie7820 import PCIE7820
from utils.annotation import singleton
from utils.logger import get_logger

logger = get_logger(__name__)


class CollectWorker(QThread):
    # 直接在类中定义信号
    data_ready = Signal(np.ndarray, int)  # 数据就绪信号
    error_occurred = Signal(str)  # 错误发生信号

    def __init__(self, device: PCIE7820, parent=None):
        super().__init__(parent)
        self.device = device
        self._running = False
        self.mutex = QMutex()
        self.config = None

    def set_config(self, config: Dict[str, Any]):
        with QMutexLocker(self.mutex):
            self.config = config

    def stop(self):
        with QMutexLocker(self.mutex):
            self._running = False

    def run(self):
        with QMutexLocker(self.mutex):
            self._running = True

        while self._running:
            try:
                points_in_buffer = self.device.query_point_num_per_ch_in_buf()
                if points_in_buffer is None:
                    logger.warning("查询数据点数失败")
                    continue
                # 检查缓冲区数据
                if points_in_buffer >= self.config["point_num_per_scan"] * batch_size:
                    # 如果有数据，立即读取
                    data, points_returned = self.device.read_data(points_in_buffer)

                    if data is not None and points_returned > 0:
                        logger.debug(f"成功读取 {points_returned} 个数据点")

                        # 发出数据就绪信号
                        self.data_ready.emit(data, points_returned)
                    else:
                        logger.warning("读取数据失败")
            except Exception as e:
                logger.error(f"采集过程中发生异常: {e}")
                self.error_occurred.emit(str(e))
                break

    def is_running(self):
        with QMutexLocker(self.mutex):
            return self._running


class DeviceWorkStatus(Enum):
    """设备工作状态枚举"""

    CLOSED = "已关闭"  # 已关闭
    OPENED = "已打开"  # 已打开
    ACQUIRING = "正在采集"  # 正在采集
    ERROR = "错误"  # 错误


class DeviceInitStatus(Enum):
    """设备初始化状态枚举"""

    UNINITIALIZED = "未初始化"  # 未初始化
    INITIALIZED = "已初始化"  # 已初始化


@singleton
class DeviceManager(QObject):
    """PCIe7820设备管理类，负责设备状态管理和数据采集"""

    # 定义信号
    work_status_changed = Signal(object)  # 设备工作状态变化信号
    init_status_changed = Signal(object)  # 设备初始化状态变化信号

    def __init__(self) -> None:
        """初始化PCIe7820设备管理器"""
        super().__init__()

        self.thread_pool = QThreadPool.globalInstance()

        self.device_work_status = DeviceWorkStatus.ERROR
        self.device_init_status = DeviceInitStatus.UNINITIALIZED

        self.collect_worker: Optional[CollectWorker] = None

        try:
            self.device = PCIE7820()
            if self.device.open():
                self.device_work_status = DeviceWorkStatus.OPENED
                self.work_status_changed.emit(self.device_work_status)
                logger.info("设备已打开")
            else:
                self.device_work_status = DeviceWorkStatus.ERROR
                logger.error("设备打开失败")

            # 设备配置参数默认值
            self.config: Dict[str, Any] = {
                "scan_rate": 2000,  # 扫描速率
                "point_num_per_scan": 2048,  # 每次扫描点数
                "pulse_width": 20,  # 脉冲宽度
                "upload_data_rate": 2,  # 上传数据速率
            }

            # 数据回调函数
            self._data_callback: Optional[Callable[[np.ndarray, int], None]] = None
        except OSError as e:
            self.device_work_status = DeviceWorkStatus.ERROR
            self.device_init_status = DeviceInitStatus.UNINITIALIZED

    def close_device(self) -> bool:
        """关闭设备"""
        if self.device_work_status == DeviceWorkStatus.ACQUIRING:
            logger.warning("设备正在采集，先停止采集")
            self.stop_acquisition()
        elif self.device_work_status == DeviceWorkStatus.CLOSED:
            logger.warning("设备已关闭")
            return
        if self.device.close():
            self.device_work_status = DeviceWorkStatus.CLOSED
            self.work_status_changed.emit(self.device_work_status)

            logger.info("设备已关闭")
            return True
        else:
            logger.error("设备关闭失败")
            return False

    def initialize(self) -> bool:
        """初始化设备，设置各项参数

        返回:
            初始化是否成功
        """
        if self.device_work_status in [DeviceWorkStatus.CLOSED, DeviceWorkStatus.ERROR]:
            logger.warning("设备未打开，无法初始化")
            return False

        if self.device_work_status == DeviceWorkStatus.ACQUIRING:
            logger.warning("设备正在采集，无法初始化")
            return False

        if self.device_init_status == DeviceInitStatus.INITIALIZED:
            logger.info("设备已初始化，无需重复初始化")
            return True

        if self.device.initialize(
            self.config["scan_rate"],
            self.config["point_num_per_scan"],
            self.config["pulse_width"],
            self.config["upload_data_rate"],
        ):
            self.device_init_status = DeviceInitStatus.INITIALIZED
            self.init_status_changed.emit(self.device_init_status)
            logger.info("设备初始化成功")
            return True

        logger.error("设备初始化失败")
        return False

    def set_config(self, config: Dict[str, Any]) -> bool:
        """设置设备配置并初始化设备，但不自动重新开始采集

        参数:
            config: 配置参数字典

        返回:
            是否成功设置配置
        """
        self.config.update(config)
        self.device_init_status = DeviceInitStatus.UNINITIALIZED
        self.init_status_changed.emit(self.device_init_status)
        logger.info("配置参数已更新，请重新初始化设备")
        return True

    def set_data_callback(self, callback: Callable[[np.ndarray, int], None]) -> None:
        """设置数据回调函数

        参数:
            callback: 接收数据的回调函数，参数为(数据数组, 点数)
                     数据数组为numpy.ndarray类型，元素类型为int16
        """
        self._data_callback = callback
        logger.info("数据回调函数已设置")

    def start_acquisition(self) -> bool:
        """开始数据采集

        返回:
            是否成功启动采集
        """
        if (
            self.device_work_status != DeviceWorkStatus.OPENED
            or self.device_init_status != DeviceInitStatus.INITIALIZED
        ):
            logger.warning("设备未打开或未初始化，无法开始采集")
            return False

        # 启动设备
        if self.device.start():
            self.device_work_status = DeviceWorkStatus.ACQUIRING
            self.work_status_changed.emit(self.device_work_status)

            # 创建并启动采集线程
            self.collect_worker = CollectWorker(self.device, self)
            self.collect_worker.set_config(self.config)
            if self._data_callback:
                self.collect_worker.data_ready.connect(
                    self._data_callback, Qt.ConnectionType.QueuedConnection
                )
            self.collect_worker.start()  # 直接启动线程

            logger.info("设备已开始采集")
            return True

        logger.error("启动设备失败")
        return False

    def stop_acquisition(self) -> bool:
        """停止数据采集

        返回:
            是否成功停止采集
        """
        if self.device_work_status != DeviceWorkStatus.ACQUIRING:
            logger.warning("设备当前不在采集状态")
            return False

        if self.collect_worker and self.collect_worker.is_running():
            logger.debug("请求停止采集线程")
            self.collect_worker.stop()
            self.collect_worker.wait()  # 等待线程结束

        if self.device.stop():
            self.device_work_status = DeviceWorkStatus.OPENED
            self.work_status_changed.emit(self.device_work_status)
            logger.info("设备已停止采集")
            return True

        logger.error("停止设备失败")
        return False
