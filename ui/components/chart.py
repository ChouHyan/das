from typing import Tuple

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QMutex, QMutexLocker, QThread, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QVBoxLayout, QWidget


class BarChart(QWidget):
    """柱状图"""

    def __init__(
        self,
        parent=None,
        x_label: str | Tuple[str, str] = "点位",
        y_label: str | Tuple[str, str] = "幅值",
    ):
        super().__init__(parent)

        self.x_label = x_label
        self.y_label = y_label

        self._initialize_ui()

    def _initialize_ui(self):
        """初始化界面组件"""
        self.plot_widget = pg.PlotWidget()

        # 设置坐标轴标签、单位
        if isinstance(self.x_label, tuple):
            x_label, x_unit = self.x_label
            self.plot_widget.setLabel("bottom", f"{x_label} ({x_unit})")
        else:
            self.plot_widget.setLabel("bottom", self.x_label)
        if isinstance(self.y_label, tuple):
            y_label, y_unit = self.y_label
            self.plot_widget.setLabel("left", f"{y_label} ({y_unit})")
        else:
            self.plot_widget.setLabel("left", self.y_label)

        # 设置坐标轴网格
        self.plot_widget.showGrid(x=True, y=True, alpha=0.5)

        # 设置柱状图
        self.bar_chart = pg.BarGraphItem(x=[], height=[], width=0.8, brush="b")
        self.plot_widget.addItem(self.bar_chart)

        # 设置布局
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 10, 0, 0)
        layout.addWidget(self.plot_widget)
        self.setLayout(layout)

    def set_y_range(self, min_y: float, max_y: float):
        """设置y轴的显示范围

        参数:
            min_y: y轴最小值
            max_y: y轴最大值
        """
        self.plot_widget.setYRange(min_y, max_y)

    def update_data(self, data: np.ndarray | Tuple[np.ndarray, np.ndarray]):
        """更新数据"""
        if isinstance(data, np.ndarray):
            self.bar_chart.setOpts(x=np.arange(len(data)), height=data)
        elif isinstance(data, tuple):
            self.bar_chart.setOpts(x=data[0], height=data[1])


class LineChart(QWidget):
    """折线图"""

    def __init__(
        self,
        parent=None,
        x_label: str | Tuple[str, str] = "时间",
        y_label: str | Tuple[str, str] = "振幅",
        pen=pg.mkPen(color="b", width=2),
    ):
        super().__init__(parent)

        self.x_label = x_label
        self.y_label = y_label
        self.pen = pen
        self.auto_range = True  # 默认启用自动范围
        self.y_range = (0, 1)  # 默认Y轴范围

        self._initialize_ui()

    def _initialize_ui(self):
        """初始化界面组件"""
        self.plot_widget = pg.PlotWidget()

        # 设置坐标轴标签、单位
        if isinstance(self.x_label, tuple):
            x_label, x_unit = self.x_label
            self.plot_widget.setLabel("bottom", f"{x_label} ({x_unit})")
        else:
            self.plot_widget.setLabel("bottom", self.x_label)
        if isinstance(self.y_label, tuple):
            y_label, y_unit = self.y_label
            self.plot_widget.setLabel("left", f"{y_label} ({y_unit})")
        else:
            self.plot_widget.setLabel("left", self.y_label)

        # 设置坐标轴网格
        self.plot_widget.showGrid(x=True, y=True, alpha=0.5)

        # 设置曲线
        self.curve = self.plot_widget.plot(pen=self.pen)

        # 设置布局
        self.layout = QVBoxLayout()
        self.layout.setContentsMargins(0, 10, 0, 0)
        self.layout.addWidget(self.plot_widget)
        self.setLayout(self.layout)

    def set_y_range(self, min_y: float, max_y: float):
        """设置y轴的显示范围

        参数:
            min_y: y轴最小值
            max_y: y轴最大值
        """
        self.plot_widget.setYRange(min_y, max_y)

    def set_config(self, y_range: Tuple[float, float] = None, auto_range: bool = None):
        """设置图表配置

        参数:
            y_range: Y轴范围 (min, max)
            auto_range: 是否启用自动范围
        """
        if y_range is not None:
            self.y_range = y_range

        if auto_range is not None:
            self.auto_range = auto_range

        # 应用范围设置
        if not self.auto_range:
            # 禁用自动范围并设置固定范围
            self.plot_widget.disableAutoRange(axis="y")
            self.plot_widget.setYRange(*self.y_range)
        else:
            # 启用自动范围
            self.plot_widget.enableAutoRange(axis="y")

    def update_data(self, data: np.ndarray | Tuple[np.ndarray]):
        """更新数据"""
        if isinstance(data, np.ndarray):
            self.curve.setData(data)
        elif isinstance(data, tuple):
            self.curve.setData(data[0], data[1])


