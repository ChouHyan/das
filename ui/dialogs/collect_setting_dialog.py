#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
采集设置对话框模块
用于配置数据采集和信号处理参数
"""

from typing import Optional

import numpy as np
import pandas as pd
import pyqtgraph as pg
from PySide6.QtCore import Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.dds import find_fbg_peaks
from core.device_manager import DeviceManager, DeviceWorkStatus
from core.dis import find_effective_fiber_range
from ui.dialogs.setting_dialog import BaseSettingDialog
from utils.data import PeaksResult
from utils.logger import get_logger

# 获取日志记录器
logger = get_logger(__name__)


class CollectSettingDialog(BaseSettingDialog):
    """采集设置对话框"""

    on_peaks_confirmed = Signal(PeaksResult, int)  # peaks_result, channel

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("采集设置")

        self._setup_device()

        self._setup_ui()
        self._setup_ui_state()

        # 工作模式变更时更新按钮可见性
        self.work_mode_field[1].currentIndexChanged.connect(
            self._update_work_mode_status
        )

        # 调整对话框大小
        self.resize(1000, 600)
        self.setMinimumSize(1000, 600)

    def _setup_device(self):
        self.device_manager = DeviceManager()
        self.device_manager.set_data_callback(self._on_data_received)

    def _setup_ui(self):
        # 创建水平主布局
        main_container = QWidget()
        self.layout = QHBoxLayout(main_container)
        self.layout.setContentsMargins(10, 10, 10, 10)
        self.layout.setSpacing(10)

        # 将主容器添加到继承的BaseSettingDialog的main_layout中
        self.main_layout.addWidget(main_container)
        self.main_layout.addWidget(self.button_box)

        # 创建左侧图表区域 (占比2/3) - 使用Tab页
        self.chart_widget = QWidget()
        self.chart_layout = QVBoxLayout(self.chart_widget)
        self.chart_layout.setContentsMargins(0, 0, 0, 0)

        # 创建Tab页容器
        self.tab_widget = QTabWidget()
        self.chart_layout.addWidget(self.tab_widget)

        # 创建右侧设置区域 (占比1/3)
        self.form_widget = QWidget()
        self.form_layout = QVBoxLayout(self.form_widget)
        self.form_layout.setContentsMargins(0, 0, 0, 0)
        self.form_layout.setSpacing(10)

        # 添加到主布局，保持宽度比例为2:1
        self.layout.addWidget(self.chart_widget, 2)
        self.layout.addWidget(self.form_widget, 1)

        self._setup_chart()
        self._setup_collect_config_form()
        self._setup_signal_config_form()

    def _setup_ui_state(self):
        self.peaks_result1: Optional[PeaksResult] = None
        self.peaks_result2: Optional[PeaksResult] = None
        # 分别初始化两个通道的寻峰结果
        self.peaks_result1 = PeaksResult.init(ch=1)
        self.peaks_result2 = PeaksResult.init(ch=2)

        # 如果有任意一个通道有结果，显示图表
        if self.peaks_result1 or self.peaks_result2:
            self._plot_result()

        # 根据当前工作模式设置寻峰按钮的可见性
        self._update_work_mode_status()

    def _setup_chart(self):
        """
        初始化双通道图表Tab页
        """
        # 创建通道1 Tab页
        self.ch1_widget = QWidget()
        self.ch1_layout = QVBoxLayout(self.ch1_widget)
        self.ch1_layout.setContentsMargins(0, 0, 0, 0)

        self.plot_widget_ch1 = pg.PlotWidget()
        self.plot_widget_ch1.showGrid(x=True, y=True)
        self.plot_widget_ch1.setLabel("bottom", "采样点")
        self.plot_widget_ch1.setLabel("left", "幅值")
        self.plot_widget_ch1.addLegend()
        self.ch1_layout.addWidget(self.plot_widget_ch1)

        self.line_chart_ch1 = self.plot_widget_ch1.plot([], [], pen="b", name="幅值")
        self.scatter_chart_ch1 = self.plot_widget_ch1.plot(
            [], [], pen=None, symbol="o", symbolBrush="r", name="峰值"
        )

        # 创建通道2 Tab页
        self.ch2_widget = QWidget()
        self.ch2_layout = QVBoxLayout(self.ch2_widget)
        self.ch2_layout.setContentsMargins(0, 0, 0, 0)

        self.plot_widget_ch2 = pg.PlotWidget()
        self.plot_widget_ch2.showGrid(x=True, y=True)
        self.plot_widget_ch2.setLabel("bottom", "采样点")
        self.plot_widget_ch2.setLabel("left", "幅值")
        self.plot_widget_ch2.addLegend()
        self.ch2_layout.addWidget(self.plot_widget_ch2)

        self.line_chart_ch2 = self.plot_widget_ch2.plot([], [], pen="b", name="幅值")
        self.scatter_chart_ch2 = self.plot_widget_ch2.plot(
            [], [], pen=None, symbol="o", symbolBrush="r", name="峰值"
        )

        # 添加Tab页到Tab容器
        self.tab_widget.addTab(self.ch1_widget, "通道1")
        self.tab_widget.addTab(self.ch2_widget, "通道2")

        # 为双通道添加阈值线和竖线
        # 通道1的阈值线和竖线
        self.threshold_line_ch1 = pg.InfiniteLine(
            pos=self.config_manager.collect_config.peak_threshold,
            angle=0,
            pen=pg.mkPen(color="g", width=2, style=pg.QtCore.Qt.PenStyle.DashLine),
            label="阈值",
            labelOpts={"position": 0.95, "color": "g"},
        )
        self.plot_widget_ch1.addItem(self.threshold_line_ch1)

        # 通道2的阈值线和竖线
        self.threshold_line_ch2 = pg.InfiniteLine(
            pos=self.config_manager.collect_config.peak_threshold,
            angle=0,
            pen=pg.mkPen(color="g", width=2, style=pg.QtCore.Qt.PenStyle.DashLine),
            label="阈值",
            labelOpts={"position": 0.95, "color": "g"},
        )
        self.plot_widget_ch2.addItem(self.threshold_line_ch2)

        # 为了向后兼容，保留原有变量名（指向当前活动通道）
        self.plot_widget = self.plot_widget_ch1
        self.line_chart = self.line_chart_ch1
        self.scatter_chart = self.scatter_chart_ch1
        self.threshold_line = self.threshold_line_ch1

        # 为双通道添加起始点和结束点竖线
        # 通道1的竖线
        self.start_line_ch1 = pg.InfiniteLine(
            pos=0,
            angle=90,
            pen=pg.mkPen(color="r", width=2, style=pg.QtCore.Qt.PenStyle.DashLine),
            label="起始点",
            labelOpts={"position": 0.95, "color": "r"},
        )
        self.end_line_ch1 = pg.InfiniteLine(
            pos=0,
            angle=90,
            pen=pg.mkPen(color="r", width=2, style=pg.QtCore.Qt.PenStyle.DashLine),
            label="结束点",
            labelOpts={"position": 0.95, "color": "r"},
        )
        self.start_line_ch1.setVisible(False)
        self.end_line_ch1.setVisible(False)
        self.plot_widget_ch1.addItem(self.start_line_ch1)
        self.plot_widget_ch1.addItem(self.end_line_ch1)

        # 通道2的竖线
        self.start_line_ch2 = pg.InfiniteLine(
            pos=0,
            angle=90,
            pen=pg.mkPen(color="r", width=2, style=pg.QtCore.Qt.PenStyle.DashLine),
            label="起始点",
            labelOpts={"position": 0.95, "color": "r"},
        )
        self.end_line_ch2 = pg.InfiniteLine(
            pos=0,
            angle=90,
            pen=pg.mkPen(color="r", width=2, style=pg.QtCore.Qt.PenStyle.DashLine),
            label="结束点",
            labelOpts={"position": 0.95, "color": "r"},
        )
        self.start_line_ch2.setVisible(False)
        self.end_line_ch2.setVisible(False)
        self.plot_widget_ch2.addItem(self.start_line_ch2)
        self.plot_widget_ch2.addItem(self.end_line_ch2)

        # 为了向后兼容，保留原有变量名（指向当前活动通道）
        self.start_line = self.start_line_ch1
        self.end_line = self.end_line_ch1

        # 跟踪items是否已添加到plot_widget
        self._scatter_added = True
        self._threshold_added = True
        self._start_line_added = True
        self._end_line_added = True

    def _setup_collect_config_form(self):
        # 采集配置组
        self.collect_form_group = QGroupBox("采集配置")
        self.collect_form = QFormLayout(self.collect_form_group)
        self.form_layout.addWidget(self.collect_form_group)

        self.tips_label = QLabel("Tips: 修改配置后，先点击应用，再寻峰")
        self.tips_label.setStyleSheet("color: red;")
        self.collect_form.addRow("", self.tips_label)

        # 添加采集配置字段
        collect_config = self.config_manager.collect_config

        # 创建采集配置输入字段
        self.point_num_field = self.create_integer_field(
            "采集点数",
            collect_config.point_num_per_scan,
            min_val=512,
            max_val=512000,
            step=512,
        )
        # 添加点数变化事件处理
        self.point_num_field[1].editingFinished.connect(self._adjust_point_num)
        self.collect_form.addRow(*self.point_num_field)

        self.scan_rate_field = self.create_integer_field(
            "扫描速率 (Hz)",
            collect_config.scan_rate,
            min_val=1000,
            max_val=100000,
            step=1000,
        )
        self.collect_form.addRow(*self.scan_rate_field)

        self.pulse_width_field = self.create_integer_field(
            "脉冲宽度 (ns)",
            collect_config.pulse_width,
            min_val=10,
            max_val=200,
            step=10,
        )
        self.collect_form.addRow(*self.pulse_width_field)

        # 添加上传数据速率字段，枚举
        self.upload_data_rate_field = self.create_combo_field(
            "上传数据速率",
            collect_config.upload_data_rate,
            [
                {"label": "1GSps", "value": 1},
                {"label": "500MSps", "value": 2},
                {"label": "250MSps", "value": 4},
                {"label": "125MSps", "value": 8},
                {"label": "83.333MSps", "value": 12},
                {"label": "62.5MSps", "value": 16},
                {"label": "50MSps", "value": 20},
                {"label": "41.66MSps", "value": 24},
            ],
        )
        self.collect_form.addRow(*self.upload_data_rate_field)

        self.work_mode_field = self.create_combo_field(
            "工作模式", collect_config.work_mode, ["弱光栅", "分布式"]
        )
        self.collect_form.addRow(*self.work_mode_field)

        # 添加通道选择配置
        self.channel_field = self.create_combo_field(
            "采集通道",
            collect_config.ch,
            [
                {
                    "label": "通道1",
                    "value": 1,
                },
                {
                    "label": "通道2",
                    "value": 2,
                },
            ],
        )
        self.collect_form.addRow(*self.channel_field)
        # 连接通道切换信号
        self.channel_field[1].currentIndexChanged.connect(self._on_channel_changed)

        self.grating_spacing_field = self.create_integer_field(
            "光栅点间距 (m)",
            collect_config.fbg_length,
            min_val=1,
            max_val=5,
            step=1,
        )
        self.collect_form.addRow(*self.grating_spacing_field)

        self.peak_threshold_field = self.create_integer_field(
            "寻峰阈值",
            collect_config.peak_threshold,
            min_val=100,
            max_val=10000,
            step=100,
        )
        # 添加阈值变化事件处理
        self.peak_threshold_field[1].valueChanged.connect(self._on_threshold_changed)
        self.collect_form.addRow(*self.peak_threshold_field)

        self.group_count_field = self.create_integer_field(
            "优选法分组长度",
            collect_config.group_count,
            min_val=1,
            max_val=100,
            step=1,
        )
        self.collect_form.addRow(*self.group_count_field)

        # 添加相位计算模式选择
        phase_mode_items = [
            {"label": "相位率", "value": 1},  # 显示文本为"相位率", 数据值为1
            {"label": "相位", "value": 2},  # 显示文本为"相位", 数据值为2
        ]
        self.phase_mode_field = self.create_combo_field(
            "相位计算模式", collect_config.phase_mode, phase_mode_items
        )
        # 添加工具提示说明
        self.phase_mode_field[1].setToolTip(
            "相位计算模式:\n"
            "• 相位率(1): 对相位进行时间求导，适合动态振动检测\n"
            "• 相位(2): 直接使用解卷绕后的相位值，适合静态位移监测"
        )
        self.collect_form.addRow(*self.phase_mode_field)

        # 添加寻峰质量展示
        self.find_peak_score_label = QLabel("寻峰质量: 0")
        self.collect_form.addRow("", self.find_peak_score_label)

        # 添加寻峰按钮
        self.find_peak_button = QPushButton("寻峰")
        self.find_peak_button.clicked.connect(self._on_find_peaks)
        self.find_peak_button.setFixedWidth(100)
        self.collect_form.addRow("", self.find_peak_button)

        # 添加导出和导入峰值点按钮
        peaks_btn_layout = QHBoxLayout()
        self.export_peaks_button = QPushButton("导出峰值")
        self.export_peaks_button.clicked.connect(self._on_export_peaks)
        self.export_peaks_button.setFixedWidth(100)
        self.import_peaks_button = QPushButton("导入峰值")
        self.import_peaks_button.clicked.connect(self._on_import_peaks)
        self.import_peaks_button.setFixedWidth(100)
        peaks_btn_layout.addWidget(self.export_peaks_button)
        peaks_btn_layout.addWidget(self.import_peaks_button)
        self.collect_form.addRow("", peaks_btn_layout)

        # 添加扫描按钮
        self.pre_scan_button = QPushButton("扫描")
        self.pre_scan_button.clicked.connect(self._on_pre_scan)
        self.pre_scan_button.setFixedWidth(100)
        self.collect_form.addRow("", self.pre_scan_button)

    def _setup_signal_config_form(self):
        # 信号处理配置组
        self.signal_form_group = QGroupBox("信号处理配置")
        self.signal_form = QFormLayout(self.signal_form_group)
        self.form_layout.addWidget(self.signal_form_group)

        # 添加信号处理配置字段
        signal_config = self.config_manager.signal_config

        # 创建信号处理配置输入字段
        self.ste_freq_low_field = self.create_integer_field(
            "短时能量频率下限 (Hz)",
            signal_config.ste_freq_low,
            min_val=1,
            max_val=1000,
        )
        self.signal_form.addRow(*self.ste_freq_low_field)

        self.ste_freq_high_field = self.create_integer_field(
            "短时能量频率上限 (Hz)",
            signal_config.ste_freq_high,
            min_val=1,
            max_val=10000,
        )
        self.signal_form.addRow(*self.ste_freq_high_field)

    @Slot()
    def _update_work_mode_status(self):
        """根据工作模式更新UI状态"""
        work_mode = self.work_mode_field[1].currentText()

        if work_mode == "弱光栅":
            self.tips_label.setText("Tips: 修改配置后，先点击应用，再寻峰")

            self.grating_spacing_field[0].setVisible(True)
            self.grating_spacing_field[1].setVisible(True)
            self.peak_threshold_field[0].setVisible(True)
            self.peak_threshold_field[1].setVisible(True)
            self.group_count_field[0].setVisible(False)
            self.group_count_field[1].setVisible(False)

            self.find_peak_button.setVisible(True)
            self.find_peak_score_label.setVisible(True)
            self.export_peaks_button.setVisible(True)
            self.import_peaks_button.setVisible(True)
            self.pre_scan_button.setVisible(False)

            # 安全地添加items
            if not self._scatter_added:
                self.plot_widget.addItem(self.scatter_chart)
                self._scatter_added = True
            if not self._threshold_added:
                self.plot_widget.addItem(self.threshold_line)
                self._threshold_added = True

            # 更新阈值线位置
            threshold = self.config_manager.collect_config.peak_threshold
            self.threshold_line.setPos(threshold)
            self.threshold_line.setVisible(True)

            # 检查是否有峰值数据，如果有则重新绘制
            if hasattr(self, "peaks_result") and self.peaks_result1 is not None:
                # 确保在弱光栅模式下显示峰值点
                if (
                    hasattr(self.peaks_result1, "peak_indices")
                    and hasattr(self.peaks_result1, "peaks")
                    and self.peaks_result1.peak_indices is not None
                    and len(self.peaks_result1.peak_indices) > 0
                ):
                    self.scatter_chart.setData(
                        x=self.peaks_result1.peak_indices, y=self.peaks_result1.peaks
                    )
                    self.scatter_chart.setVisible(True)

            # 隐藏分布式模式的起始点和结束点竖线
            self.start_line.setVisible(False)
            self.end_line.setVisible(False)
        else:
            self.tips_label.setText("Tips: 修改配置后，先点击应用，再扫描")

            self.grating_spacing_field[0].setVisible(False)
            self.grating_spacing_field[1].setVisible(False)
            self.peak_threshold_field[0].setVisible(False)
            self.peak_threshold_field[1].setVisible(False)
            self.group_count_field[0].setVisible(True)
            self.group_count_field[1].setVisible(True)

            self.find_peak_button.setVisible(False)
            self.find_peak_score_label.setVisible(False)
            self.export_peaks_button.setVisible(False)
            self.import_peaks_button.setVisible(False)
            self.pre_scan_button.setVisible(True)

            # 安全地移除items
            try:
                if self._scatter_added:
                    self.plot_widget.removeItem(self.scatter_chart)
                    self._scatter_added = False
            except Exception as e:
                logger.debug(f"移除散点图失败: {str(e)}")

            try:
                if self._threshold_added:
                    self.plot_widget.removeItem(self.threshold_line)
                    self._threshold_added = False
            except Exception as e:
                logger.debug(f"移除阈值线失败: {str(e)}")

            # 如果已有结果，显示分布式模式的起始点和结束点竖线
            if (
                hasattr(self, "peaks_result")
                and self.peaks_result1
                and hasattr(self.peaks_result1, "cut_index_for")
            ):
                self.start_line.setVisible(True)
                self.end_line.setVisible(True)

    def apply_settings(self):
        """应用采集设置"""
        # 获取采集配置
        collect_config = self.config_manager.collect_config

        # 确保点数是512的倍数
        point_num = self.point_num_field[1].value()
        adjusted_point_num = ((point_num + 511) // 512) * 512
        if adjusted_point_num != point_num:
            self.point_num_field[1].setValue(adjusted_point_num)
            point_num = adjusted_point_num

        collect_config.point_num_per_scan = point_num
        collect_config.scan_rate = self.scan_rate_field[1].value()
        collect_config.pulse_width = self.pulse_width_field[1].value()
        collect_config.upload_data_rate = self.upload_data_rate_field[1].currentData()
        collect_config.work_mode = self.work_mode_field[1].currentText()
        collect_config.fbg_length = self.grating_spacing_field[1].value()
        collect_config.peak_threshold = self.peak_threshold_field[1].value()
        collect_config.group_count = self.group_count_field[1].value()
        collect_config.phase_mode = self.phase_mode_field[1].currentData()
        self.config_manager.collect_config = collect_config

        # 获取信号处理配置
        signal_config = self.config_manager.signal_config
        signal_config.ste_freq_low = self.ste_freq_low_field[1].value()
        signal_config.ste_freq_high = self.ste_freq_high_field[1].value()
        self.config_manager.signal_config = signal_config

        # 保存更新后的配置
        self.config_manager.save_config()
        logger.info("采集设置已更新")

        # 通知多进程系统更新通道配置
        if hasattr(self.parent(), 'multiprocess_system') and self.parent().multiprocess_system:
            try:
                # 构建通道配置字典
                channel_config = {
                    'point_num_per_scan': collect_config.point_num_per_scan,
                    'scan_rate': collect_config.scan_rate,
                    'pulse_width': collect_config.pulse_width,
                    'upload_data_rate': collect_config.upload_data_rate,
                    'work_mode': collect_config.work_mode,
                    'fbg_length': collect_config.fbg_length,
                    'peak_threshold': collect_config.peak_threshold,
                    'group_count': collect_config.group_count,
                    'phase_mode': collect_config.phase_mode,
                    'ste_freq_low': signal_config.ste_freq_low,
                    'ste_freq_high': signal_config.ste_freq_high
                }
                
                # 更新所有通道的配置
                for channel_id in [1, 2]:
                    success = self.parent().multiprocess_system.update_channel_config(channel_id, channel_config)
                    if success:
                        logger.info(f"通道 {channel_id} 配置更新成功")
                    else:
                        logger.warning(f"通道 {channel_id} 配置更新失败")
            except Exception as e:
                logger.error(f"更新多进程系统通道配置时发生异常: {str(e)}")

        # 更新寻峰按钮可见性
        self._update_work_mode_status()

    @Slot()
    def _on_find_peaks(self):
        """
        弱光栅模式：寻峰+幅值、峰点绘图
        """
        if not self._validate_device_status():
            return

        # 初始化设备
        if not self._configure_and_initialize_device():
            return

        if not self.device_manager.start_acquisition():
            QMessageBox.warning(self, "采集失败", "无法启动数据采集，请重试")
            return

        logger.info("开始弱光栅模式寻峰")

    @Slot()
    def _on_pre_scan(self):
        """
        分布式模式：查找有效数据范围+仅幅值绘图
        """
        if not self._validate_device_status():
            return

        # 初始化设备
        if not self._configure_and_initialize_device():
            return

        if not self.device_manager.start_acquisition():
            QMessageBox.warning(self, "采集失败", "无法启动数据采集，请重试")
            return

        logger.info("开始分布式模式扫描")

    def _validate_device_status(self):
        """验证设备状态"""
        if self.device_manager.device_work_status == DeviceWorkStatus.ACQUIRING:
            QMessageBox.warning(self, "正在采集数据", "请先停止采集")
            return False

        if self.device_manager.device_work_status != DeviceWorkStatus.OPENED:
            QMessageBox.warning(self, "设备未打开", "请先打开设备")
            return False

        return True

    def _configure_and_initialize_device(self):
        """配置并初始化设备"""
        try:
            scan_rate = self.scan_rate_field[1].value()
            point_num_per_scan = self.point_num_field[1].value()
            pulse_width = self.pulse_width_field[1].value()
            upload_data_rate = self.upload_data_rate_field[1].currentData()

            if not self.device_manager.set_config(
                {
                    "scan_rate": scan_rate,
                    "point_num_per_scan": point_num_per_scan,
                    "pulse_width": pulse_width,
                    "upload_data_rate": upload_data_rate,
                }
            ):
                QMessageBox.warning(self, "设备配置失败", "请检查设备设置")
                return False

            if not self.device_manager.initialize():
                QMessageBox.warning(self, "设备初始化失败", "请检查设备设置")
                return False

            return True
        except Exception as e:
            logger.error(f"设备配置初始化失败: {str(e)}")
            QMessageBox.warning(self, "设备配置初始化失败", f"错误: {str(e)}")
            return False

    def _on_data_received(self, data: np.ndarray, points_num: int):
        """处理接收到的数据"""
        try:
            # 停止采集
            self.device_manager.stop_acquisition()

            if data is None or len(data) == 0:
                QMessageBox.warning(self, "数据错误", "接收到的数据为空")
                return

            collect_config = self.config_manager.collect_config
            work_mode = self.work_mode_field[1].currentText()

            # 提取幅值数据
            amplitude1 = data[1::4, :]  # 通道1幅值
            amplitude2 = data[3::4, :]  # 通道2幅值
            if amplitude1.size == 0 or amplitude2.size == 0:
                QMessageBox.warning(self, "数据错误", "幅值数据为空")
                return

            # 获取当前选中的通道
            selected_channel = self.channel_field[1].currentData()
            if selected_channel is None:
                selected_channel = 1  # 默认为通道1

            # 根据选中的通道处理数据
            if selected_channel == 1:
                # 根据工作模式决定是否执行寻峰
                if work_mode == "分布式":
                    self._process_distributed_mode_data(
                        amplitude1, amplitude2, selected_channel
                    )
                else:
                    self._process_weak_grating_mode_data(
                        amplitude1, amplitude2, selected_channel
                    )
            else:
                # 根据工作模式决定是否执行寻峰
                if work_mode == "分布式":
                    self._process_distributed_mode_data(
                        amplitude1, amplitude2, selected_channel
                    )
                else:
                    self._process_weak_grating_mode_data(
                        amplitude1, amplitude2, selected_channel
                    )

            # 保存结果并更新UI
            if self.peaks_result1:
                self.peaks_result1.save(ch=1)
                self.on_peaks_confirmed.emit(self.peaks_result1, 1)
            if self.peaks_result2:
                self.peaks_result2.save(ch=2)
                self.on_peaks_confirmed.emit(self.peaks_result2, 2)

            # 只需要调用一次绘图更新
            self._plot_result()

        except Exception as e:
            logger.error(f"数据处理失败: {str(e)}")
            QMessageBox.warning(self, "数据处理失败", f"错误: {str(e)}")

    def _process_distributed_mode_data(self, amplitude1, amplitude2, selected_channel):
        """处理分布式模式数据"""
        collect_config = self.config_manager.collect_config
        try:
            # 选择当前要处理的通道数据
            amplitude = amplitude1 if selected_channel == 1 else amplitude2

            # 分布式模式下，查找有效数据范围（使用MATLAB 0610版本算法）
            cut_index_for, cut_index_be = find_effective_fiber_range(
                amplitude, collect_config.upload_data_rate
            )
            amplitude_copy = amplitude.copy()
            amplitude = amplitude[cut_index_for:cut_index_be, :]
            n, _ = amplitude.shape

            # 确保组数合理，防止除零错误
            group_count = max(1, collect_config.group_count)

            # 确保有足够的数据点进行分组
            if n < group_count:
                logger.warning(f"数据点数 {n} 小于分组数 {group_count}，将调整为 {n}")
                group_count = n

            groups_num = max(1, n // group_count)  # 确保至少有1组
            peak_indices = np.arange(groups_num)
            peaks = np.zeros(groups_num)

            # 根据选中的通道保存结果
            peaks_result = PeaksResult(
                peak_indices=peak_indices,
                peaks=peaks,
                local_evaluate=0,
                amplitude=amplitude_copy,
                cut_index_for=cut_index_for,
                cut_index_be=cut_index_be,
            )

            if selected_channel == 1:
                self.peaks_result1 = peaks_result
            else:
                self.peaks_result2 = peaks_result
        except Exception as e:
            logger.error(f"分布式模式数据处理失败: {str(e)}")
            raise

    def _process_weak_grating_mode_data(self, amplitude1, amplitude2, selected_channel):
        """处理弱光栅模式数据"""
        collect_config = self.config_manager.collect_config
        try:
            # 选择当前要处理的通道数据
            amplitude = amplitude1 if selected_channel == 1 else amplitude2

            # 弱光栅模式下执行寻峰
            peak_indices, peaks, local_evaluate = find_fbg_peaks(
                amplitude,
                collect_config.peak_threshold,
                collect_config.fbg_length,
            )

            # 根据选中的通道保存结果
            peaks_result = PeaksResult(
                peak_indices=peak_indices,
                peaks=peaks,
                local_evaluate=local_evaluate,
                amplitude=amplitude,
                cut_index_for=None,
                cut_index_be=None,
            )

            if selected_channel == 1:
                self.peaks_result1 = peaks_result
            else:
                self.peaks_result2 = peaks_result
        except Exception as e:
            logger.error(f"弱光栅模式寻峰失败: {str(e)}")
            raise

    def _plot_result(self):
        """绘制寻峰结果"""
        try:
            # 获取当前选中的通道
            selected_channel = self.channel_field[1].currentData()
            if selected_channel is None:
                selected_channel = 1  # 默认为通道1

            # 根据通道选择结果数据
            peaks_result = (
                self.peaks_result1 if selected_channel == 1 else self.peaks_result2
            )

            if peaks_result is None:
                logger.warning(f"通道{selected_channel}没有寻峰/扫描结果可显示")
                return

            if not hasattr(peaks_result, "amplitude") or peaks_result.amplitude is None:
                logger.warning(f"通道{selected_channel}幅值数据为空，无法绘图")
                return

            # 验证幅值数据的维度
            if len(peaks_result.amplitude.shape) < 2:
                logger.warning(f"通道{selected_channel}幅值数据维度不足，无法绘图")
                return

            if peaks_result.amplitude.shape[1] == 0:
                logger.warning(f"通道{selected_channel}幅值数据列数为0，无法绘图")
                return

            collect_config = self.config_manager.collect_config
            work_mode = collect_config.work_mode

            # 绘制双通道数据
            self._plot_dual_channel_data(peaks_result, selected_channel)

            # 根据工作模式更新UI显示
            if work_mode == "弱光栅":
                self._update_weak_grating_mode_display(peaks_result, selected_channel)
            else:
                self._update_distributed_mode_display(peaks_result, selected_channel)

        except Exception as e:
            logger.error(f"绘制结果失败: {str(e)}")
            QMessageBox.warning(self, "绘制失败", f"显示结果时发生错误: {str(e)}")

    def _plot_dual_channel_data(self, peaks_result, selected_channel):
        """绘制双通道数据"""
        try:
            # 选择对应的绘图组件
            if selected_channel == 1:
                line_chart = self.line_chart_ch1
                scatter_chart = self.scatter_chart_ch1
                # 切换到通道1的tab页
                self.tab_widget.setCurrentIndex(0)
            else:
                line_chart = self.line_chart_ch2
                scatter_chart = self.scatter_chart_ch2
                # 切换到通道2的tab页
                self.tab_widget.setCurrentIndex(1)

            # 绘制幅值曲线
            line_chart.setData(
                np.arange(peaks_result.amplitude.shape[0]),
                peaks_result.amplitude[:, -1],
            )

            # 更新向后兼容的引用
            self.line_chart = line_chart
            self.scatter_chart = scatter_chart

        except Exception as e:
            logger.error(f"绘制双通道数据失败: {str(e)}")
            raise

    def _update_weak_grating_mode_display(self, peaks_result, selected_channel):
        """更新弱光栅模式下的显示"""
        try:
            # 确保峰值评分存在
            if hasattr(peaks_result, "local_evaluate"):
                self.find_peak_score_label.setText(
                    f"通道{selected_channel}寻峰质量: {peaks_result.local_evaluate}"
                )

            # 选择对应通道的组件
            if selected_channel == 1:
                threshold_line = self.threshold_line_ch1
                scatter_chart = self.scatter_chart_ch1
                start_line = self.start_line_ch1
                end_line = self.end_line_ch1
            else:
                threshold_line = self.threshold_line_ch2
                scatter_chart = self.scatter_chart_ch2
                start_line = self.start_line_ch2
                end_line = self.end_line_ch2

            # 绘制阈值线
            threshold = self.config_manager.collect_config.peak_threshold
            threshold_line.setPos(threshold)
            threshold_line.setVisible(True)

            # 绘制峰值散点图
            if (
                hasattr(peaks_result, "peak_indices")
                and hasattr(peaks_result, "peaks")
                and peaks_result.peak_indices is not None
                and len(peaks_result.peak_indices) > 0
            ):
                scatter_chart.setData(
                    x=peaks_result.peak_indices,
                    y=peaks_result.peaks,
                )
                scatter_chart.setVisible(True)
            else:
                scatter_chart.setVisible(False)
                logger.warning("没有峰值点可显示")

            # 隐藏分布式模式的起始点和结束点竖线
            start_line.setVisible(False)
            end_line.setVisible(False)

            # 更新向后兼容的引用
            self.threshold_line = threshold_line
            self.scatter_chart = scatter_chart
            self.start_line = start_line
            self.end_line = end_line
        except Exception as e:
            logger.error(f"更新弱光栅显示失败: {str(e)}")
            raise

    def _update_distributed_mode_display(self, peaks_result, selected_channel):
        """更新分布式模式下的显示"""
        try:
            # 选择对应通道的组件
            if selected_channel == 1:
                threshold_line = self.threshold_line_ch1
                scatter_chart = self.scatter_chart_ch1
                start_line = self.start_line_ch1
                end_line = self.end_line_ch1
            else:
                threshold_line = self.threshold_line_ch2
                scatter_chart = self.scatter_chart_ch2
                start_line = self.start_line_ch2
                end_line = self.end_line_ch2

            # 分布式模式下显示起始点和结束点
            has_cut_indices = (
                hasattr(peaks_result, "cut_index_for")
                and hasattr(peaks_result, "cut_index_be")
                and peaks_result.cut_index_for is not None
                and peaks_result.cut_index_be is not None
            )

            if has_cut_indices:
                start_line.setPos(peaks_result.cut_index_for)
                end_line.setPos(peaks_result.cut_index_be)
                start_line.setVisible(True)
                end_line.setVisible(True)
            else:
                start_line.setVisible(False)
                end_line.setVisible(False)
                logger.warning(f"通道{selected_channel}没有有效的起始和结束点")

            # 隐藏弱光栅模式的散点图和阈值线
            scatter_chart.setVisible(False)
            threshold_line.setVisible(False)

            # 更新向后兼容的引用
            self.threshold_line = threshold_line
            self.scatter_chart = scatter_chart
            self.start_line = start_line
            self.end_line = end_line
        except Exception as e:
            logger.error(f"更新分布式显示失败: {str(e)}")
            raise

    @Slot()
    def _on_channel_changed(self):
        """通道切换时的处理"""
        try:
            selected_channel = self.channel_field[1].currentData()
            if selected_channel is None:
                selected_channel = 1  # 默认为通道1

            # 切换到对应的Tab页
            if selected_channel == 1:
                self.tab_widget.setCurrentIndex(0)
            else:
                self.tab_widget.setCurrentIndex(1)

            # 如果有寻峰结果，重新绘制
            self._plot_result()

        except Exception as e:
            logger.error(f"通道切换失败: {str(e)}")

    @Slot()
    def _adjust_point_num(self):
        """将采集点数调整为大于并最接近512的倍数"""
        # 获取当前值
        value = self.point_num_field[1].value()

        # 向上取整到512的倍数
        adjusted_value = ((value + 511) // 512) * 512

        # 确保调整后的值在允许的范围内
        adjusted_value = max(512, min(adjusted_value, 512000))

        # 如果值发生变化，则更新
        if adjusted_value != value:
            logger.debug(f"采集点数从 {value} 调整为 {adjusted_value}")
            # 阻断信号以防止递归触发
            self.point_num_field[1].blockSignals(True)
            self.point_num_field[1].setValue(adjusted_value)
            self.point_num_field[1].blockSignals(False)

    def closeEvent(self, event: QCloseEvent):
        """对话框关闭事件处理"""
        try:
            # 确保设备停止采集
            if (
                self.device_manager
                and self.device_manager.device_work_status == DeviceWorkStatus.ACQUIRING
            ):
                logger.info("对话框关闭，停止设备采集")
                self.device_manager.stop_acquisition()

            # 调用父类的closeEvent
            super().closeEvent(event)
        except Exception as e:
            logger.error(f"对话框关闭时发生错误: {str(e)}")
            # 无论发生什么错误，都确保对话框能正常关闭
            super().closeEvent(event)

    # 添加导出峰值点到CSV文件的方法
    @Slot()
    def _on_export_peaks(self):
        """导出峰值点到CSV文件"""
        # 获取当前选中的通道
        selected_channel = self.channel_field[1].currentData()
        if selected_channel is None:
            selected_channel = 1

        # 根据选中的通道获取对应的peaks_result
        peaks_result = (
            self.peaks_result1 if selected_channel == 1 else self.peaks_result2
        )

        if not peaks_result:
            QMessageBox.warning(
                self,
                "导出失败",
                f"通道{selected_channel}没有可导出的峰值点数据，请先进行寻峰",
            )
            return

        if (
            not hasattr(peaks_result, "peak_indices")
            or len(peaks_result.peak_indices) == 0
        ):
            QMessageBox.warning(
                self, "导出失败", f"通道{selected_channel}没有找到峰值点，请先进行寻峰"
            )
            return

        try:
            # 获取保存文件路径
            file_path, _ = QFileDialog.getSaveFileName(
                self, "导出峰值点", "", "CSV文件 (*.csv)"
            )
            if not file_path:
                return

            # 创建DataFrame
            df = pd.DataFrame(
                {
                    "peak_index": peaks_result.peak_indices,
                    "peak_value": peaks_result.peaks,
                }
            )

            # 保存到CSV
            df.to_csv(file_path, index=False)
            logger.info(f"峰值点数据已导出到: {file_path}")
            QMessageBox.information(
                self, "导出成功", f"峰值点数据已导出到:\n{file_path}"
            )
        except Exception as e:
            logger.error(f"导出峰值点失败: {str(e)}")
            QMessageBox.warning(
                self, "导出失败", f"导出峰值点数据时发生错误:\n{str(e)}"
            )

    @Slot()
    def _on_import_peaks(self):
        """从文件导入峰值点"""
        if not self.peaks_result1 and not self.peaks_result2:
            QMessageBox.warning(self, "导入失败", "没有可更新的峰值数据，请先进行寻峰")
            return

        # 获取当前选中的通道
        selected_channel = self.channel_field[1].currentData()
        if selected_channel is None:
            selected_channel = 1

        try:
            # 获取导入文件路径
            file_path, _ = QFileDialog.getOpenFileName(
                self, "导入峰值点", "", "CSV文件 (*.csv)"
            )
            if not file_path:
                return

            # 读取CSV文件
            df = pd.read_csv(file_path)

            # 验证必要的列是否存在
            required_columns = ["peak_index", "peak_value"]
            if not all(col in df.columns for col in required_columns):
                QMessageBox.warning(
                    self,
                    "导入失败",
                    f"CSV文件缺少必要的列，需要包含: {', '.join(required_columns)}",
                )
                return

            # 转换为NumPy数组
            peak_indices = df["peak_index"].to_numpy().astype(int)
            peaks = df["peak_value"].to_numpy().astype(float)

            # 根据选中的通道更新对应的峰值结果
            if selected_channel == 1 and self.peaks_result1:
                self.peaks_result1.peak_indices = peak_indices
                self.peaks_result1.peaks = peaks
                self.peaks_result1.save(ch=1)
                self.on_peaks_confirmed.emit(self.peaks_result1, 1)
            elif selected_channel == 2 and self.peaks_result2:
                self.peaks_result2.peak_indices = peak_indices
                self.peaks_result2.peaks = peaks
                self.peaks_result2.save(ch=2)
                self.on_peaks_confirmed.emit(self.peaks_result2, 2)

            # 更新显示
            self._plot_result()

            logger.info(f"已从文件导入并更新峰值点数据: {file_path}")
            QMessageBox.information(self, "导入成功", "峰值点数据已成功导入并更新")
        except Exception as e:
            logger.error(f"导入峰值点失败: {str(e)}")
            QMessageBox.warning(
                self, "导入失败", f"导入峰值点数据时发生错误:\n{str(e)}"
            )

    @Slot()
    def _on_threshold_changed(self):
        """阈值变化事件处理"""
        try:
            # 只在弱光栅模式下处理阈值变化
            work_mode = self.work_mode_field[1].currentText()
            if work_mode != "弱光栅":
                return

            # 获取当前阈值
            threshold = self.peak_threshold_field[1].value()

            # 更新阈值线位置
            self.threshold_line.setPos(threshold)
            if self._threshold_added:
                self.threshold_line.setVisible(True)

        except Exception as e:
            logger.error(f"阈值变化事件处理失败: {str(e)}")
