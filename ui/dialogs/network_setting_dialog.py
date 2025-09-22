#!/usr/bin/env python
# -*- coding: utf-8 -*-

import socket

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QPushButton,
    QWidget,
)

from ui.dialogs.setting_dialog import BaseSettingDialog
from utils.logger import get_logger

logger = get_logger(__name__)


def get_host_ips():
    """获取本机所有IP地址"""
    ip_list = []
    try:
        # 添加回环地址
        ip_list.append({"label": "本地回环 (127.0.0.1)", "value": "127.0.0.1"})
        ip_list.append({"label": "任意地址 (0.0.0.0)", "value": "0.0.0.0"})

        # 获取主机名
        hostname = socket.gethostname()
        # 获取主机名对应的IP
        host_ip = socket.gethostbyname(hostname)
        ip_list.append({"label": f"主机名IP ({host_ip})", "value": host_ip})

        # 获取所有网络接口的IP
        for interface in socket.getaddrinfo(socket.gethostname(), None):
            ip = interface[4][0]
            # 过滤IPv6地址和已添加的地址
            if ":" not in ip and ip not in [item["value"] for item in ip_list]:
                ip_list.append({"label": f"网络接口 ({ip})", "value": ip})
    except Exception as e:
        logger.error(f"获取本机IP地址失败: {e}")

    return ip_list


class NetworkSettingDialog(BaseSettingDialog):
    """网络设置对话框"""

    def __init__(self, parent=None):
        """初始化网络设置对话框"""
        super().__init__(parent)
        self.setWindowTitle("网络设置")

        # 网络配置组
        self.network_group = QGroupBox("网络配置")
        self.network_form = QFormLayout(self.network_group)
        self.main_layout.addWidget(self.network_group)
        self.main_layout.addWidget(self.button_box)

        # 获取配置
        network_config = self.config_manager.network_config

        # 添加网络配置字段
        # 启用网络传输
        self.enabled_field = self.create_bool_field(
            "启用网络传输", network_config.enabled
        )
        self.network_form.addRow(*self.enabled_field)

        # 主机地址 - 使用可编辑的下拉框
        ip_list = get_host_ips()
        self.host_combo = QComboBox()
        self.host_combo.setEditable(True)
        self.host_combo.setMinimumWidth(200)

        # 添加IP地址选项
        for ip_item in ip_list:
            self.host_combo.addItem(ip_item["label"], ip_item["value"])

        # 设置当前值
        current_ip = network_config.host
        index = -1
        for i in range(self.host_combo.count()):
            if self.host_combo.itemData(i) == current_ip:
                index = i
                break

        if index >= 0:
            self.host_combo.setCurrentIndex(index)
        else:
            # 如果当前值不在列表中，则添加并选中
            self.host_combo.addItem(current_ip, current_ip)
            self.host_combo.setCurrentIndex(self.host_combo.count() - 1)

        # 创建刷新按钮
        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh_ip_list)

        # 创建水平布局，包含下拉框和刷新按钮
        host_layout = QHBoxLayout()
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(self.host_combo)
        host_layout.addWidget(refresh_button)

        # 创建容器将layout包装起来
        host_widget = QWidget()
        host_widget.setLayout(host_layout)

        # 添加到表单
        self.network_form.addRow("主机地址:", host_widget)

        # 端口
        self.port_field = self.create_integer_field(
            "端口", network_config.port, min_val=1024, max_val=65535
        )
        self.network_form.addRow(*self.port_field)

        # 自动重连
        self.auto_reconnect_field = self.create_bool_field(
            "自动重连", network_config.auto_reconnect
        )
        self.network_form.addRow(*self.auto_reconnect_field)

        # 重连间隔
        self.reconnect_interval_field = self.create_integer_field(
            "重连间隔 (秒)", network_config.reconnect_interval, min_val=1, max_val=60
        )
        self.network_form.addRow(*self.reconnect_interval_field)

        # 调整对话框大小
        self.resize(450, 300)
        self.setMinimumSize(450, 300)

    def refresh_ip_list(self):
        """刷新IP地址列表"""
        # 保存当前输入的值
        current_text = self.host_combo.currentText()
        current_data = self.host_combo.currentData()

        # 清空下拉框
        self.host_combo.clear()

        # 重新获取IP列表并填充
        ip_list = get_host_ips()
        for ip_item in ip_list:
            self.host_combo.addItem(ip_item["label"], ip_item["value"])

        # 尝试恢复之前的选择
        if current_data:
            index = -1
            for i in range(self.host_combo.count()):
                if self.host_combo.itemData(i) == current_data:
                    index = i
                    break

            if index >= 0:
                self.host_combo.setCurrentIndex(index)
            else:
                # 如果之前的值不在列表中，则添加并选中
                self.host_combo.addItem(current_text, current_data)
                self.host_combo.setCurrentIndex(self.host_combo.count() - 1)

        logger.info("IP地址列表已刷新")

    def apply_settings(self):
        """应用网络设置"""
        # 获取网络配置
        network_config = self.config_manager.network_config

        # 更新配置
        network_config.enabled = self.enabled_field[1].isChecked()

        # 获取当前选中的IP地址（优先使用data，如果是用户输入的文本则直接使用文本）
        current_index = self.host_combo.currentIndex()
        if current_index >= 0 and self.host_combo.itemData(current_index):
            network_config.host = self.host_combo.itemData(current_index)
        else:
            network_config.host = self.host_combo.currentText()

        network_config.port = self.port_field[1].value()
        network_config.auto_reconnect = self.auto_reconnect_field[1].isChecked()
        network_config.reconnect_interval = self.reconnect_interval_field[1].value()

        # 保存更新后的配置
        self.config_manager.network_config = network_config

        logger.info("网络设置已更新")