class RenderThread(QThread):
    update_signal = Signal(np.ndarray, float)  # 数据，起始时间

    def __init__(self):
        super().__init__()
        self.data_queue = []
        self.mutex = QMutex()
        self.active = True

    def push_data(self, data: np.ndarray, timestamp):
        with QMutexLocker(self.mutex):
            self.data_queue.append((data, timestamp))

    def stop(self):
        self.active = False
        self.wait()

    def run(self):
        while self.active:
            if len(self.data_queue) > 0:
                with QMutexLocker(self.mutex):
                    data, timestamp = self.data_queue.pop(0)
                self.update_signal.emit(data, timestamp)
            # 控制刷新率，避免过度渲染
            self.msleep(20)  # 从10ms调整到20ms，降低渲染频率以减少CPU占用


class WaveformChart(QWidget):
    def __init__(
        self,
        parent=None,
        x_label: str | Tuple[str, str] = "时间",
        y_label: str | Tuple[str, str] = "振幅",
    ):
        super().__init__(parent)

        # 初始化配置
        self.fs = 1000  # 采样率
        self.window_t = 5  # 显示窗口时长(秒)
        self.y_range = (-1, 1)
        self.auto_range = True
        self.x_label = x_label
        self.y_label = y_label

        # 初始化缓冲区
        self._init_buffers()

        # 创建渲染线程
        self.render_thread = RenderThread()
        self.render_thread.update_signal.connect(self._on_render_update)
        self.render_thread.start()

        # 初始化UI
        self._init_ui()

    def _init_ui(self):
        """初始化界面组件"""
        self.plot_widget = pg.PlotWidget()

        if isinstance(self.x_label, tuple):
            x_label, x_unit = self.x_label
            self.plot_widget.setLabel("bottom", x_label, units=x_unit)
        else:
            self.plot_widget.setLabel("bottom", self.x_label)

        if isinstance(self.y_label, tuple):
            y_label, y_unit = self.y_label
            self.plot_widget.setLabel("left", y_label, units=y_unit)
        else:
            self.plot_widget.setLabel("left", self.y_label)

        # 设置曲线
        pen = pg.mkPen(color="b", width=1)
        self.curve = self.plot_widget.plot(pen=pen)

        # 设置显示范围
        if not self.auto_range:
            self.plot_widget.setYRange(*self.y_range)
        self.plot_widget.setXRange(0, self.window_t)
        self.plot_widget.showGrid(x=True, y=True, alpha=0.5)

        # 设置布局
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.addWidget(self.plot_widget)
        self.setLayout(self.layout)

    def _init_buffers(self):
        """初始化缓冲区"""
        # 缓冲区大小设为采样率*窗口时长，确保能容纳一个完整窗口的数据
        self.buffer_size = int(self.fs * self.window_t)
        # 数据缓冲区
        self.data_buffer = np.zeros(self.buffer_size)
        # 时间轴数组，从右向左流动，所以时间是从大到小
        self.time_axis = np.linspace(self.window_t, 0, self.buffer_size)
        # 已接收的样本总数
        self.total_samples = 0  # 整数类型

    def set_config(
        self,
        fs: int = None,
        window_t: float = None,
        y_range: Tuple[float, float] = None,
        auto_range: bool = None,
    ):
        """更新配置"""
        need_reinit = False

        if fs is not None:
            self.fs = fs
            need_reinit = True

        if window_t is not None:
            self.window_t = window_t
            need_reinit = True

        if y_range is not None:
            self.y_range = y_range

        if auto_range is not None:
            self.auto_range = auto_range

        # 如果关键参数变化，需要重新初始化缓冲区
        if need_reinit:
            self._init_buffers()

        # 更新显示范围
        self.plot_widget.setXRange(0, self.window_t)

        if not self.auto_range:
            # 禁用自动范围并设置固定范围
            self.plot_widget.disableAutoRange(axis="y")
            self.plot_widget.setYRange(*self.y_range)
        else:
            # 启用自动范围
            self.plot_widget.enableAutoRange(axis="y")

    def set_data(self, new_data: np.ndarray):
        """线程安全的数据入口"""
        self.render_thread.push_data(new_data, int(self.total_samples))

    def _on_render_update(self, data, total_samples_before):
        """在主线程执行渲染更新"""
        # 确保数据为numpy数组
        data = np.asarray(data)
        n = len(data)

        # 更新已接收的样本总数
        self.total_samples = total_samples_before + n

        # 计算需要保留的数据量
        keep_samples = min(self.buffer_size, self.total_samples)

        if n >= self.buffer_size:
            # 如果新数据量大于等于缓冲区大小，直接使用最后的buffer_size个样本
            self.data_buffer = data[-self.buffer_size :]
        else:
            # 如果新数据量小于缓冲区大小
            # 将当前缓冲区数据向左移动n个位置
            self.data_buffer[:-n] = self.data_buffer[n:]
            # 将新数据添加到缓冲区末尾
            self.data_buffer[-n:] = data

        # 更新曲线，反转时间轴使数据从右往左流动
        # 如果总样本数小于缓冲区大小，只显示有效数据部分
        if self.total_samples < self.buffer_size:
            valid_samples = int(self.total_samples)  # 确保是整数类型
            # 只显示缓冲区后面的有效数据
            self.curve.setData(
                self.time_axis[-valid_samples:], self.data_buffer[-valid_samples:]
            )
        else:
            # 数据已填满缓冲区，显示全部数据
            self.curve.setData(self.time_axis, self.data_buffer)

    def closeEvent(self, event):
        """安全关闭线程"""
        self.render_thread.stop()
        super().closeEvent(event)


