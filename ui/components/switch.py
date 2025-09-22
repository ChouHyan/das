#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import Property, QPropertyAnimation, QRect, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget


class Switch(QWidget):
    """
    自定义开关控件
    实现一个圆角矩形轨道和圆形滑块的开关控件
    """

    # 定义状态改变信号
    stateChanged = Signal(bool)

    def __init__(self, parent=None, track_height=20, text=""):
        super().__init__(parent)

        # 初始状态为关闭
        self._checked = False

        # 初始化滑块位置
        self._thumb_position = 0.0

        # 开关轨道和滑块的尺寸参数
        self._track_height = track_height

        # 滑块直径略小于轨道高度
        self._thumb_diameter = self._track_height - 4

        # 轨道宽度是高度的2倍
        self._track_width = self._track_height * 2

        # 圆角半径
        self._corner_radius = self._track_height / 2

        # 文本
        self._text = text

        # 颜色设置
        self._track_color = {
            True: QColor(0, 120, 215),  # 开启状态轨道颜色（蓝色）
            False: QColor(190, 190, 190),  # 关闭状态轨道颜色（灰色）
        }

        self._thumb_color = {
            True: QColor(255, 255, 255),  # 开启状态滑块颜色（白色）
            False: QColor(255, 255, 255),  # 关闭状态滑块颜色（白色）
        }

        # 边框颜色
        self._border_color = {
            True: QColor(0, 100, 200),  # 开启状态边框颜色（深蓝色）
            False: QColor(160, 160, 160),  # 关闭状态边框颜色（深灰色）
        }

        # 动画效果
        self._animation = QPropertyAnimation(self, b"thumb_position", self)
        self._animation.setDuration(200)  # 200毫秒

        # 计算控件尺寸，考虑文本长度
        text_width = len(self._text) * (self._track_height * 0.8) if self._text else 0
        padding = self._track_height * 0.5 if self._text else 0

        # 设置控件大小
        self.setFixedSize(
            self._track_width + (text_width + padding if self._text else 0),
            self._track_height + 4,  # 增加一点边距
        )

        # 初始化滑块位置 - 留出边距
        self._thumb_position = 2

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 绘制轨道背景
        track_opacity = 1.0
        track_rect = QRect(
            0,
            (self.height() - self._track_height) // 2,
            self._track_width,
            self._track_height,
        )

        # 绘制轨道边框
        p.setPen(QPen(self._border_color[self._checked], 1))
        p.setBrush(QBrush(self._track_color[self._checked]))
        p.setOpacity(track_opacity)
        p.drawRoundedRect(track_rect, self._corner_radius, self._corner_radius)

        # 绘制圆形滑块
        thumb_brush = QBrush(self._thumb_color[self._checked])
        thumb_pen = QPen(QColor(120, 120, 120), 1)  # 统一的浅灰色边框
        p.setPen(thumb_pen)
        p.setBrush(thumb_brush)
        p.setOpacity(1.0)

        # 计算滑块位置，确保垂直居中
        thumb_y_pos = (self.height() - self._thumb_diameter) // 2

        # 绘制圆形滑块
        p.drawEllipse(
            self._thumb_position,
            thumb_y_pos,
            self._thumb_diameter,
            self._thumb_diameter,
        )

        # 绘制文本
        if self._text:
            p.setPen(QColor(50, 50, 50))
            # 设置字体
            font = QFont()
            font.setPointSize(9)
            p.setFont(font)

            # 文本位置计算，确保垂直居中
            text_y = self.height() // 2 + p.fontMetrics().height() // 3
            p.drawText(
                self._track_width + self._track_height * 0.5,  # 文本与开关之间留出间距
                text_y,
                self._text,
            )

    def mousePressEvent(self, event):
        self.setChecked(not self._checked)
        event.accept()

    @Property(float)
    def thumb_position(self):
        return self._thumb_position

    @thumb_position.setter
    def thumb_position(self, pos):
        self._thumb_position = pos
        self.update()

    def setChecked(self, checked):
        """设置开关状态"""
        if self._checked != checked:
            self._checked = checked

            # 计算动画位置
            margin = 2
            start_pos = margin
            end_pos = self._track_width - self._thumb_diameter - margin

            # 设置动画
            if checked:
                self._animation.setStartValue(start_pos)
                self._animation.setEndValue(end_pos)
            else:
                self._animation.setStartValue(end_pos)
                self._animation.setEndValue(start_pos)

            self._animation.start()
            self.stateChanged.emit(self._checked)
            self.update()

    def isChecked(self):
        return self._checked

    def sizeHint(self):
        # 计算合适的控件尺寸
        text_width = len(self._text) * (self._track_height * 0.8) if self._text else 0
        padding = self._track_height * 0.5 if self._text else 0

        return QSize(
            self._track_width + (text_width + padding if self._text else 0),
            self._track_height + 4,
        )


if __name__ == "__main__":
    # 测试代码
    import sys

    app = QApplication(sys.argv)
    switch = Switch(None, text="测试开关")
    switch.show()
    sys.exit(app.exec())
