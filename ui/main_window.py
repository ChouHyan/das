from datetime import datetime, timedelta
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
from core.ui_integration import MultiProcessDataSystem, UIDataReader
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

        # 初始化基础系统
        self._setup_basic()
        self._init_multiprocess_system()  # 在构造函数中初始化多进程系统

        self._setup_action()
        self._setup_ui()
        self._setup_ui_state()

    def _setup_state(self):
        self.audio_on = False
        self.collect_on = False
        self.collect_start_time = None  # 添加采集开始时间记录
        
        # 多进程模式标志
        self.multiprocess_mode = False

        # 双通道峰值结果
        self.peaks_result1: Optional[PeaksResult] = None
        self.peaks_result2: Optional[PeaksResult] = None
        # 加载已有寻峰结果
        if PeaksResult.init(ch=1):
            self.peaks_result1 = PeaksResult.init(ch=1)
        if PeaksResult.init(ch=2):
            self.peaks_result2 = PeaksResult.init(ch=2)
        # 双通道位置选择
        self.where1: Optional[int] = None
        self.where2: Optional[int] = None

        # 初始化双通道工作线程
        self.audio_worker1: Optional[AudioWorker] = None
        self.audio_worker2: Optional[AudioWorker] = None
        self.storage_worker1: Optional[StorageWorker] = None
        self.storage_worker2: Optional[StorageWorker] = None
        self.data_process_worker1: Optional[DataProcessWorker] = None
        self.data_process_worker2: Optional[DataProcessWorker] = None
        self.network_worker1: Optional[NetworkWorker] = None
        self.network_worker2: Optional[NetworkWorker] = None

        # 初始化设备管理器
        self.device_manager: Optional[DeviceManager] = None
        # 初始化配置管理器
        self.config_manager: Optional[ConfigManager] = None
        
        # 初始化多进程系统组件
        self.multiprocess_system: Optional[MultiProcessDataSystem] = None
        self.ui_data_reader: Optional[UIDataReader] = None

    def _setup_timer(self):
        self.timers = []

        self.system_monitor_timer = QTimer(self)
        self.system_monitor_timer.timeout.connect(self.update_system_status)
        self.system_monitor_timer.setInterval(2000)
        self.timers.append(self.system_monitor_timer)

        for timer in self.timers:
            timer.start()

    def _setup_ui_state(self):
        """初始化双通道UI状态"""
        try:
            if not self.peaks_result1 and not self.peaks_result2:
                self.start_action.setEnabled(False)
                self.status_bar.showMessage("未找到寻峰结果，请先进行寻峰")
            else:
                # 初始化通道1的UI状态
                if self.peaks_result1:
                    peak_count1 = len(self.peaks_result1.peak_indices)
                    display_count1 = peak_count1 - 1
                    # 默认选择第一个点
                    self.where1 = 0 if display_count1 > 0 else 0

                    if hasattr(self, "where_combo_box1"):
                        self.where_combo_box1.clear()
                        self.where_combo_box1.addItems(
                            [f"{i+1}" for i in range(display_count1)]
                        )
                        if display_count1 > 0:
                            self.where_combo_box1.setCurrentIndex(self.where1)

                    logger.info(f"通道1 UI状态初始化完成，峰值数: {peak_count1}")

                # 初始化通道2的UI状态
                if self.peaks_result2:
                    peak_count2 = len(self.peaks_result2.peak_indices)
                    display_count2 = peak_count2 - 1
                    # 默认选择第一个点
                    self.where2 = 0 if display_count2 > 0 else 0

                    if hasattr(self, "where_combo_box2"):
                        self.where_combo_box2.clear()
                        self.where_combo_box2.addItems(
                            [f"{i+1}" for i in range(display_count2)]
                        )
                        if display_count2 > 0:
                            self.where_combo_box2.setCurrentIndex(self.where2)

                    logger.info(f"通道2 UI状态初始化完成，峰值数: {peak_count2}")

                self.start_action.setEnabled(True)
                self.status_bar.showMessage("已找到寻峰结果，可以开始采集")

        except Exception as e:
            logger.error(f"初始化UI状态时发生错误: {str(e)}")
            self.status_bar.showMessage(f"初始化UI状态出错: {str(e)}")

    def _setup_basic(self):
        """
        初始化基础组件（配置管理器和设备管理器）
        注意：此方法可能被多次调用，需要确保幂等性
        """
        # 初始化配置管理器
        if not self.config_manager:
            self.config_manager = ConfigManager()
        # 安全地断开和重新连接信号，避免重复连接
        try:
            self.config_manager.config_changed.disconnect()
        except (TypeError, RuntimeError):
            pass  # 信号未连接或对象已销毁
        self.config_manager.config_changed.connect(self._on_config_changed)

        # 初始化设备管理器
        if not self.device_manager:
            self.device_manager = DeviceManager()
        # 安全地断开和重新连接信号
        try:
            self.device_manager.work_status_changed.disconnect()
        except (TypeError, RuntimeError):
            pass
        self.device_manager.work_status_changed.connect(
            self._on_device_work_status_changed
        )
        try:
            self.device_manager.init_status_changed.disconnect()
        except (TypeError, RuntimeError):
            pass
        self.device_manager.init_status_changed.connect(
            self._on_device_init_status_changed
        )
        self.device_manager.set_data_callback(self._on_data_received)

    def _init_multiprocess_system(self):
        """初始化多进程数据采集系统"""
        try:
            if not self.multiprocess_system:
                self.multiprocess_system = MultiProcessDataSystem()
                
            if not self.ui_data_reader:
                self.ui_data_reader = UIDataReader(self.multiprocess_system)
                # 连接数据更新信号
                self.multiprocess_system.signals.channel_data_updated.connect(self._on_multiprocess_data_received)
                self.multiprocess_system.signals.system_error_occurred.connect(self._on_multiprocess_error)
                
            logger.info("多进程系统初始化完成")
        except Exception as e:
            logger.error(f"多进程系统初始化失败: {str(e)}")

    def _init_workers(self):
        """统一初始化所有工作线程"""
        # 初始化通道1音频工作线程
        if not self.audio_worker1:
            self.audio_worker1 = AudioWorker()
            self.audio_worker1.error_occurred.connect(self._on_audio_error_ch1)
            self.audio_worker1.latency_updated.connect(self._on_audio_latency_ch1)

        # 初始化通道2音频工作线程
        if not self.audio_worker2:
            self.audio_worker2 = AudioWorker()
            self.audio_worker2.error_occurred.connect(self._on_audio_error_ch2)
            self.audio_worker2.latency_updated.connect(self._on_audio_latency_ch2)

        # 初始化通道1数据处理线程
        if not self.data_process_worker1:
            self.data_process_worker1 = DataProcessWorker()
            self.data_process_worker1.amplitude_data_ready.connect(
                self._on_amplitude_data_ready_ch1
            )
            self.data_process_worker1.waterfall_data_ready.connect(
                self._on_waterfall_data_ready_ch1
            )
            self.data_process_worker1.spectrum_data_ready.connect(
                self._on_spectrum_data_ready_ch1
            )
            self.data_process_worker1.waveform_data_ready.connect(
                self._on_waveform_data_ready_ch1
            )
            self.data_process_worker1.single_spectrum_data_ready.connect(
                self._on_single_spectrum_data_ready_ch1
            )
            self.data_process_worker1.phase_data_ready.connect(
                self._on_phase_data_ready_ch1
            )

        # 初始化通道2数据处理线程
        if not self.data_process_worker2:
            self.data_process_worker2 = DataProcessWorker()
            self.data_process_worker2.amplitude_data_ready.connect(
                self._on_amplitude_data_ready_ch2
            )
            self.data_process_worker2.waterfall_data_ready.connect(
                self._on_waterfall_data_ready_ch2
            )
            self.data_process_worker2.spectrum_data_ready.connect(
                self._on_spectrum_data_ready_ch2
            )
            self.data_process_worker2.waveform_data_ready.connect(
                self._on_waveform_data_ready_ch2
            )
            self.data_process_worker2.single_spectrum_data_ready.connect(
                self._on_single_spectrum_data_ready_ch2
            )
            self.data_process_worker2.phase_data_ready.connect(
                self._on_phase_data_ready_ch2
            )

        # 初始化通道1存储线程
        if not self.storage_worker1:
            self.storage_worker1 = StorageWorker(channel=1)
            self.storage_worker1.save_started.connect(self._on_save_started_ch1)
            self.storage_worker1.save_completed.connect(self._on_save_completed_ch1)
            self.storage_worker1.save_error.connect(self._on_save_error_ch1)

        # 初始化通道2存储线程
        if not self.storage_worker2:
            self.storage_worker2 = StorageWorker(channel=2)
            self.storage_worker2.save_started.connect(self._on_save_started_ch2)
            self.storage_worker2.save_completed.connect(self._on_save_completed_ch2)
            self.storage_worker2.save_error.connect(self._on_save_error_ch2)

        # 初始化通道1网络工作线程
        if not self.network_worker1:
            self.network_worker1 = NetworkWorker(channel=1)
            self.network_worker1.server_started.connect(self._on_server_started_ch1)
            self.network_worker1.server_error.connect(self._on_server_error_ch1)
            self.network_worker1.client_connected.connect(self._on_client_connected_ch1)
            self.network_worker1.client_disconnected.connect(
                self._on_client_disconnected_ch1
            )

        # 初始化通道2网络工作线程
        if not self.network_worker2:
            self.network_worker2 = NetworkWorker(channel=2)
            self.network_worker2.server_started.connect(self._on_server_started_ch2)
            self.network_worker2.server_error.connect(self._on_server_error_ch2)
            self.network_worker2.client_connected.connect(self._on_client_connected_ch2)
            self.network_worker2.client_disconnected.connect(
                self._on_client_disconnected_ch2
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
            # 启动双通道音频线程
            for i, worker in enumerate([self.audio_worker1, self.audio_worker2], 1):
                if worker and not worker.isRunning():
                    worker.samplerate = collect_config.scan_rate
                    worker.start()
                    logger.info(f"通道{i}音频线程启动成功")

        if worker_types is None or "data_process" in worker_types:
            # 启动双通道数据处理线程
            for i, (worker, where) in enumerate(
                [
                    (self.data_process_worker1, self.where1),
                    (self.data_process_worker2, self.where2),
                ],
                1,
            ):
                if worker and not worker.isRunning():
                    worker.set_config(
                        collect_config,
                        signal_config,
                        plot_config=plot_config,
                        where=where,
                    )
                    worker.start()
                    logger.info(f"通道{i}数据处理线程启动成功")

        if worker_types is None or "storage" in worker_types:
            # 启动双通道存储线程
            for i, worker in enumerate([self.storage_worker1, self.storage_worker2], 1):
                if worker and not worker.isRunning():
                    worker.set_config(collect_config, store_config)
                    worker.start()
                    logger.info(f"通道{i}存储线程启动成功")

        if worker_types is None or "network" in worker_types:
            # 启动双通道网络线程
            network_config = self.config_manager.network_config
            for i, worker in enumerate([self.network_worker1, self.network_worker2], 1):
                if worker and not worker.isRunning():
                    worker.set_config(collect_config, network_config, store_config)
                    worker.start()
                    logger.info(f"通道{i}网络线程启动成功")

    def stop_workers(self, worker_types=None):
        """统一停止指定类型的工作线程

        参数:
            worker_types: 字符串列表，可包含 'audio', 'data_process', 'storage', 'event', 'network'
                          如果为None，则停止所有线程
        """
        try:
            # 停止双通道数据处理线程
            if worker_types is None or "data_process" in worker_types:
                for i, worker in enumerate(
                    [self.data_process_worker1, self.data_process_worker2], 1
                ):
                    if worker:
                        worker.stop()
                        if worker.isRunning():
                            worker.wait()
                            logger.info(f"通道{i}数据处理线程已停止")

            # 停止双通道存储线程
            if worker_types is None or "storage" in worker_types:
                for i, worker in enumerate(
                    [self.storage_worker1, self.storage_worker2], 1
                ):
                    if worker:
                        worker.stop()
                        if worker.isRunning():
                            worker.wait()
                            logger.info(f"通道{i}存储线程已停止")

            # 停止双通道音频工作线程
            if worker_types is None or "audio" in worker_types:
                for i, worker in enumerate([self.audio_worker1, self.audio_worker2], 1):
                    if worker:
                        worker.stop_playback()
                        if worker.isRunning():
                            worker.wait()
                            logger.info(f"通道{i}音频线程已停止")

            # 停止双通道网络线程
            if worker_types is None or "network" in worker_types:
                for i, worker in enumerate(
                    [self.network_worker1, self.network_worker2], 1
                ):
                    if worker:
                        worker.stop()
                        if worker.isRunning():
                            worker.wait()
                            logger.info(f"通道{i}网络线程已停止")

        except Exception as e:
            logger.error(f"停止工作线程时发生错误: {str(e)}")

    # 注意：原单通道方法已被双通道版本替代
    # _on_amplitude_data_ready -> _on_amplitude_data_ready_ch1/ch2
    # _on_waterfall_data_ready -> _on_waterfall_data_ready_ch1/ch2
    # _on_spectrum_data_ready -> _on_spectrum_data_ready_ch1/ch2
    # _on_waveform_data_ready -> _on_waveform_data_ready_ch1/ch2
    # _on_single_spectrum_data_ready -> _on_single_spectrum_data_ready_ch1/ch2
    # _on_phase_data_ready -> _on_phase_data_ready_ch1/ch2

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

        self.multiprocess_toggle_action = QAction("多进程模式", self)
        self.multiprocess_toggle_action.setCheckable(True)
        self.multiprocess_toggle_action.setToolTip("切换多进程/单进程模式")
        self.multiprocess_toggle_action.setStatusTip("切换多进程/单进程模式")
        self.multiprocess_toggle_action.setIcon(QIcon(":/icons/system"))
        self.multiprocess_toggle_action.triggered.connect(self.on_click_multiprocess_toggle)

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
        if self.multiprocess_mode:
            self._start_multiprocess_acquisition()
        else:
            self._start_traditional_acquisition()

    def _start_traditional_acquisition(self):
        """传统单进程采集模式"""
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
            self.multiprocess_toggle_action.setEnabled(False)
            logger.info(f"设备启动成功")
        else:
            QMessageBox.warning(self, "设备启动失败", "请检查设备设置")

    def _start_multiprocess_acquisition(self):
        """多进程采集模式"""
        try:
            if not self.multiprocess_system:
                QMessageBox.warning(self, "多进程系统未初始化", "请重启应用程序")
                return

            collect_config = self.config_manager.collect_config
            
            # 配置多进程系统
            config = {
                'scan_rate': collect_config.scan_rate,
                'point_num_per_scan': collect_config.point_num_per_scan,
                'pulse_width': collect_config.pulse_width,
                'channels': [1, 2],  # 双通道
                'peaks_result1': self.peaks_result1,
                'peaks_result2': self.peaks_result2,
                'where1': self.where1,
                'where2': self.where2
            }
            
            if self.multiprocess_system.start_system(config):
                # 启动UI数据读取器
                self.ui_data_reader.start_reading(self.multiprocess_system)
                
                # 启动数据处理工作线程（复用现有逻辑）
                self._start_workers(['data_process'])
                
                self.collect_on = True
                self.collect_start_time = datetime.now()
                self.start_action.setEnabled(False)
                self.stop_action.setEnabled(True)
                self.collect_setting_action.setEnabled(False)
                self.multiprocess_toggle_action.setEnabled(False)
                logger.info("多进程数据采集系统启动成功")
                self.status_bar.showMessage("多进程采集模式已启动")
            else:
                QMessageBox.warning(self, "多进程系统启动失败", "请检查系统配置")
                
        except Exception as e:
            logger.error(f"多进程采集启动失败: {str(e)}")
            QMessageBox.warning(self, "启动失败", f"多进程采集启动失败: {str(e)}")

    @Slot()
    def on_click_stop(self):
        if self.multiprocess_mode:
            self._stop_multiprocess_acquisition()
        else:
            self._stop_traditional_acquisition()

    def _stop_traditional_acquisition(self):
        """停止传统单进程采集"""
        self.collect_on = False
        self.collect_start_time = None  # 重置采集开始时间
        self.start_action.setEnabled(True)
        self.stop_action.setEnabled(False)
        self.collect_setting_action.setEnabled(True)
        self.multiprocess_toggle_action.setEnabled(True)

        if self.device_manager.stop_acquisition():
            logger.info("设备停止采集")
        else:
            logger.error("设备停止采集失败")

        self.stop_workers()

    def _stop_multiprocess_acquisition(self):
        """停止多进程采集"""
        try:
            self.collect_on = False
            self.collect_start_time = None
            
            # 停止UI数据读取器
            if self.ui_data_reader:
                self.ui_data_reader.stop_reading()
            
            # 停止多进程系统
            if self.multiprocess_system:
                self.multiprocess_system.stop_system()
            
            # 停止数据处理工作线程
            self.stop_workers(['data_process'])
            
            self.start_action.setEnabled(True)
            self.stop_action.setEnabled(False)
            self.collect_setting_action.setEnabled(True)
            self.multiprocess_toggle_action.setEnabled(True)
            
            logger.info("多进程数据采集系统已停止")
            self.status_bar.showMessage("多进程采集已停止")
            
        except Exception as e:
            logger.error(f"停止多进程采集失败: {str(e)}")

    @Slot()
    def on_click_multiprocess_toggle(self):
        """切换多进程/单进程模式"""
        if self.collect_on:
            QMessageBox.warning(self, "无法切换", "请先停止当前采集")
            self.multiprocess_toggle_action.setChecked(self.multiprocess_mode)
            return
            
        self.multiprocess_mode = self.multiprocess_toggle_action.isChecked()
        
        if self.multiprocess_mode:
            self.multiprocess_toggle_action.setText("多进程模式")
            self.status_bar.showMessage("已切换到多进程模式", 3000)
            logger.info("切换到多进程模式")
        else:
            self.multiprocess_toggle_action.setText("单进程模式")
            self.status_bar.showMessage("已切换到单进程模式", 3000)
            logger.info("切换到单进程模式")

    @Slot()
    def on_click_collect_setting(self):
        dialog = CollectSettingDialog()
        dialog.on_peaks_confirmed.connect(self._on_peaks_confirmed)
        dialog.exec()

    @Slot(PeaksResult, int)
    def _on_peaks_confirmed(self, peaks_result: PeaksResult, channel: int):
        """处理峰值确认信号

        参数:
            peaks_result: 峰值结果
            channel: 通道号(1或2)
        """
        # 根据通道分别更新对应的peaks_result和where变量
        if channel == 1:
            self.peaks_result1 = peaks_result
            # 确保下拉列表个数
            peak_count = len(self.peaks_result1.peak_indices)
            display_count = peak_count - 1
            # 默认选择最后一个显示的点（比实际少一个）
            self.where1 = min(display_count - 1, peak_count - 1)
            logger.info(
                f"通道1单点索引: {self.where1}, 对应位置: {self.peaks_result1.peak_indices[self.where1]}"
            )
            # 更新通道1的组合框
            if hasattr(self, "where_combo_box1"):
                self.where_combo_box1.clear()
                self.where_combo_box1.addItems([f"{i+1}" for i in range(display_count)])
                if display_count > 0:
                    self.where_combo_box1.setCurrentIndex(
                        min(self.where1, display_count - 1)
                    )

        elif channel == 2:
            self.peaks_result2 = peaks_result
            # 确保下拉列表个数
            peak_count = len(self.peaks_result2.peak_indices)
            display_count = peak_count - 1
            # 默认选择最后一个显示的点（比实际少一个）
            self.where2 = min(display_count - 1, peak_count - 1)
            logger.info(
                f"通道2单点索引: {self.where2}, 对应位置: {self.peaks_result2.peak_indices[self.where2]}"
            )
            # 更新通道2的组合框
            if hasattr(self, "where_combo_box2"):
                self.where_combo_box2.clear()
                self.where_combo_box2.addItems([f"{i+1}" for i in range(display_count)])
                if display_count > 0:
                    self.where_combo_box2.setCurrentIndex(
                        min(self.where2, display_count - 1)
                    )

        # 所有通道处理完成后启用开始按钮
        self.start_action.setEnabled(True)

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
        """切换到单点视图页面"""
        self.stacked_widget.setCurrentWidget(self.single_view_page)

        # 重置双通道的where值
        self.where1 = 0
        self.where2 = 0

        # 更新双通道的组合框
        if hasattr(self, "where_combo_box1"):
            self.where_combo_box1.setCurrentIndex(0)
        if hasattr(self, "where_combo_box2"):
            self.where_combo_box2.setCurrentIndex(0)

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
        self.toolbar.addAction(self.multiprocess_toggle_action)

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
        self.multi_view_page.layout = QVBoxLayout()
        self.multi_view_page.layout.setContentsMargins(0, 0, 0, 0)
        self.multi_view_page.layout.setSpacing(0)
        self.multi_view_page.setLayout(self.multi_view_page.layout)

        # 创建通道Tab页
        self.channel_tabs = QTabWidget()
        self.channel_tabs.setContentsMargins(0, 0, 0, 0)
        self.channel_tabs.setDocumentMode(True)
        # 连接通道切换信号
        self.channel_tabs.currentChanged.connect(self._on_channel_tab_changed)
        self.multi_view_page.layout.addWidget(self.channel_tabs)

        # 通道1Tab页
        self.channel1_tab = QWidget()
        self.channel_tabs.addTab(self.channel1_tab, "通道1")
        self._setup_channel_view(self.channel1_tab, 1)

        # 通道2Tab页
        self.channel2_tab = QWidget()
        self.channel_tabs.addTab(self.channel2_tab, "通道2")
        self._setup_channel_view(self.channel2_tab, 2)

    def _setup_channel_view(self, channel_widget, channel_id):
        """设置通道视图"""
        channel_layout = QHBoxLayout()
        channel_layout.setContentsMargins(0, 0, 0, 0)
        channel_layout.setSpacing(0)
        channel_widget.setLayout(channel_layout)

        # 获取配置
        plot_config = self.config_manager.plot_config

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
        # 设置初始Y轴范围
        amplitude_chart.set_y_range(0, plot_config.ste_max)
        if channel_id == 1:
            self.amplitude_chart1 = amplitude_chart
            self.amplitude_layout1 = amplitude_layout
        else:
            self.amplitude_chart2 = amplitude_chart
            self.amplitude_layout2 = amplitude_layout
        amplitude_layout.addWidget(amplitude_chart)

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
        if channel_id == 1:
            self.waterfall_tabs1 = waterfall_tabs
        else:
            self.waterfall_tabs2 = waterfall_tabs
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
        if channel_id == 1:
            self.energy_waterfall_chart1 = energy_waterfall_chart
            # 同时创建短时能量图表的引用（用于槽函数兼容）
            self.short_time_energy_chart1 = energy_waterfall_chart
        else:
            self.energy_waterfall_chart2 = energy_waterfall_chart
            # 同时创建短时能量图表的引用（用于槽函数兼容）
            self.short_time_energy_chart2 = energy_waterfall_chart

        # 频谱瀑布图标签页
        spectrum_waterfall_tab = QWidget()
        spectrum_waterfall_layout = QVBoxLayout()
        spectrum_waterfall_layout.setContentsMargins(0, 0, 0, 0)
        spectrum_waterfall_layout.setSpacing(0)
        spectrum_waterfall_tab.setLayout(spectrum_waterfall_layout)
        # 频谱瀑布图
        spectrum_waterfall_chart = HeatMapChart(
            x_label="点", y_label=("f频率", "Hz"), z_label="幅值", show_colorbar=True
        )
        spectrum_waterfall_layout.addWidget(spectrum_waterfall_chart)
        if channel_id == 1:
            self.spectrum_waterfall_chart1 = spectrum_waterfall_chart
        else:
            self.spectrum_waterfall_chart2 = spectrum_waterfall_chart
        # 添加标签页到标签页控件
        waterfall_tabs.addTab(energy_waterfall_tab, "短时能量瀑布图")
        waterfall_tabs.addTab(spectrum_waterfall_tab, "频谱瀑布图")

        waterfall_layout.addWidget(waterfall_tabs)

        left_layout.addWidget(amplitude_container, 1)
        left_layout.addWidget(waterfall_container, 3)

        # 将左侧布局添加到通道布局
        channel_layout.addLayout(left_layout)

    def _setup_single_view_page(self):
        # 创建单点视图页面
        self.single_view_page = QWidget()
        self.single_view_page.layout = QVBoxLayout()
        self.single_view_page.layout.setContentsMargins(0, 0, 0, 0)
        self.single_view_page.layout.setSpacing(0)
        self.single_view_page.setLayout(self.single_view_page.layout)

        # 创建单点视图通道Tab页
        self.single_channel_tabs = QTabWidget()
        self.single_channel_tabs.setContentsMargins(0, 0, 0, 0)
        self.single_channel_tabs.setDocumentMode(True)
        # 连接单点视图通道切换信号
        self.single_channel_tabs.currentChanged.connect(self._on_single_channel_tab_changed)
        self.single_view_page.layout.addWidget(self.single_channel_tabs)

        # 通道1单点视图Tab页
        self.single_channel1_tab = QWidget()
        self.single_channel_tabs.addTab(self.single_channel1_tab, "通道1")
        self._setup_single_channel_view(self.single_channel1_tab, 1)

        # 通道2单点视图Tab页
        self.single_channel2_tab = QWidget()
        self.single_channel_tabs.addTab(self.single_channel2_tab, "通道2")
        self._setup_single_channel_view(self.single_channel2_tab, 2)

    def _setup_single_channel_view(self, channel_widget, channel_id):
        """设置单通道单点视图"""
        channel_layout = QHBoxLayout()
        channel_layout.setContentsMargins(0, 0, 0, 0)
        channel_layout.setSpacing(10)
        channel_widget.setLayout(channel_layout)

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
            auto_range=plot_config.waveform_auto_range,
        )
        waveform_layout.addWidget(waveform_chart)
        if channel_id == 1:
            self.waveform_chart1 = waveform_chart
        else:
            self.waveform_chart2 = waveform_chart

        # 频谱图容器
        spectrum_container = QWidget()
        spectrum_layout = QVBoxLayout()
        spectrum_layout.setContentsMargins(0, 0, 0, 0)
        spectrum_layout.setSpacing(0)
        spectrum_container.setLayout(spectrum_layout)
        # 频谱图
        spectrum_chart = LineChart(x_label=("频率", "Hz"), y_label=("幅值", "dB"))
        # 设置初始配置
        spectrum_chart.set_config(
            y_range=(plot_config.single_spectrum_min, plot_config.single_spectrum_max),
            auto_range=plot_config.single_spectrum_auto_range,
        )
        spectrum_layout.addWidget(spectrum_chart)
        if channel_id == 1:
            self.spectrum_chart1 = spectrum_chart
        else:
            self.spectrum_chart2 = spectrum_chart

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
        where_label = QLabel("选择点位")
        where_combo_box = QComboBox()
        if channel_id == 1:
            self.where_label1 = where_label
            self.where_combo_box1 = where_combo_box
            where_combo_box.currentIndexChanged.connect(self._on_where_changed_ch1)
        else:
            self.where_label2 = where_label
            self.where_combo_box2 = where_combo_box
            where_combo_box.currentIndexChanged.connect(self._on_where_changed_ch2)
        where_layout.addWidget(where_label)
        where_layout.addWidget(where_combo_box)
        right_layout.addLayout(where_layout)

        channel_layout.addLayout(left_layout, 4)
        channel_layout.addLayout(right_layout, 1)

    def _on_where_changed_ch1(self, index: int):
        # 更新通道1单点位置
        self._update_channel_where(1, index)

    def _on_where_changed_ch2(self, index: int):
        # 更新通道2单点位置
        self._update_channel_where(2, index)

    def _update_channel_where(self, channel_id: int, index: int):
        """更新指定通道的单点位置"""
        peaks_result = self.peaks_result1 if channel_id == 1 else self.peaks_result2

        if peaks_result is None:
            logger.warning(f"通道{channel_id}尚未找到峰值结果，无法设置点位")
            return

        # 确保索引在有效范围内
        peak_count = len(peaks_result.peak_indices)
        if peak_count <= 1:
            logger.warning("峰值点数太少，无法设置有效点位")
            return

        display_count = peak_count - 1

        # 验证并调整索引值
        if index < 0:
            logger.warning(f"通道{channel_id}点位索引 {index} 无效，已调整为 0")
            index = 0
        elif index >= display_count:
            logger.warning(
                f"通道{channel_id}点位索引 {index} 超出范围 (最大值: {display_count-1})，已调整为 {display_count-1}"
            )
            index = display_count - 1

        # 设置相应通道的where值
        if channel_id == 1:
            self.where1 = index
            if self.data_process_worker1:
                self.data_process_worker1.set_config(
                    where=self.where1 + 1
                )  # 传递给处理线程时加1，确保从1开始
        else:
            self.where2 = index
            if self.data_process_worker2:
                self.data_process_worker2.set_config(
                    where=self.where2 + 1
                )  # 传递给处理线程时加1，确保从1开始

        where_value = index + 1
        logger.info(f"通道{channel_id}选择点位: {index}, 实际传递值: {where_value}")

    def _on_config_changed(self, config_type: ConfigType):
        # 检测到配置更新时，更新线程配置
        try:
            collect_config = self.config_manager.collect_config
            signal_config = self.config_manager.signal_config
            store_config = self.config_manager.store_config
            plot_config = self.config_manager.plot_config
            network_config = self.config_manager.network_config

            if config_type in [ConfigType.COLLECT, ConfigType.SIGNAL, ConfigType.PLOT]:
                # 更新通道1数据处理worker
                if self.data_process_worker1:
                    where_value1 = None
                    if (
                        hasattr(self, "where1")
                        and self.where1 is not None
                        and self.peaks_result1 is not None
                    ):
                        where_value1 = (
                            self.where1 + 1
                        )  # 传递给处理线程时加1，确保从1开始
                    self.data_process_worker1.set_config(
                        collect_config, signal_config, plot_config, where=where_value1
                    )
                    logger.info(f"通道1数据处理线程配置更新成功, where={where_value1}")

                # 更新通道2数据处理worker
                if self.data_process_worker2:
                    where_value2 = None
                    if (
                        hasattr(self, "where2")
                        and self.where2 is not None
                        and self.peaks_result2 is not None
                    ):
                        where_value2 = (
                            self.where2 + 1
                        )  # 传递给处理线程时加1，确保从1开始
                    self.data_process_worker2.set_config(
                        collect_config, signal_config, plot_config, where=where_value2
                    )
                    logger.info(f"通道2数据处理线程配置更新成功, where={where_value2}")

            if config_type in [ConfigType.STORE, ConfigType.COLLECT]:
                # 更新通道1保存worker
                if self.storage_worker1:
                    self.storage_worker1.set_config(collect_config, store_config)
                    logger.info(f"通道1数据保存线程配置更新成功")
                # 更新通道2保存worker
                if self.storage_worker2:
                    self.storage_worker2.set_config(collect_config, store_config)
                    logger.info(f"通道2数据保存线程配置更新成功")

            if config_type in [ConfigType.NETWORK, ConfigType.COLLECT]:
                # 更新通道1网络worker
                if self.network_worker1:
                    self.network_worker1.set_config(
                        collect_config, network_config, store_config
                    )
                    logger.info(f"通道1网络传输线程配置更新成功")
                # 更新通道2网络worker
                if self.network_worker2:
                    self.network_worker2.set_config(
                        collect_config, network_config, store_config
                    )
                    logger.info(f"通道2网络传输线程配置更新成功")
            if config_type in [ConfigType.COLLECT, ConfigType.PLOT]:
                # 更新通道1波形图配置
                if hasattr(self, "waveform_chart1"):
                    self.waveform_chart1.set_config(
                        fs=collect_config.scan_rate,
                        window_t=plot_config.waveform_window_t,
                        y_range=(plot_config.waveform_min, plot_config.waveform_max),
                        auto_range=plot_config.waveform_auto_range,
                    )
                # 更新通道2波形图配置
                if hasattr(self, "waveform_chart2"):
                    self.waveform_chart2.set_config(
                        fs=collect_config.scan_rate,
                        window_t=plot_config.waveform_window_t,
                        y_range=(plot_config.waveform_min, plot_config.waveform_max),
                        auto_range=plot_config.waveform_auto_range,
                    )

                # 更新幅值图配置
                if hasattr(self, "amplitude_chart1"):
                    self.amplitude_chart1.set_y_range(0, plot_config.ste_max)
                if hasattr(self, "amplitude_chart2"):
                    self.amplitude_chart2.set_y_range(0, plot_config.ste_max)

                # 更新频谱图配置
                if hasattr(self, "spectrum_chart1"):
                    self.spectrum_chart1.set_config(
                        y_range=(
                            plot_config.single_spectrum_min,
                            plot_config.single_spectrum_max,
                        ),
                        auto_range=plot_config.single_spectrum_auto_range,
                    )
                if hasattr(self, "spectrum_chart2"):
                    self.spectrum_chart2.set_config(
                        y_range=(
                            plot_config.single_spectrum_min,
                            plot_config.single_spectrum_max,
                        ),
                        auto_range=plot_config.single_spectrum_auto_range,
                    )

                logger.info(f"图表配置更新成功")

            if config_type == ConfigType.COLLECT:
                # 更新通道1音频worker
                if self.audio_on and self.audio_worker1:
                    self.audio_worker1.samplerate = collect_config.scan_rate
                    logger.info(f"通道1音频采样率更新为: {collect_config.scan_rate}Hz")
                # 更新通道2音频worker
                if self.audio_on and self.audio_worker2:
                    self.audio_worker2.samplerate = collect_config.scan_rate
                    logger.info(f"通道2音频采样率更新为: {collect_config.scan_rate}Hz")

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

            phase1 = data[0::4, :] / 25735 * np.pi  # 通道1相位
            amplitude1 = data[1::4, :]  # 通道1幅值
            phase2 = data[2::4, :] / 25735 * np.pi  # 通道2相位
            amplitude2 = data[3::4, :]

            # 分通道处理：哪个通道有峰值结果就处理哪个通道
            if self.peaks_result1 is not None:
                self._process_channel_data(1, phase1, amplitude1, collect_config)
            else:
                logger.debug("通道1缺少寻峰结果，跳过本通道本批次计算")
                if hasattr(self, "status_bar"):
                    now = datetime.now()
                    # 惰性初始化上次提示时间
                    if not hasattr(self, "_last_missing_peaks_notice_ch1"):
                        self._last_missing_peaks_notice_ch1 = now - timedelta(
                            seconds=3600
                        )
                    # 3秒节流
                    if (now - self._last_missing_peaks_notice_ch1).total_seconds() >= 3:
                        self.status_bar.showMessage(
                            "通道1缺少寻峰结果，已跳过本批次", 3000
                        )
                        self._last_missing_peaks_notice_ch1 = now

            if self.peaks_result2 is not None:
                self._process_channel_data(2, phase2, amplitude2, collect_config)
            else:
                logger.debug("通道2缺少寻峰结果，跳过本通道本批次计算")
                if hasattr(self, "status_bar"):
                    now = datetime.now()
                    if not hasattr(self, "_last_missing_peaks_notice_ch2"):
                        self._last_missing_peaks_notice_ch2 = now - timedelta(
                            seconds=3600
                        )
                    if (now - self._last_missing_peaks_notice_ch2).total_seconds() >= 3:
                        self.status_bar.showMessage(
                            "通道2缺少寻峰结果，已跳过本批次", 3000
                        )
                        self._last_missing_peaks_notice_ch2 = now

        except Exception as e:
            logger.error(f"数据处理错误: {str(e)}")

    def _process_channel_data(
        self, channel_id: int, phase: np.ndarray, amplitude: np.ndarray, collect_config
    ):
        """处理单通道数据"""
        try:
            peaks_result = self.peaks_result1 if channel_id == 1 else self.peaks_result2
            data_process_worker = (
                self.data_process_worker1
                if channel_id == 1
                else self.data_process_worker2
            )

            # 确保 peaks_result存在且包含必要属性
            if (
                collect_config.work_mode == "分布式"
                and peaks_result is not None
                and hasattr(peaks_result, "cut_index_for")
                and hasattr(peaks_result, "cut_index_be")
                and peaks_result.cut_index_for is not None
                and peaks_result.cut_index_be is not None
            ):
                phase = phase[peaks_result.cut_index_for : peaks_result.cut_index_be, :]
                amplitude = amplitude[
                    peaks_result.cut_index_for : peaks_result.cut_index_be, :
                ]

            if data_process_worker and data_process_worker.isRunning():
                data_process_worker.set_data(phase, amplitude, peaks_result)

        except Exception as e:
            logger.error(f"通道{channel_id}数据处理错误: {str(e)}")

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

    def _on_multiprocess_data_received(self, channel_id: int, data: list, header_info: dict):
        """
        处理多进程系统接收到的数据
        
        Args:
            channel_id: 通道ID
            data: 数据列表，包含相位和幅值数据
            header_info: 头部信息，包含数据点数等元数据
        """
        try:
            # 从header_info中获取数据点数
            points_num = header_info.get('points_num', len(data) if data else 0)
            logger.debug(f"从多进程系统通道{channel_id}接收到{points_num}点数据")
            
            # 将数据转换为numpy数组格式，以兼容原有的数据处理逻辑
            if data and len(data) > 0:
                data_array = np.array(data, dtype=np.complex128)
                # 复用现有的数据处理逻辑
                self._on_data_received(data_array, points_num)
            else:
                logger.warning(f"通道{channel_id}接收到空数据")
                
        except Exception as e:
            logger.error(f"处理多进程数据时发生错误: {e}")
            self.status_bar.showMessage(f"数据处理错误: {str(e)}", 5000)

    def _on_multiprocess_error(self, error_msg: str):
        """
        处理多进程系统错误
        
        Args:
            error_msg: 错误消息
        """
        logger.error(f"多进程系统错误: {error_msg}")
        
        # 在状态栏显示错误信息
        self.status_bar.showMessage(f"多进程系统错误: {error_msg}", 10000)
        
        # 如果是严重错误，可能需要停止相关工作器或重置系统
        if "严重" in error_msg or "fatal" in error_msg.lower():
            logger.critical(f"检测到严重错误，可能需要重启系统: {error_msg}")
            # 可以在这里添加自动恢复逻辑
            try:
                # 停止数据处理工作器以防止进一步的错误
                if hasattr(self, 'data_process_worker1') and self.data_process_worker1:
                    if self.data_process_worker1.isRunning():
                        self.data_process_worker1.stop()
                        
                if hasattr(self, 'data_process_worker2') and self.data_process_worker2:
                    if self.data_process_worker2.isRunning():
                        self.data_process_worker2.stop()
                        
                logger.info("已停止数据处理工作器以响应严重错误")
                
            except Exception as e:
                logger.error(f"处理严重错误时发生异常: {e}")
        
        # 更新UI状态以反映错误状态
        try:
            self.update_system_status()
        except Exception as e:
            logger.error(f"更新系统状态时发生错误: {e}")

    def _on_server_started(self, host, port):
        self.status_bar.showMessage(f"TCP服务器已启动，监听 {host}:{port}")

    def _on_server_error(self, error: str):
        self.status_bar.showMessage(f"TCP服务器错误: {error}")

    def _on_client_connected(self, client_info: str):
        self.status_bar.showMessage(f"客户端已连接: {client_info}", 3000)

    def _on_client_disconnected(self, client_info: str):
        self.status_bar.showMessage(f"客户端已断开连接: {client_info}", 3000)

    # ==============================================
    # 双通道Worker槽函数
    # ==============================================

    # 通道1音频Worker槽函数
    def _on_audio_error_ch1(self, error_msg: str):
        """处理通道1音频错误"""
        logger.error(f"通道1音频错误: {error_msg}")
        self.status_bar.showMessage(f"通道1音频错误: {error_msg}", 5000)

    def _on_audio_latency_ch1(self, latency: float):
        """处理通道1音频延迟更新"""
        logger.debug(f"通道1音频延迟: {latency*1000:.1f}ms")

    # 通道2音频Worker槽函数
    def _on_audio_error_ch2(self, error_msg: str):
        """处理通道2音频错误"""
        logger.error(f"通道2音频错误: {error_msg}")
        self.status_bar.showMessage(f"通道2音频错误: {error_msg}", 5000)

    def _on_audio_latency_ch2(self, latency: float):
        """处理通道2音频延迟更新"""
        logger.debug(f"通道2音频延迟: {latency*1000:.1f}ms")

    # 通道1数据处理Worker槽函数
    def _on_amplitude_data_ready_ch1(self, data):
        """处理通道1幅值数据"""
        if hasattr(self, "amplitude_chart1"):
            self.amplitude_chart1.update_data(data)

    def _on_waterfall_data_ready_ch1(self, data):
        """处理通道1短时能量数据"""
        if hasattr(self, "short_time_energy_chart1"):
            plot_config = self.config_manager.plot_config
            self.short_time_energy_chart1.update_data(
                data, levels=(0, plot_config.ste_max)
            )

    def _on_spectrum_data_ready_ch1(self, data):
        """处理通道1频谱数据"""
        if (
            hasattr(self, "spectrum_waterfall_chart1")
            and self.stacked_widget.currentIndex() == 0
            and self.waterfall_tabs1.currentIndex() == 1
        ):
            plot_config = self.config_manager.plot_config
            _, y, z = data
            y_values = np.round(y[0], decimals=1)
            self.spectrum_waterfall_chart1.update_data(
                z, y_values=y_values, levels=(0, plot_config.spectrum_max)
            )

    def _on_waveform_data_ready_ch1(self, data):
        """处理通道1波形数据"""
        # 播放音频（通道1）
        if self.audio_on and self.audio_worker1:
            self.audio_worker1.update_data(data)
        # 更新波形图
        if hasattr(self, "waveform_chart1"):
            self.waveform_chart1.set_data(data)

    def _on_single_spectrum_data_ready_ch1(self, data):
        """处理通道1单点频谱数据"""
        if hasattr(self, "spectrum_chart1") and self.stacked_widget.currentIndex() == 1:
            self.spectrum_chart1.update_data(data)

    def _on_phase_data_ready_ch1(
        self, phase_unmodified: np.ndarray, phase_unwrap: np.ndarray
    ):
        """处理通道1相位数据"""
        logger.debug(f"通道1相位数据已准备")

        # 存储功能
        storage_config = self.config_manager.store_config
        if (
            storage_config.enabled
            and self.storage_worker1
            and self.storage_worker1.isRunning()
        ):
            self.storage_worker1.set_data(phase_unwrap, self.peaks_result1)

        # 网络传输功能
        network_config = self.config_manager.network_config
        if (
            network_config.enabled
            and self.network_worker1
            and self.network_worker1.isRunning()
        ):
            self.network_worker1.set_data(phase_unwrap, self.peaks_result1)

    # 通道2数据处理Worker槽函数
    def _on_amplitude_data_ready_ch2(self, data):
        """处理通道2幅值数据"""
        if hasattr(self, "amplitude_chart2"):
            self.amplitude_chart2.update_data(data)

    def _on_waterfall_data_ready_ch2(self, data):
        """处理通道2短时能量数据"""
        if hasattr(self, "short_time_energy_chart2"):
            plot_config = self.config_manager.plot_config
            self.short_time_energy_chart2.update_data(
                data, levels=(0, plot_config.ste_max)
            )

    def _on_spectrum_data_ready_ch2(self, data):
        """处理通道2频谱数据"""
        if (
            hasattr(self, "spectrum_waterfall_chart2")
            and self.stacked_widget.currentIndex() == 0
            and self.waterfall_tabs2.currentIndex() == 1
        ):
            plot_config = self.config_manager.plot_config
            _, y, z = data
            y_values = np.round(y[0], decimals=1)
            self.spectrum_waterfall_chart2.update_data(
                z, y_values=y_values, levels=(0, plot_config.spectrum_max)
            )

    def _on_waveform_data_ready_ch2(self, data):
        """处理通道2波形数据"""
        # 播放音频（通道2）
        if self.audio_on and self.audio_worker2:
            self.audio_worker2.update_data(data)
        # 更新波形图
        if hasattr(self, "waveform_chart2"):
            self.waveform_chart2.set_data(data)

    def _on_single_spectrum_data_ready_ch2(self, data):
        """处理通道2单点频谱数据"""
        if hasattr(self, "spectrum_chart2") and self.stacked_widget.currentIndex() == 1:
            self.spectrum_chart2.update_data(data)

    def _on_phase_data_ready_ch2(
        self, phase_unmodified: np.ndarray, phase_unwrap: np.ndarray
    ):
        """处理通道2相位数据"""
        logger.debug(f"通道2相位数据已准备")

        # 存储功能
        storage_config = self.config_manager.store_config
        if (
            storage_config.enabled
            and self.storage_worker2
            and self.storage_worker2.isRunning()
        ):
            self.storage_worker2.set_data(phase_unwrap, self.peaks_result2)

        # 网络传输功能
        network_config = self.config_manager.network_config
        if (
            network_config.enabled
            and self.network_worker2
            and self.network_worker2.isRunning()
        ):
            self.network_worker2.set_data(phase_unwrap, self.peaks_result2)

    # 通道1存储Worker槽函数
    def _on_save_started_ch1(self, file_path: str):
        """处理通道1开始保存"""
        logger.info(f"通道1开始保存数据到: {file_path}")
        self.status_bar.showMessage(f"通道1开始保存: {file_path}", 2000)

    def _on_save_completed_ch1(self, file_path: str, elapsed_time: float):
        """处理通道1保存完成"""
        logger.info(f"通道1数据保存完成: {file_path}, 耗时: {elapsed_time:.2f}秒")
        self.status_bar.showMessage(f"通道1保存完成: {file_path}", 3000)

    def _on_save_error_ch1(self, error_msg: str):
        """处理通道1保存错误"""
        logger.error(f"通道1保存错误: {error_msg}")
        self.status_bar.showMessage(f"通道1保存错误: {error_msg}", 5000)

    # 通道2存储Worker槽函数
    def _on_save_started_ch2(self, file_path: str):
        """处理通道2开始保存"""
        logger.info(f"通道2开始保存数据到: {file_path}")
        self.status_bar.showMessage(f"通道2开始保存: {file_path}", 2000)

    def _on_save_completed_ch2(self, file_path: str, elapsed_time: float):
        """处理通道2保存完成"""
        logger.info(f"通道2数据保存完成: {file_path}, 耗时: {elapsed_time:.2f}秒")
        self.status_bar.showMessage(f"通道2保存完成: {file_path}", 3000)

    def _on_save_error_ch2(self, error_msg: str):
        """处理通道2保存错误"""
        logger.error(f"通道2保存错误: {error_msg}")
        self.status_bar.showMessage(f"通道2保存错误: {error_msg}", 5000)

    # 通道1网络Worker槽函数
    def _on_server_started_ch1(self, host, port):
        """处理通道1TCP服务器启动"""
        logger.info(f"通道1TCP服务器已启动，监听 {host}:{port}")
        self.status_bar.showMessage(f"通道1TCP服务器已启动，监听 {host}:{port}")

    def _on_server_error_ch1(self, error: str):
        """处理通道1TCP服务器错误"""
        logger.error(f"通道1TCP服务器错误: {error}")
        self.status_bar.showMessage(f"通道1TCP服务器错误: {error}")

    def _on_client_connected_ch1(self, client_info: str):
        """处理通道1客户端连接"""
        logger.info(f"通道1客户端已连接: {client_info}")
        self.status_bar.showMessage(f"通道1客户端已连接: {client_info}", 3000)

    def _on_client_disconnected_ch1(self, client_info: str):
        """处理通道1客户端断开连接"""
        logger.info(f"通道1客户端已断开连接: {client_info}")
        self.status_bar.showMessage(f"通道1客户端已断开连接: {client_info}", 3000)

    # 通道2网络Worker槽函数
    def _on_server_started_ch2(self, host, port):
        """处理通道2TCP服务器启动"""
        logger.info(f"通道2TCP服务器已启动，监听 {host}:{port}")
        self.status_bar.showMessage(f"通道2TCP服务器已启动，监听 {host}:{port}")

    def _on_server_error_ch2(self, error: str):
        """处理通道2TCP服务器错误"""
        logger.error(f"通道2TCP服务器错误: {error}")
        self.status_bar.showMessage(f"通道2TCP服务器错误: {error}")

    def _on_client_connected_ch2(self, client_info: str):
        """处理通道2客户端连接"""
        logger.info(f"通道2客户端已连接: {client_info}")
        self.status_bar.showMessage(f"通道2客户端已连接: {client_info}", 3000)

    def _on_client_disconnected_ch2(self, client_info: str):
        """处理通道2客户端断开连接"""
        logger.info(f"通道2客户端已断开连接: {client_info}")
        self.status_bar.showMessage(f"通道2客户端已断开连接: {client_info}", 3000)

    def _on_channel_tab_changed(self, index: int):
        """处理多视图通道Tab切换"""
        try:
            channel_id = index + 1  # Tab索引转换为通道ID (0->1, 1->2)
            if self.multiprocess_system and self.multiprocess_system.is_initialized:
                success = self.multiprocess_system.switch_channel(channel_id)
                if success:
                    logger.info(f"多视图切换到通道 {channel_id}")
                else:
                    logger.warning(f"多视图通道切换失败: 通道 {channel_id}")
        except Exception as e:
            logger.error(f"多视图通道Tab切换异常: {str(e)}")

    def _on_single_channel_tab_changed(self, index: int):
        """处理单点视图通道Tab切换"""
        try:
            channel_id = index + 1  # Tab索引转换为通道ID (0->1, 1->2)
            if self.multiprocess_system and self.multiprocess_system.is_initialized:
                success = self.multiprocess_system.switch_channel(channel_id)
                if success:
                    logger.info(f"单点视图切换到通道 {channel_id}")
                else:
                    logger.warning(f"单点视图通道切换失败: 通道 {channel_id}")
        except Exception as e:
            logger.error(f"单点视图通道Tab切换异常: {str(e)}")