class HeatMapChart(QWidget):
    """热力图"""

    def __init__(
        self,
        x_label: str | Tuple[str, str] = "X轴",
        y_label: str | Tuple[str, str] = "Y轴",
        z_label: str = "值",
        parent=None,
        show_colorbar: bool = True,
    ):
        super().__init__(parent)

        self.x_label = x_label
        self.y_label = y_label
        self.z_label = z_label
        self.show_colorbar = show_colorbar

        # 创建PyQtGraph图形布局窗口
        self.graphics_layout = pg.GraphicsLayoutWidget()
        self.graphics_layout.setRenderHints(
            QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
        )
        self.graphics_layout.setContentsMargins(0, 0, 0, 0)

        # 添加绘图区域
        self.plot_item = self.graphics_layout.addPlot()
        self.plot_item.setContentsMargins(0, 0, 0, 0)

        # 创建热力图项
        self.image_item = pg.ImageItem()
        self.image_item.setOpts(
            axisOrder="row-major",
            compositionMode=QPainter.CompositionMode.CompositionMode_SourceOver,
        )
        self.plot_item.addItem(self.image_item)

        # 创建颜色映射
        self.colormap = pg.colormap.get("viridis")
        self.image_item.setColorMap(self.colormap)

        # 创建颜色条
        self.colorbar = None
        if self.show_colorbar:
            self.colorbar = pg.ColorBarItem(
                colorMap=self.colormap,
                label=self.z_label,
                interactive=False,
                orientation="vertical",
            )
            self.colorbar.setImageItem(self.image_item)
            self.colorbar.setContentsMargins(0, 0, 0, 0)
            self.graphics_layout.addItem(self.colorbar)

        # 添加到布局
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.graphics_layout)
        self.setLayout(layout)

        # 设置默认轴标签
        if isinstance(self.x_label, tuple):
            x_label, x_unit = self.x_label
            self.plot_item.setLabel("bottom", x_label, units=x_unit)
        else:
            self.plot_item.setLabel("bottom", self.x_label)

        if isinstance(self.y_label, tuple):
            y_label, y_unit = self.y_label
            self.plot_item.setLabel("left", y_label, units=y_unit)
        else:
            self.plot_item.setLabel("left", self.y_label)

    def update_data(self, data, x_values=None, y_values=None, levels=None):
        """更新热力图数据

        Args:
            data: 二维数组，表示热力图数据
            x_values: x轴的值，如果提供，将用于设置x轴刻度
            y_values: y轴的值，如果提供，将用于设置y轴刻度
            levels: 元组 (min, max)，颜色映射的最小值和最大值
        """
        # 确保数据是numpy数组
        data = np.array(data)

        # 获取数据尺寸
        height, width = data.shape

        # 设置图像数据
        if levels:
            self.image_item.setLevels(levels)
            self.image_item.setImage(data, autoLevels=False)
            if self.colorbar:
                self.colorbar.setLevels(levels)
        else:
            self.image_item.setImage(data, autoLevels=True)

        # 设置坐标轴范围
        self.plot_item.setRange(xRange=(0, width), yRange=(0, height), padding=0)

        n_label = 10
        # 如果提供了x轴值，设置x轴刻度
        if x_values is not None:
            x_ticks = []
            x_step = max(1, len(x_values) // n_label)  # 最多显示10个刻度

            for i in range(0, len(x_values), x_step):
                x_ticks.append((i, str(x_values[i])))

            self.plot_item.getAxis("bottom").setTicks([x_ticks])

        # 如果提供了y轴值，设置y轴刻度
        if y_values is not None:
            y_ticks = []
            y_step = max(1, len(y_values) // n_label)  # 最多显示10个刻度

            for i in range(0, len(y_values), y_step):
                y_ticks.append((i, str(y_values[i])))

            self.plot_item.getAxis("left").setTicks([y_ticks])

    def set_colorbar_visible(self, visible: bool):
        """设置颜色条是否可见

        Args:
            visible: 是否显示颜色条
        """
        self.show_colorbar = visible
        if visible and self.colorbar is None:
            # 如果需要显示但颜色条不存在，则创建
            self.colorbar = pg.ColorBarItem(
                colorMap=self.colormap,
                label=self.z_label,
                interactive=False,
                orientation="vertical",
            )
            self.colorbar.setImageItem(self.image_item)
            self.colorbar.setContentsMargins(0, 0, 0, 0)
            self.graphics_layout.addItem(self.colorbar)
        elif not visible and self.colorbar is not None:
            # 如果不需要显示但颜色条存在，则移除
            self.graphics_layout.removeItem(self.colorbar)
            self.colorbar = None
