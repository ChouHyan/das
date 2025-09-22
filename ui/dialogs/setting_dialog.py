#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
设置对话框模块
包含所有与设置相关的对话框实现
"""

from enum import Enum

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

from core.config_manager import ConfigManager
from ui.components.switch import Switch
from utils.logger import get_logger

# 获取日志记录器
logger = get_logger(__name__)


class BaseSettingDialog(QDialog):
    """设置对话框基类"""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.config_manager = ConfigManager()

        # 设置对话框窗口属性
        self.setWindowTitle("设置")
        self.setModal(True)

        # 设置窗口图标
        self.setWindowIcon(QIcon(":/icons/app"))

        # 创建基础布局
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(10, 10, 10, 10)
        self.main_layout.setSpacing(10)

        # 创建按钮组
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes
            | QDialogButtonBox.StandardButton.No
            | QDialogButtonBox.StandardButton.Apply
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        self.button_box.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(
            self.apply_settings
        )

        # 设置按钮文本为中文
        self.button_box.button(QDialogButtonBox.StandardButton.Yes).setText("确定")
        self.button_box.button(QDialogButtonBox.StandardButton.No).setText("取消")
        self.button_box.button(QDialogButtonBox.StandardButton.Apply).setText("应用")

        # 窗口的最小尺寸
        self.setMinimumSize(400, 300)

    def create_integer_field(self, label, value, min_val=0, max_val=1000000, step=1):
        """创建整数输入字段"""
        spin_box = QSpinBox()
        spin_box.setRange(min_val, max_val)
        spin_box.setValue(value)
        spin_box.setSingleStep(step)
        return QLabel(label), spin_box

    def create_float_field(
        self, label, value, min_val=0, max_val=1000000, decimals=2, step=0.1
    ):
        """创建浮点数输入字段"""
        spin_box = QDoubleSpinBox()
        spin_box.setRange(min_val, max_val)
        spin_box.setValue(value)
        spin_box.setDecimals(decimals)
        spin_box.setSingleStep(step)
        return QLabel(label), spin_box

    def create_string_field(self, label, value):
        """创建字符串输入字段"""
        line_edit = QLineEdit(value)
        return QLabel(label), line_edit

    def create_bool_field(self, label, value):
        """创建布尔输入字段"""
        check_box = Switch(text="")
        check_box.setChecked(value)
        return QLabel(label), check_box

    def create_combo_field(self, label, value, items):
        """创建下拉框输入字段

        Args:
            label: 字段标签
            value: 当前值
            items: 选项列表，可以是字符串列表或字典列表 [{label: str, value: any}]

        Returns:
            tuple: (QLabel, QComboBox)
        """
        combo_box = QComboBox()
        combo_box.setFixedWidth(120)

        # 判断items类型并添加选项
        if items and isinstance(items[0], dict):
            # 字典列表形式
            for item in items:
                combo_box.addItem(item["label"], item["value"])

            # 设置当前值
            index = 0
            for i in range(combo_box.count()):
                if combo_box.itemData(i) == value:
                    index = i
                    break
            combo_box.setCurrentIndex(index)
        else:
            # 字符串列表形式
            combo_box.addItems(items)
            # 设置当前值
            index = combo_box.findText(value)
            if index >= 0:
                combo_box.setCurrentIndex(index)

        return QLabel(label), combo_box

    def accept(self):
        """确定按钮点击时的处理"""
        self.apply_settings()
        super().accept()

    def apply_settings(self):
        """应用设置的抽象方法"""
        # 子类需要实现此方法
        raise NotImplementedError("子类必须实现apply_settings方法")
