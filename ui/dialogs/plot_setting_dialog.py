#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
绘图设置对话框模块
用于配置绘图参数
"""

from PySide6.QtWidgets import QFormLayout, QGroupBox, QVBoxLayout

from ui.dialogs.setting_dialog import BaseSettingDialog
from utils.logger import get_logger

# 获取日志记录器
logger = get_logger(__name__)


class PlotSettingDialog(BaseSettingDialog):
    """绘图设置对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("绘图设置")

        # 绘图配置组
        self.plotting_group = QGroupBox("绘图配置")
        self.plotting_form = QFormLayout(self.plotting_group)
        self.main_layout.addWidget(self.plotting_group)
        self.main_layout.addWidget(self.button_box)

        # 添加绘图配置字段
        plotting_config = self.config_manager.plot_config

        # 短时能量瀑布图上限
        self.ste_max = self.create_float_field(
            "短时能量瀑布图上限",
            plotting_config.ste_max,
            min_val=0.1,
            max_val=100.0,
            step=0.1,
        )
        self.plotting_form.addRow(*self.ste_max)

        # 短时能量瀑布图累积数据条数
        self.ste_waterfall_lines_field = self.create_integer_field(
            "短时能量瀑布图累积数据条数",
            plotting_config.ste_waterfall_lines,
            min_val=10,
            max_val=100,
            step=10,
        )
        self.plotting_form.addRow(*self.ste_waterfall_lines_field)

        # 频谱图上限
        self.spectrum_max_field = self.create_float_field(
            "频谱图上限",
            plotting_config.spectrum_max,
            min_val=0.1,
            max_val=100.0,
            step=0.1,
        )
        self.plotting_form.addRow(*self.spectrum_max_field)

        # 单点波形图自动范围
        self.waveform_auto_range_field = self.create_bool_field(
            "单点波形图自动范围",
            plotting_config.waveform_auto_range,
        )
        self.plotting_form.addRow(*self.waveform_auto_range_field)

        # 单点波形图上限
        self.waveform_max_field = self.create_float_field(
            "单点波形图上限",
            plotting_config.waveform_max,
            min_val=-100.0,
            max_val=100.0,
            step=0.1,
        )
        self.plotting_form.addRow(*self.waveform_max_field)

        # 单点波形图下限
        self.waveform_min_field = self.create_float_field(
            "单点波形图下限",
            plotting_config.waveform_min,
            min_val=-100.0,
            max_val=100.0,
            step=0.1,
        )
        self.plotting_form.addRow(*self.waveform_min_field)

        # 单点波形图窗口时间
        self.waveform_window_t_field = self.create_integer_field(
            "单点波形图窗口时间",
            plotting_config.waveform_window_t,
            min_val=0.1,
            max_val=600,
            step=0.1,
        )
        self.plotting_form.addRow(*self.waveform_window_t_field)

        # 单点频谱图自动范围
        self.single_spectrum_auto_range_field = self.create_bool_field(
            "单点频谱图自动范围",
            plotting_config.single_spectrum_auto_range,
        )
        self.plotting_form.addRow(*self.single_spectrum_auto_range_field)

        # 单点频谱图上限
        self.single_spectrum_max_field = self.create_float_field(
            "单点频谱图上限",
            plotting_config.single_spectrum_max,
            min_val=-200,
            max_val=200,
            step=1,
        )
        self.plotting_form.addRow(*self.single_spectrum_max_field)

        # 单点频谱图下限
        self.single_spectrum_min_field = self.create_float_field(
            "单点频谱图下限",
            plotting_config.single_spectrum_min,
            min_val=-200,
            max_val=200,
            step=1,
        )
        self.plotting_form.addRow(*self.single_spectrum_min_field)

        # 调整对话框大小
        self.resize(400, 400)
        self.setMinimumSize(400, 400)

    def apply_settings(self):
        """应用绘图设置"""
        # 获取绘图配置
        plot_config = self.config_manager.plot_config
        plot_config.ste_max = self.ste_max[1].value()
        plot_config.ste_waterfall_lines = self.ste_waterfall_lines_field[1].value()
        plot_config.spectrum_max = self.spectrum_max_field[1].value()
        plot_config.waveform_auto_range = self.waveform_auto_range_field[1].isChecked()
        plot_config.waveform_max = self.waveform_max_field[1].value()
        plot_config.waveform_min = self.waveform_min_field[1].value()
        plot_config.waveform_window_t = self.waveform_window_t_field[1].value()
        plot_config.single_spectrum_auto_range = self.single_spectrum_auto_range_field[
            1
        ].isChecked()
        plot_config.single_spectrum_max = self.single_spectrum_max_field[1].value()
        plot_config.single_spectrum_min = self.single_spectrum_min_field[1].value()
        self.config_manager.plot_config = plot_config

        # 保存更新后的配置
        self.config_manager.save_config()
        logger.info("绘图设置已更新")
