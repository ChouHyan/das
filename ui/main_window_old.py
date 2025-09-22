from datetime import datetime
from typing import List, Optional, Tuple

import numpy as np
import psutil
from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, Slot
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import ConfigManager, ConfigType
from core.device_manager import DeviceInitStatus, DeviceManager, DeviceWorkStatus
from core.worker.audio_worker import AudioWorker
from core.worker.data_process_worker import DataProcessWorker
from core.worker.network_worker import NetworkWorker
from core.worker.storage_worker import StorageWorker
from ui.components.chart import BarChart, HeatMapChart, LineChart, WaveformChart
from ui.dialogs.about_dialog import AboutDialog
from ui.dialogs.collect_setting_dialog import CollectSettingDialog
from ui.dialogs.network_setting_dialog import NetworkSettingDialog
from ui.dialogs.plot_setting_dialog import PlotSettingDialog
from ui.dialogs.store_setting_dialog import StoreSettingDialog
from utils.data import PeaksResult
from utils.logger import get_logger
from utils.version import get_app_name, get_version

logger = get_logger(__name__)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self._setup_state()
        self._setup_timer()

        # 初始化线程池
        self.thread_pool = QThreadPool().globalInstance()

        self._setup_basic()

        self._setup_action()
        self._setup_ui()
        self._setup_ui_state()

    def _setup_state(self):
        self.audio_on = False
        self.collect_on = False
        self.collect_start_time = None  # 添加采集开始时间记录

        self.peaks_result: Optional[PeaksResult] = None
        # 加载已有寻峰结果
        if PeaksResult.init():
            self.peaks_result = PeaksResult.init()
        self.where: Optional[int] = None

        # 初始化工作线程
        self.audio_worker: Optional[AudioWorker] = None
        self.storage_worker: Optional[StorageWorker] = None
        self.data_process_worker: Optional[DataProcessWorker] = None
        self.network_worker: Optional[NetworkWorker] = None

        # 初始化设备管理器
        self.device_manager: Optional[DeviceManager] = None
        # 初始化配置管理器
        self.config_manager: Optional[ConfigManager] = None

    def _setup_timer(self):
        self.timers = []

        self.system_monitor_timer = QTimer(self)
        self.system_monitor_timer.timeout.connect(self.update_system_status)
        self.system_monitor_timer.setInterval(2000)
        self.timers.append(self.system_monitor_timer)

        for timer in self.timers:
            timer.start()

    def _setup_ui_state(self):
        try:
            if not self.peaks_result:
                self.start_action.setEnabled(False)
                self.status_bar.showMessage("未找到寻峰结果，请先进行寻峰")
            else:
                # 确保下拉列表个数
                peak_count = len(self.peaks_result.peak_indices)
                display_count = peak_count - 1

                # 默认选择第一个点
                self.where = 0 if display_count > 0 else 0

                self.where_combo_box.clear()
                # 添加从1开始的索引到下拉框，比peak_indices少一个
                self.where_combo_box.addItems([f"{i+1}" for i in range(display_count)])

                # 确保索引不会越界
                if display_count > 0:
                    self.where_combo_box.setCurrentIndex(self.where)

                self.status_bar.showMessage("已找到寻峰结果，可以开始采集")
        except Exception as e:
            logger.error(f"初始化UI状态时发生错误: {str(e)}")
            self.status_bar.showMessage(f"初始化UI状态出错: {str(e)}")

    def _setup_basic(self):
        if not self.config_manager:
            self.config_manager = ConfigManager()
        self.config_manager.config_changed.disconnect()
        self.config_manager.config_changed.connect(self._on_config_changed)

        if not self.device_manager:
            self.device_manager = DeviceManager()
        self.device_manager.work_status_changed.disconnect()
        self.device_manager.work_status_changed.connect(
            self._on_device_work_status_changed
        )
        self.device_manager.init_status_changed.disconnect()
        self.device_manager.init_status_changed.connect(
            self._on_device_init_status_changed
        )
        self.device_manager.set_data_callback(self._on_data_received)

    def _init_workers(self):
        """统一初始化所有工作线程"""
        # 初始化音频工作线程
        if not self.audio_worker:
            self.audio_worker = AudioWorker()
            self.audio_worker.error_occurred.connect(self._on_audio_error)
            self.audio_worker.latency_updated.connect(self._on_audio_latency)

        # 初始化数据处理线程
        if not self.data_process_worker:
            self.data_process_worker = DataProcessWorker()
            self.data_process_worker.amplitude_data_ready.connect(
                self._on_amplitude_data_ready
            )
            self.data_process_worker.waterfall_data_ready.connect(
                self._on_waterfall_data_ready
            )
            self.data_process_worker.spectrum_data_ready.connect(
                self._on_spectrum_data_ready
            )
            self.data_process_worker.waveform_data_ready.connect(
                self._on_waveform_data_ready
            )
            self.data_process_worker.single_spectrum_data_ready.connect(
                self._on_single_spectrum_data_ready
            )
            self.data_process_worker.phase_data_ready.connect(self._on_phase_data_ready)

        # 初始化存储线程
        if not self.storage_worker:
            self.storage_worker = StorageWorker()
            self.storage_worker.save_started.connect(self._on_save_started)
            self.storage_worker.save_completed.connect(self._on_save_completed)
            self.storage_worker.save_error.connect(self._on_save_error)

        # 初始化网络工作线程
        if not self.network_worker:
            self.network_worker = NetworkWorker()
            self.network_worker.server_started.connect(self._on_server_started)
            self.network_worker.server_error.connect(self._on_server_error)
            self.network_worker.client_connected.connect(self._on_client_connected)
            self.network_worker.client_disconnected.connect(
                self._on_client_disconnected
            )

    def _start_workers(self, worker_types=None):
        """统一启动指定类型的工作线程"""
        collect_config = self.config_manager.collect_config
        signal_config = self.config_manager.signal_config
        store_config = self.config_manager.store_config
        plot_config = self.config_manager.plot_config

        # 确保工作线程已初始化
        self._init_workers()

        # 根据指定类型启动对应线程
        if worker_types is None or "audio" in worker_types:
            if not self.audio_worker.isRunning():
                self.audio_worker.samplerate = collect_config.scan_rate
                self.audio_worker.start()
                logger.info("音频线程启动成功")

        if worker_types is None or "data_process" in worker_types:
            if not self.data_process_worker.isRunning():
                self.data_process_worker.set_config(
                    collect_config,
                    signal_config,
                    plot_config=plot_config,
                    where=self.where,
                )
                self.data_process_worker.start()
                logger.info("数据处理线程启动成功")

        if worker_types is None or "storage" in worker_types:
            if not self.storage_worker.isRunning():
                self.storage_worker.set_config(collect_config, store_config)
                self.storage_worker.start()
                logger.info("存储线程启动成功")

        if worker_types is None or "network" in worker_types:
            if not self.network_worker.isRunning():
                network_config = self.config_manager.network_config
                self.network_worker.set_config(
                    collect_config, network_config, store_config
                )
                self.network_worker.start()
                logger.info("网络线程启动成功")

    def stop_workers(self, worker_types=None):
        """统一停止指定类型的工作线程

        参数:
            worker_types: 字符串列表，可包含 'audio', 'data_process', 'storage', 'event', 'network'
                          如果为None，则停止所有线程
        """
        try:
            # 停止数据处理线程
            if (
                worker_types is None or "data_process" in worker_types
            ) and self.data_process_worker:
                self.data_process_worker.stop()
                if self.data_process_worker.isRunning():
                    self.data_process_worker.wait()
                    logger.info("数据处理线程已停止")

            # 停止存储线程
            if (
                worker_types is None or "storage" in worker_types
            ) and self.storage_worker:
                self.storage_worker.stop()
                if self.storage_worker.isRunning():
                    self.storage_worker.wait()
                    logger.info("存储线程已停止")

            # 停止音频工作线程
            if (worker_types is None or "audio" in worker_types) and self.audio_worker:
                self.audio_worker.stop_playback()
                if self.audio_worker.isRunning():
                    self.audio_worker.wait()
                    logger.info("音频线程已停止")

            # 停止网络线程
            if (
                worker_types is None or "network" in worker_types
            ) and self.network_worker:
                self.network_worker.stop()
                if self.network_worker.isRunning():
                    self.network_worker.wait()
                    logger.info("网络线程已停止")

        except Exception as e:
            logger.error(f"停止工作线程时发生错误: {str(e)}")

    def _on_amplitude_data_ready(self, data: np.ndarray):
        # 更新幅值图
        self.update_amplitude_chart(data)

    def _on_phase_data_ready(
        self, phase_unmodified: np.ndarray, phase_unwrap: np.ndarray
    ):
        storage_config = self.config_manager.store_config
        if storage_config.enabled and self.storage_worker.isRunning():
            self.storage_worker.set_data(phase_unwrap, self.peaks_result)

        # 添加网络传输功能 - 更新服务器数据
        network_config = self.config_manager.network_config
        if network_config.enabled and self.network_worker.isRunning():
            self.network_worker.set_data(phase_unwrap, self.peaks_result)

    def update_amplitude_chart(self, data: np.ndarray):
        if self.stacked_widget.currentIndex() == 0:
            plot_config = self.config_manager.plot_config
            self.amplitude_chart.set_y_range(0, plot_config.ste_max)
            self.amplitude_chart.update_data(data)

    def _on_waterfall_data_ready(self, data: np.ndarray):
        # 更新短时能量瀑布图
        self.update_ste_waterfall_chart(data)

    def update_ste_waterfall_chart(self, data: np.ndarray):
        if self.stacked_widget.currentIndex() == 0:
            plot_config = self.config_manager.plot_config
            self.energy_waterfall_chart.update_data(
                data, levels=(0, plot_config.ste_max)
            )

    def _on_spectrum_data_ready(self, data: Tuple[np.ndarray, np.ndarray, np.ndarray]):
        # 更新频谱瀑布图
        self.update_spectrum_waterfall_chart(data)

    def update_spectrum_waterfall_chart(
        self, data: Tuple[np.ndarray, np.ndarray, np.ndarray]
    ):
        if (
            self.stacked_widget.currentIndex() == 0
            and self.waterfall_tabs.currentIndex() == 1
        ):
            plot_config = self.config_manager.plot_config
            _, y, z = data
            y_values = np.round(y[0], decimals=1)
            self.spectrum_waterfall_chart.update_data(
                z, y_values=y_values, levels=(0, plot_config.spectrum_max)
            )

    def _on_waveform_data_ready(self, data: np.ndarray):
        # 播放音频
        if self.audio_on:
            self.audio_worker.update_data(data)
        # 更新单点波形图
        self.update_waveform_chart(data)

    def update_waveform_chart(self, data: np.ndarray):
        if self.stacked_widget.currentIndex() == 1:
            self.waveform_chart.set_data(data)

    def _on_single_spectrum_data_ready(self, data: Tuple[np.ndarray, np.ndarray]):
        # 更新单点频谱图
        self.update_single_spectrum_chart(data)

    def update_single_spectrum_chart(self, data: Tuple[np.ndarray, np.ndarray]):
        if self.stacked_widget.currentIndex() == 1:
            self.spectrum_chart.update_data(data)

    def _on_save_started(self):
        self.status_bar.showMessage("开始保存数据")

    def _on_save_completed(self, file_path: str):
        self.status_bar.showMessage(f"保存数据完成: {file_path}")

    def _on_save_error(self, error: str):
        self.status_bar.showMessage(f"保存数据失败: {error}")

    def stop_timers(self):
        """停止所有定时器"""
        for timer in self.timers:
            timer.stop()
        self.timers.clear()

    def _setup_action(self):
        self.close_action = QAction("关闭", self)
        self.close_action.setToolTip("关闭")
        self.close_action.setStatusTip("关闭")
        self.close_action.setShortcut(QKeySequence.StandardKey.Quit)
        self.close_action.setIcon(QIcon(":/icons/close"))
        self.close_action.triggered.connect(self.on_click_close)

        self.start_action = QAction("开始采集", self)
        self.start_action.setToolTip("开始采集")
        self.start_action.setStatusTip("开始采集")
        self.start_action.setShortcut(QKeySequence("F5"))
        self.start_action.setIcon(QIcon(":/icons/start"))
        self.start_action.triggered.connect(self.on_click_start)

        self.stop_action = QAction("停止采集", self)
        self.stop_action.setEnabled(False)
        self.stop_action.setToolTip("停止采集")
        self.stop_action.setStatusTip("停止采集")
        self.stop_action.setShortcut(QKeySequence("F6"))
        self.stop_action.setIcon(QIcon(":/icons/stop"))
        self.stop_action.triggered.connect(self.on_click_stop)

        self.collect_setting_action = QAction("采集设置", self)
        self.collect_setting_action.setToolTip("采集设置")
        self.collect_setting_action.setStatusTip("采集设置")
        self.collect_setting_action.setShortcut(QKeySequence("Ctrl+;"))
        self.collect_setting_action.setIcon(QIcon(":/icons/setting"))
        self.collect_setting_action.triggered.connect(self.on_click_collect_setting)

        self.plot_setting_action = QAction("绘图设置", self)
        self.plot_setting_action.setToolTip("绘图设置")
        self.plot_setting_action.setStatusTip("绘图设置")
        self.plot_setting_action.setIcon(QIcon(":/icons/plot-setting"))
        self.plot_setting_action.triggered.connect(self.on_click_plot_setting)

        self.store_setting_action = QAction("保存设置", self)
        self.store_setting_action.setToolTip("保存设置")
        self.store_setting_action.setStatusTip("保存设置")
        self.store_setting_action.setIcon(QIcon(":/icons/save-setting"))
        self.store_setting_action.triggered.connect(self.on_click_store_setting)

        self.multi_view_action = QAction("多点视图", self)
        self.multi_view_action.setToolTip("多点视图")
        self.multi_view_action.setStatusTip("多点视图")
        self.multi_view_action.setShortcut(QKeySequence("Ctrl+2"))
        self.multi_view_action.setIcon(QIcon(":/icons/multi-view"))
        self.multi_view_action.triggered.connect(self.on_click_multi_view)

        self.single_view_action = QAction("单点视图", self)
        self.single_view_action.setToolTip("单点视图")
        self.single_view_action.setStatusTip("单点视图")
        self.single_view_action.setShortcut(QKeySequence("Ctrl+1"))
        self.single_view_action.setIcon(QIcon(":/icons/single-view"))
        self.single_view_action.triggered.connect(self.on_click_single_view)

        self.audio_toggle_action = QAction("声音播放已关闭", self)
        self.audio_toggle_action.setCheckable(True)
        self.audio_toggle_action.setToolTip("切换声音播放状态")
        self.audio_toggle_action.setStatusTip("切换声音播放状态")
        self.audio_toggle_action.setIcon(QIcon(":/icons/audio-off"))
        self.audio_toggle_action.triggered.connect(self.on_click_audio_toggle)

        self.about_action = QAction("关于", self)
        self.about_action.setToolTip("关于")
        self.about_action.setStatusTip("关于")
        self.about_action.setIcon(QIcon(":/icons/about"))
        self.about_action.triggered.connect(self.on_click_about)

        self.system_action = QAction("系统信息", self)
        self.system_action.setToolTip("系统信息")
        self.system_action.setStatusTip("系统信息")
        self.system_action.setIcon(QIcon(":/icons/system"))
        self.system_action.triggered.connect(self.on_click_system)

        self.help_action = QAction("帮助", self)
        self.help_action.setToolTip("帮助")
        self.help_action.setStatusTip("帮助")
        self.help_action.setIcon(QIcon(":/icons/help"))
        self.help_action.triggered.connect(self.on_click_help)

        self.network_setting_action = QAction("网络设置", self)
        self.network_setting_action.setToolTip("网络设置")
        self.network_setting_action.setStatusTip("网络设置")
        self.network_setting_action.setIcon(QIcon(":/icons/network-setting"))
        self.network_setting_action.triggered.connect(self.on_click_network_setting)

    @Slot()
    def on_click_close(self):
        self.stop_workers()
        self.close()

    @Slot()
    def on_click_start(self):
        if not self.device_manager.device_work_status == DeviceWorkStatus.OPENED:
            QMessageBox.warning(self, "设备未打开", "请先打开设备")
            return

        collect_config = self.config_manager.collect_config

        if not self.device_manager.set_config(
            {
                "scan_rate": collect_config.scan_rate,
                "point_num_per_scan": collect_config.point_num_per_scan,
                "pulse_width": collect_config.pulse_width,
            }
        ):
            QMessageBox.warning(self, "设备初始化失败", "请检查设备设置")
            return
        logger.info(f"设备配置成功")

        if not self.device_manager.initialize():
            QMessageBox.warning(self, "设备初始化失败", "请检查设备设置")
            return
        logger.info(f"设备初始化成功")

        self._setup_basic()

        # 启动数据处理和存储线程
        self._start_workers()

        if self.device_manager.start_acquisition():
            self.collect_on = True
            self.collect_start_time = datetime.now()  # 记录采集开始时间
            self.start_action.setEnabled(False)
            self.stop_action.setEnabled(True)
            self.collect_setting_action.setEnabled(False)
            logger.info(f"设备启动成功")
        else:
            QMessageBox.warning(self, "设备启动失败", "请检查设备设置")

    @Slot()
    def on_click_stop(self):
        self.collect_on = False
        self.collect_start_time = None  # 重置采集开始时间
        self.start_action.setEnabled(True)
        self.stop_action.setEnabled(False)
        self.collect_setting_action.setEnabled(True)

        if self.device_manager.stop_acquisition():
            logger.info("设备停止采集")
        else:
            logger.error("设备停止采集失败")

        self.stop_workers()

    @Slot()
    def on_click_collect_setting(self):
        dialog = CollectSettingDialog()
        dialog.on_peaks_confirmed.connect(self._on_peaks_confirmed)
        dialog.exec()

    @Slot(PeaksResult)
    def _on_peaks_confirmed(self, peaks_result: PeaksResult):
        self.peaks_result = peaks_result
        self.start_action.setEnabled(True)

        # 确保下拉列表个数
        peak_count = len(self.peaks_result.peak_indices)
        display_count = peak_count - 1

        # 默认选择最后一个显示的点（比实际少一个）
        self.where = min(display_count - 1, peak_count - 1)

        logger.info(
            f"单点索引: {self.where}, 对应位置: {self.peaks_result.peak_indices[self.where]}"
        )

        self.where_combo_box.clear()
        # 添加从1开始的索引到下拉框，比peak_indices少一个
        self.where_combo_box.addItems([f"{i+1}" for i in range(display_count)])

        # 确保索引不会越界
        if display_count > 0:
            self.where_combo_box.setCurrentIndex(min(self.where, display_count - 1))

    @Slot()
    def on_click_plot_setting(self):
        dialog = PlotSettingDialog()
        dialog.exec()

    @Slot()
    def on_click_store_setting(self):
        dialog = StoreSettingDialog()
        dialog.exec()

    @Slot()
    def on_click_multi_view(self):
        self.stacked_widget.setCurrentWidget(self.multi_view_page)

    @Slot()
    def on_click_single_view(self):
        self.stacked_widget.setCurrentWidget(self.single_view_page)

    @Slot()
    def on_click_audio_toggle(self):
        self.audio_on = not self.audio_on
        if self.audio_on:
            # 启动音频线程
            self._start_workers(["audio"])
        else:
            # 停止音频线程
            self.stop_workers(["audio"])
        self.audio_toggle_action.setChecked(self.audio_on)
        self.audio_toggle_action.setIcon(
            QIcon(":/icons/audio-on") if self.audio_on else QIcon(":/icons/audio-off")
        )
        self.audio_toggle_action.setText(
            "声音播放已开启" if self.audio_on else "声音播放已关闭"
        )

    @Slot()
    def on_click_about(self):
        about_dialog = AboutDialog(self)
        about_dialog.exec()

    @Slot()
    def on_click_system(self):
        pass

    @Slot()
    def on_click_help(self):
        pass

    @Slot()
    def on_click_network_setting(self):
        dialog = NetworkSettingDialog(self)
        dialog.exec()

    def _setup_ui(self):
        self.setWindowTitle(f"{get_app_name()} v{get_version()}")
        self.setWindowIcon(QIcon(":/icons/app"))
        self.resize(1000, 600)
        self.setMinimumSize(QSize(1000, 600))

        # 创建菜单栏
        self.menu_bar = self.menuBar()
        file_menu = self.menu_bar.addMenu("文件")
        file_menu.addAction(self.close_action)

        operate_menu = self.menu_bar.addMenu("操作")
        operate_menu.addAction(self.start_action)
        operate_menu.addAction(self.stop_action)

        setting_menu = self.menu_bar.addMenu("设置")
        setting_menu.addAction(self.collect_setting_action)
        setting_menu.addAction(self.plot_setting_action)
        setting_menu.addAction(self.store_setting_action)
        setting_menu.addAction(self.network_setting_action)

        view_menu = self.menu_bar.addMenu("视图")
        view_menu.addAction(self.multi_view_action)
        view_menu.addAction(self.single_view_action)

        help_menu = self.menu_bar.addMenu("帮助")
        help_menu.addAction(self.about_action)
        help_menu.addAction(self.system_action)
        help_menu.addAction(self.help_action)

        # 创建顶部工具栏
        self.toolbar = QToolBar()
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(True)
        self.toolbar.setIconSize(QSize(16, 16))
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(self.toolbar)
        self.toolbar.addAction(self.start_action)
        self.toolbar.addAction(self.stop_action)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.collect_setting_action)
        self.toolbar.addAction(self.plot_setting_action)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.audio_toggle_action)

        # 创建状态栏
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.setSizeGripEnabled(False)

        self.cpu_usage_label = QLabel("CPU: 0%")
        self.memory_usage_label = QLabel("内存: 0%")
        self.device_work_status_label = QLabel("设备状态: 已关闭")
        self.collect_time_label = QLabel("采集时间: 00:00:00")  # 添加采集时间显示
        self.status_bar.addPermanentWidget(self.cpu_usage_label)
        self.status_bar.addPermanentWidget(self.memory_usage_label)
        self.status_bar.addPermanentWidget(QLabel("|"))
        self.status_bar.addPermanentWidget(self.device_work_status_label)
        self.status_bar.addPermanentWidget(QLabel("|"))
        self.status_bar.addPermanentWidget(self.collect_time_label)  # 添加采集时间显示

        # 创建点视图页面
        self._setup_multi_view_page()
        self._setup_single_view_page()

        # 创建主窗口布局
        self.container = QWidget()
        self.setCentralWidget(self.container)
        self.layout = QVBoxLayout()
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)
        self.container.setLayout(self.layout)
        self.stacked_widget = QStackedWidget()
        self.stacked_widget.setContentsMargins(0, 0, 0, 0)
        self.layout.addWidget(self.stacked_widget)
        self.stacked_widget.addWidget(self.multi_view_page)
        self.stacked_widget.addWidget(self.single_view_page)

        # 初始化系统状态
        self.update_system_status()

    def _setup_multi_view_page(self):
        # 创建多点视图页面
        self.multi_view_page = QWidget()
        self.multi_view_page.layout = QHBoxLayout()
        self.multi_view_page.layout.setContentsMargins(0, 0, 0, 0)
        self.multi_view_page.layout.setSpacing(0)
        self.multi_view_page.setLayout(self.multi_view_page.layout)

        # 左侧布局
        left_layout = QVBoxLayout()
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        # 幅值图容器
        amplitude_container = QWidget()
        amplitude_layout = QVBoxLayout()
        amplitude_layout.setContentsMargins(0, 0, 0, 0)
        amplitude_layout.setSpacing(0)
        amplitude_container.setLayout(amplitude_layout)
        # 幅值图
        amplitude_chart = BarChart(x_label="点", y_label="幅值")
        self.amplitude_chart = amplitude_chart
        amplitude_layout.addWidget(amplitude_chart)
        self.amplitude_layout = amplitude_layout

        # 瀑布图容器（带标签页）
        waterfall_container = QWidget()
        waterfall_layout = QVBoxLayout()
        waterfall_layout.setContentsMargins(0, 0, 0, 0)
        waterfall_layout.setSpacing(0)
        waterfall_container.setLayout(waterfall_layout)

        # 创建标签页
        waterfall_tabs = QTabWidget()
        waterfall_tabs.setContentsMargins(0, 0, 0, 0)
        waterfall_tabs.setDocumentMode(True)
        self.waterfall_tabs = waterfall_tabs
        # 短时能量瀑布图标签页
        energy_waterfall_tab = QWidget()
        energy_waterfall_layout = QVBoxLayout()
        energy_waterfall_layout.setContentsMargins(0, 0, 0, 0)
        energy_waterfall_layout.setSpacing(0)
        energy_waterfall_tab.setLayout(energy_waterfall_layout)
        # 短时能量瀑布图
        energy_waterfall_chart = HeatMapChart(
            x_label="点", y_label="时间", z_label="幅值", show_colorbar=True
        )
        energy_waterfall_layout.addWidget(energy_waterfall_chart)
        self.energy_waterfall_chart = energy_waterfall_chart

        # 频谱瀑布图标签页
        spectrum_waterfall_tab = QWidget()
        spectrum_waterfall_layout = QVBoxLayout()
        spectrum_waterfall_layout.setContentsMargins(0, 0, 0, 0)
        spectrum_waterfall_layout.setSpacing(0)
        spectrum_waterfall_tab.setLayout(spectrum_waterfall_layout)
        # 频谱瀑布图
        spectrum_waterfall_chart = HeatMapChart(
            x_label="点", y_label=("频率", "Hz"), z_label="幅值", show_colorbar=True
        )
        spectrum_waterfall_layout.addWidget(spectrum_waterfall_chart)
        self.spectrum_waterfall_chart = spectrum_waterfall_chart
        # 添加标签页到标签页控件
        waterfall_tabs.addTab(energy_waterfall_tab, "短时能量瀑布图")
        waterfall_tabs.addTab(spectrum_waterfall_tab, "频谱瀑布图")

        waterfall_layout.addWidget(waterfall_tabs)

        left_layout.addWidget(amplitude_container, 1)
        left_layout.addWidget(waterfall_container, 3)

        # 右侧布局
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(QLabel("参数控制区"))

        # 将左右布局添加到主布局
        self.multi_view_page.layout.addLayout(left_layout)
        # self.multi_view_page.layout.addLayout(left_layout, 4)
        # self.multi_view_page.layout.addLayout(right_layout, 1)

    def _setup_single_view_page(self):
        # 创建单点视图页面
        self.single_view_page = QWidget()
        self.single_view_page.layout = QHBoxLayout()
        self.single_view_page.layout.setContentsMargins(0, 0, 0, 0)
        self.single_view_page.layout.setSpacing(10)
        self.single_view_page.setLayout(self.single_view_page.layout)

        # 左侧布局
        left_layout = QVBoxLayout()
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        # 波形图容器
        waveform_container = QWidget()
        waveform_layout = QVBoxLayout()
        waveform_layout.setContentsMargins(0, 0, 0, 0)
        waveform_layout.setSpacing(0)
        waveform_container.setLayout(waveform_layout)
        # 波形图
        collect_config = self.config_manager.collect_config
        plot_config = self.config_manager.plot_config
        waveform_chart = WaveformChart(
            x_label=("时间", "s"),
            y_label=("幅值", "rad"),
        )
        waveform_chart.set_config(
            fs=collect_config.scan_rate,
            window_t=plot_config.waveform_window_t,
            y_range=(plot_config.waveform_min, plot_config.waveform_max),
        )
        waveform_layout.addWidget(waveform_chart)
        self.waveform_chart = waveform_chart

        # 频谱图容器
        spectrum_container = QWidget()
        spectrum_layout = QVBoxLayout()
        spectrum_layout.setContentsMargins(0, 0, 0, 0)
        spectrum_layout.setSpacing(0)
        spectrum_container.setLayout(spectrum_layout)
        # 频谱图
        spectrum_chart = LineChart(x_label=("频率", "Hz"), y_label=("幅值", "dB"))
        spectrum_layout.addWidget(spectrum_chart)
        self.spectrum_chart = spectrum_chart

        left_layout.addWidget(waveform_container, 1)
        left_layout.addWidget(spectrum_container, 1)

        # 右侧布局
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 创建点位下拉框
        where_layout = QHBoxLayout()
        where_layout.setContentsMargins(0, 0, 0, 0)
        where_layout.setSpacing(0)
        self.where_label = QLabel("选择点位")
        self.where_combo_box = QComboBox()
        self.where_combo_box.currentIndexChanged.connect(self._on_where_changed)
        where_layout.addWidget(self.where_label)
        where_layout.addWidget(self.where_combo_box)
        right_layout.addLayout(where_layout)

        self.single_view_page.layout.addLayout(left_layout, 4)
        self.single_view_page.layout.addLayout(right_layout, 1)

    def _on_where_changed(self, index: int):
        # 更新单点位置
        if self.peaks_result is None:
            logger.warning("尚未找到峰值结果，无法设置点位")
            return

        # 确保索引在有效范围内
        peak_count = len(self.peaks_result.peak_indices)
        if peak_count <= 1:
            logger.warning("峰值点数太少，无法设置有效点位")
            return

        display_count = peak_count - 1

        # 验证并调整索引值
        if index < 0:
            logger.warning(f"点位索引 {index} 无效，已调整为 0")
            index = 0
        elif index >= display_count:
            logger.warning(
                f"点位索引 {index} 超出范围 (最大值: {display_count-1})，已调整为 {display_count-1}"
            )
            index = display_count - 1

        self.where = index
        if self.data_process_worker:
            self.data_process_worker.set_config(
                where=self.where + 1
            )  # 传递给处理线程时加1，确保从1开始
        logger.info(f"选择点位: {self.where}, 实际传递值: {self.where + 1}")

    def _on_config_changed(self, config_type: ConfigType):
        # 检测到配置更新时，更新线程配置
        try:
            collect_config = self.config_manager.collect_config
            signal_config = self.config_manager.signal_config
            store_config = self.config_manager.store_config
            plot_config = self.config_manager.plot_config
            network_config = self.config_manager.network_config

            if config_type in [ConfigType.COLLECT, ConfigType.SIGNAL, ConfigType.PLOT]:
                if self.data_process_worker:
                    # 确保where值有效
                    where_value = None
                    if self.where is not None and self.peaks_result is not None:
                        where_value = self.where + 1  # 传递给处理线程时加1，确保从1开始

                    self.data_process_worker.set_config(
                        collect_config, signal_config, plot_config, where=where_value
                    )
                    logger.info(f"数据处理线程配置更新成功, where={where_value}")
            if config_type in [ConfigType.STORE, ConfigType.COLLECT]:
                if self.storage_worker:
                    self.storage_worker.set_config(collect_config, store_config)
                    logger.info(f"数据保存线程配置更新成功")
            if config_type in [ConfigType.NETWORK, ConfigType.COLLECT]:
                if self.network_worker:
                    self.network_worker.set_config(
                        collect_config, network_config, store_config
                    )
                    logger.info(f"网络传输线程配置更新成功")
            if config_type in [ConfigType.COLLECT, ConfigType.PLOT]:
                self.waveform_chart.set_config(
                    fs=collect_config.scan_rate,
                    window_t=plot_config.waveform_window_t,
                    y_range=(plot_config.waveform_min, plot_config.waveform_max),
                    auto_range=plot_config.waveform_auto_range,
                )
                logger.info(f"波形图配置更新成功")
            if config_type == ConfigType.COLLECT:
                if self.audio_on and self.audio_worker:
                    self.audio_worker.samplerate = collect_config.scan_rate
                    logger.info(f"音频采样率更新为: {collect_config.scan_rate}Hz")

        except Exception as e:
            logger.error(f"更新配置时发生错误: {str(e)}")

    def _on_device_work_status_changed(self, status: DeviceWorkStatus):
        self.device_work_status_label.setText(f"设备状态: {status.value}")

    def _on_device_init_status_changed(self, status: DeviceInitStatus):
        pass

    def _on_data_received(self, data: np.ndarray, points_num: int):
        logger.debug(f"接收到{points_num}点数据")

        try:
            collect_config = self.config_manager.collect_config

            phase = data[0::2, :] / 25735 * np.pi
            amplitude = data[1::2, :]

            # 确保peaks_result存在且包含必要属性
            if (
                collect_config.work_mode == "分布式"
                and self.peaks_result is not None
                and hasattr(self.peaks_result, "cut_index_for")
                and hasattr(self.peaks_result, "cut_index_be")
                and self.peaks_result.cut_index_for is not None
                and self.peaks_result.cut_index_be is not None
            ):

                phase = phase[
                    self.peaks_result.cut_index_for : self.peaks_result.cut_index_be, :
                ]
                amplitude = amplitude[
                    self.peaks_result.cut_index_for : self.peaks_result.cut_index_be, :
                ]

            if self.data_process_worker and self.data_process_worker.isRunning():
                self.data_process_worker.set_data(
                    phase,
                    amplitude,
                    self.peaks_result,
                )

        except Exception as e:
            logger.error(f"数据处理错误: {str(e)}")

    def update_system_status(self):
        """更新系统状态（CPU和内存使用情况）"""
        try:
            # 获取CPU使用率
            cpu_percent = psutil.cpu_percent()
            # 获取内存使用率
            memory_percent = psutil.virtual_memory().percent

            # 更新状态栏标签
            self.cpu_usage_label.setText(f"CPU: {cpu_percent:.1f}%")
            self.memory_usage_label.setText(f"内存: {memory_percent:.1f}%")
            self.device_work_status_label.setText(
                f"设备状态: {self.device_manager.device_work_status.value}"
            )

            # 更新采集时间显示
            if self.collect_on and self.collect_start_time:
                # 计算并显示采集时间
                elapsed_time = datetime.now() - self.collect_start_time
                hours, remainder = divmod(elapsed_time.seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                self.collect_time_label.setText(
                    f"采集时间: {hours:02d}:{minutes:02d}:{seconds:02d}"
                )
                # 确保标签可见
                self.collect_time_label.setVisible(True)
            else:
                # 非采集状态，隐藏标签
                self.collect_time_label.setVisible(False)
        except Exception as e:
            logger.error(f"更新系统状态时发生错误: {str(e)}")

    def closeEvent(self, event):
        """窗口关闭事件，停止所有定时器和线程"""
        self.stop_timers()
        # 停止所有工作线程
        self.stop_workers()

        if self.device_manager.device_work_status == DeviceWorkStatus.ACQUIRING:
            self.device_manager.stop_acquisition()
        super().closeEvent(event)

    def _on_audio_error(self, error_msg: str):
        """处理音频错误"""
        logger.error(f"音频错误: {error_msg}")
        self.status_bar.showMessage(f"音频错误: {error_msg}", 5000)

    def _on_audio_latency(self, latency: float):
        """处理音频延迟更新"""
        logger.debug(f"音频延迟: {latency*1000:.1f}ms")

    def _on_server_started(self, host, port):
        self.status_bar.showMessage(f"TCP服务器已启动，监听 {host}:{port}")

    def _on_server_error(self, error: str):
        self.status_bar.showMessage(f"TCP服务器错误: {error}")

    def _on_client_connected(self, client_info: str):
        self.status_bar.showMessage(f"客户端已连接: {client_info}", 3000)

    def _on_client_disconnected(self, client_info: str):
        self.status_bar.showMessage(f"客户端已断开连接: {client_info}", 3000)
