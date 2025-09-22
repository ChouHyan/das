#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
应用程序主类
负责初始化和管理应用程序实例
"""


from PySide6.QtCore import QFile, QIODevice, Qt, QTextStream, QThreadPool
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from utils.logger import get_logger
from utils.version import get_app_name, get_version

# 获取日志记录器
logger = get_logger(__name__)

threads = QThreadPool.globalInstance().maxThreadCount()
logger.info(f"当前线程池最大线程数: {threads}")


class Application(QApplication):
    """应用程序类"""

    def __init__(self, argv, debug=False):
        """
        初始化应用程序

        参数:
            argv (list): 命令行参数
            debug (bool): 是否为调试模式
        """
        super().__init__(argv)

        # 从version.py获取版本信息
        app_name = get_app_name()
        app_version = get_version()
        logger.info(f"应用程序名称: {app_name}, 版本: {app_version}")

        # 设置应用程序信息
        self.setApplicationName(app_name)
        self.setApplicationDisplayName(app_name)
        self.setApplicationVersion(app_version)
        self.setOrganizationName("南智传感")
        self.setOrganizationDomain("nanzee.com")
        self.setAttribute(Qt.ApplicationAttribute.AA_DontShowIconsInMenus, False)

        # 设置应用图标
        app_icon = QIcon(":/icons/app")
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)

        # 配置主题
        self._setup_theme()

        # 设置高DPI支持
        self.setAttribute(Qt.ApplicationAttribute.AA_UseHighDpiPixmaps)

        # 创建主窗口
        self.main_window = MainWindow()
        self.main_window.show()
        self.main_window.setFocus()

        logger.info("应用程序初始化完成")

        # 调试模式
        self.debug_mode = debug
        if debug:
            logger.debug("调试模式已启用")

    def _setup_theme(self):
        """设置应用主题"""
        file = QFile(":/styles/freecad-light.qss")
        file.open(QIODevice.OpenModeFlag.ReadOnly | QIODevice.OpenModeFlag.Text)
        stream = QTextStream(file)
        self.setStyleSheet(stream.readAll())

    def exec(self):
        """运行应用程序"""
        result = super().exec()

        # 执行清理操作
        self._cleanup()

        return result

    def _cleanup(self):
        """应用退出前的清理操作"""
        # 在这里添加需要的清理代码
        logger.info("应用程序正在退出")
