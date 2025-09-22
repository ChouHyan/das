"""
关于对话框模块
"""

from pathlib import Path

import markdown
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from utils.app import get_path
from utils.version import get_app_name, get_version


class AboutDialog(QDialog):
    """
    关于对话框
    显示应用名称、版本和版权信息
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于")
        self.setFixedSize(500, 400)
        self.setWindowIcon(QIcon(":/icons/about"))

        # 创建选项卡小部件
        tab_widget = QTabWidget(self)

        # 关于标签页
        about_tab = QWidget()
        self._create_about_tab(about_tab)

        # 更新日志标签页
        changelog_tab = QWidget()
        self._create_changelog_tab(changelog_tab)

        # 添加标签页到选项卡小部件
        tab_widget.addTab(about_tab, "关于")
        tab_widget.addTab(changelog_tab, "更新日志")

        # 主布局
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.addWidget(tab_widget)

        # 确定按钮
        button_layout = QHBoxLayout()
        button_layout.addStretch(1)
        ok_button = QPushButton("确定")
        ok_button.setFixedWidth(100)
        ok_button.clicked.connect(self.accept)
        button_layout.addWidget(ok_button)
        button_layout.addStretch(1)
        main_layout.addLayout(button_layout)

    def _create_about_tab(self, tab):
        """创建关于标签页"""
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)

        # 应用图标
        icon_layout = QHBoxLayout()
        icon_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        app_icon_label = QLabel()
        app_icon = QIcon(":/icons/app")
        pixmap = app_icon.pixmap(QSize(64, 64))
        app_icon_label.setPixmap(pixmap)
        icon_layout.addWidget(app_icon_label)
        layout.addLayout(icon_layout)

        # 应用名称
        app_name_label = QLabel(get_app_name())
        app_name_font = QFont()
        app_name_font.setPointSize(16)
        app_name_font.setBold(True)
        app_name_label.setFont(app_name_font)
        app_name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(app_name_label)

        # 版本信息
        version_label = QLabel(f"版本 {get_version()}")
        version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(version_label)

        # 版权信息
        copyright_label = QLabel("© 2025 苏州南智传感科技有限公司. 保留所有权利。")
        copyright_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(copyright_label)

        # 描述信息
        description_label = QLabel(
            "本软件是南智传感分布式声学传感系统的客户端应用，用于实时数据采集、处理和可视化。"
        )
        description_label.setWordWrap(True)
        description_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(description_label)

        # 添加一些空白
        layout.addStretch(1)

    def _create_changelog_tab(self, tab):
        """创建更新日志标签页"""
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(10, 10, 10, 10)

        # 滚动区域用于显示更新日志
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)

        changelog_widget = QWidget()
        changelog_layout = QVBoxLayout(changelog_widget)

        # 读取CHANGELOG.md文件内容
        changelog_path = Path(get_path("CHANGELOG.md"))

        try:
            if changelog_path.exists():
                # 读取文件内容
                changelog_content = changelog_path.read_text(encoding="utf-8")

                # 使用Python-Markdown库解析Markdown内容
                html_content = markdown.markdown(
                    changelog_content, extensions=["extra", "tables"]
                )

                # 显示解析后的HTML内容
                changelog_label = QLabel()
                changelog_label.setTextFormat(Qt.TextFormat.RichText)
                changelog_label.setOpenExternalLinks(True)
                changelog_label.setWordWrap(True)
                changelog_label.setText(html_content)
                changelog_layout.addWidget(changelog_label)
            else:
                # 文件不存在时显示"记录为空"
                empty_label = QLabel("记录为空")
                empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                changelog_layout.addWidget(empty_label)

        except Exception as e:
            # 处理其他异常情况
            error_label = QLabel(f"读取更新日志时出错: {str(e)}")
            changelog_layout.addWidget(error_label)

        changelog_layout.addStretch(1)
        scroll_area.setWidget(changelog_widget)
        layout.addWidget(scroll_area)
