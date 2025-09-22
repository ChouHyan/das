#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
数据保存设置对话框模块
用于配置数据保存参数
"""

from PySide6.QtWidgets import QFileDialog, QFormLayout, QGroupBox, QPushButton

from ui.dialogs.setting_dialog import BaseSettingDialog
from utils.logger import get_logger

# 获取日志记录器
logger = get_logger(__name__)


class StoreSettingDialog(BaseSettingDialog):
    """数据保存设置对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("数据保存设置")

        # 数据保存配置组
        self.data_storage_group = QGroupBox("数据保存配置")
        self.data_storage_form = QFormLayout(self.data_storage_group)
        self.main_layout.addWidget(self.data_storage_group)
        self.main_layout.addWidget(self.button_box)
        # 添加数据保存配置字段
        data_storage_config = self.config_manager.store_config

        # 启用数据保存
        self.enabled_field = self.create_bool_field(
            "启用数据保存", data_storage_config.enabled
        )
        self.data_storage_form.addRow(*self.enabled_field)

        # 保存目录
        self.save_directory_field = self.create_string_field(
            "数据保存目录", data_storage_config.save_directory
        )
        self.data_storage_form.addRow(*self.save_directory_field)

        # 添加浏览按钮
        self.browse_button = QPushButton("浏览...")
        self.browse_button.clicked.connect(self.browse_directory)
        self.data_storage_form.addRow("", self.browse_button)

        # 保存间隔
        self.save_interval_field = self.create_integer_field(
            "保存时间间隔 (s)",
            data_storage_config.save_interval,
            min_val=1,
            max_val=3600,
        )
        self.data_storage_form.addRow(*self.save_interval_field)

        # 数据保存目录保留大小
        self.dir_reserve_free_size_field = self.create_integer_field(
            "数据保存目录保留大小 (GB)",
            data_storage_config.dir_reserve_free_size,
            min_val=1,
            max_val=100,
        )
        self.data_storage_form.addRow(*self.dir_reserve_free_size_field)

        # 调整对话框大小
        self.resize(400, 300)
        self.setMinimumSize(400, 300)

    def browse_directory(self):
        """打开目录选择对话框"""
        directory = QFileDialog.getExistingDirectory(
            self, "选择数据保存目录", self.save_directory_field[1].text()
        )

        if directory:
            self.save_directory_field[1].setText(directory)

    def apply_settings(self):
        """应用数据保存设置"""
        # 获取数据保存配置
        data_storage_config = self.config_manager.store_config
        data_storage_config.enabled = self.enabled_field[1].isChecked()
        data_storage_config.save_directory = self.save_directory_field[1].text()
        data_storage_config.save_interval = self.save_interval_field[1].value()
        data_storage_config.dir_reserve_free_size = self.dir_reserve_free_size_field[
            1
        ].value()
        self.config_manager.store_config = data_storage_config

        # 保存更新后的配置
        self.config_manager.save_config()
        logger.info("数据保存设置已更新")
