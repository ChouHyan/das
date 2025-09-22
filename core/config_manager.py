#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
全局配置管理模块
负责管理所有配置项，包括采集配置、信号处理配置、数据保存配置等
提供配置的加载、保存、修改和通知功能
使用 QSettings 进行配置持久化
"""

from dataclasses import asdict, dataclass
from enum import Enum, auto
from typing import Any, Dict, List, Optional, Set, Union

from PySide6.QtCore import QObject, QSettings, Signal

from utils.annotation import singleton
from utils.logger import get_logger

logger = get_logger(__name__)


class ConfigType(Enum):
    """配置类型枚举"""

    COLLECT = auto()  # 采集配置
    SIGNAL = auto()  # 信号处理配置
    STORE = auto()  # 数据保存配置
    PLOT = auto()  # 绘图配置
    NETWORK = auto()  # 网络配置


@dataclass
class CollectConfig:
    """采集配置数据类"""

    ch: int = 1  # 采集通道

    point_num_per_scan: int = 2048  # 采集点数
    scan_rate: int = 2000  # 扫描速率 (Hz)
    pulse_width: int = 20  # 脉冲宽度 (ns)
    upload_data_rate: int = 2  # 上传数据速率

    work_mode: str = "弱光栅"  # 工作模式
    fbg_length: int = 3  # 光栅长度 (m)
    peak_threshold: int = 1000  # 寻峰阈值
    group_count: int = 15  # 优选法分组长度
    phase_mode: int = 1  # 相位计算模式: 1=相位率, 2=相位


@dataclass
class SignalConfig:
    """信号处理配置数据类"""

    ste_freq_low: int = 4  # 短时能量频率下限 (Hz)
    ste_freq_high: int = 500  # 短时能量频率上限 (Hz)


@dataclass
class StoreConfig:
    """数据保存配置数据类"""

    enabled: bool = False  # 是否开启数据保存
    save_directory: str = "data"  # 数据保存位置
    save_interval: int = 1  # 保存时间间隔 (s)
    dir_reserve_free_size: int = 10  # 数据保存目录保留大小 (GB)


@dataclass
class PlotConfig:
    """绘图配置数据类"""

    ste_max: float = 1.0  # 短时能量瀑布图上限
    ste_waterfall_lines: int = 20  # 短时能量瀑布图累积数据条数
    spectrum_max: float = 1.0  # 频谱图上限
    waveform_auto_range: bool = True  # 单点波形图自动范围
    waveform_max: float = 1.0  # 单点波形图上限
    waveform_min: float = -1.0  # 单点波形图下限
    waveform_window_t: float = 5  # 单点波形图窗口时间 (s)
    single_spectrum_auto_range: bool = True  # 单点频谱图自动范围
    single_spectrum_max: float = 30  # 单点频谱图上限
    single_spectrum_min: float = -120  # 单点频谱图下限


@dataclass
class NetworkConfig:
    """网络配置"""

    enabled: bool = False
    host: str = "0.0.0.0"
    port: int = 50051
    auto_reconnect: bool = True
    reconnect_interval: int = 5  # 秒


@dataclass
class Config:
    """配置数据类"""

    collect: CollectConfig
    signal: SignalConfig
    store: StoreConfig
    plot: PlotConfig
    network: NetworkConfig


@singleton
class ConfigManager(QObject):
    """全局配置管理类

    负责管理系统所有配置，包括：
    1. 采集配置 (CollectConfig)
    2. 信号处理配置 (SignalConfig)
    3. 数据保存配置 (StoreConfig)
    4. 绘图配置 (PlotConfig)
    5. 网络配置 (NetworkConfig)

    使用 QSettings 进行配置的持久化存储
    当配置发生变化时，会自动保存并发出相应信号
    """

    # 定义信号
    config_changed = Signal(ConfigType)  # 配置变更信号，参数为配置类型

    def __init__(self) -> None:
        """初始化配置管理器"""
        super().__init__()

        # 初始化 QSettings
        self.settings = QSettings("DAS", "DASClient")

        # 初始化配置
        self._collect_config = CollectConfig()
        self._signal_config = SignalConfig()
        self._store_config = StoreConfig()
        self._plot_config = PlotConfig()
        self._network_config = NetworkConfig()

        # 记录已更改但尚未保存的配置类型
        self._dirty_configs: Set[ConfigType] = set()

        # 加载配置
        self.load_config()

    def _get_type_for_settings(self, value):
        """获取用于 QSettings 的类型参数

        参数:
            value: 要存储的值

        返回:
            QSettings 支持的类型参数
        """
        if isinstance(value, bool):
            return bool
        elif isinstance(value, int):
            return int
        elif isinstance(value, float):
            return float
        elif isinstance(value, str):
            return str
        elif isinstance(value, Enum):
            # 对于枚举类型，我们存储其整数值
            return int
        else:
            # 对于不支持的类型，存储其字符串表示
            return str

    def _get_value_for_settings(self, value):
        """将值转换为 QSettings 可存储的形式

        参数:
            value: 要存储的值

        返回:
            转换后的值
        """
        if isinstance(value, Enum):
            # 对于枚举类型，存储其整数值
            return value.value
        else:
            # 其他类型直接返回
            return value

    def _set_field_value(self, obj, field_name, field_value, stored_value):
        """设置字段值，处理特殊类型

        参数:
            obj: 要设置字段的对象
            field_name: 字段名
            field_value: 原始字段值
            stored_value: 从 QSettings 获取的值
        """
        if isinstance(field_value, Enum):
            # 对于枚举类型，尝试多种方式转换
            enum_cls = type(field_value)
            try:
                # 先尝试直接使用值作为枚举成员
                if isinstance(stored_value, int):
                    try:
                        enum_value = enum_cls(stored_value)
                        setattr(obj, field_name, enum_value)
                        return
                    except ValueError:
                        # 如果失败，尝试使用枚举值列表
                        pass

                # 如果上述方法失败，尝试使用值的索引
                enum_values = list(enum_cls)
                if 0 <= stored_value < len(enum_values):
                    enum_value = enum_values[stored_value]
                    setattr(obj, field_name, enum_value)
                    return

                # 如果都失败，保留原值，并记录日志
                logger.warning(
                    f"将值 {stored_value} 转换为枚举 {enum_cls.__name__} 失败"
                )
                setattr(obj, field_name, field_value)
            except Exception as e:
                # 捕获所有异常，确保不会中断加载过程
                logger.error(f"处理枚举值时出错: {e}")
                setattr(obj, field_name, field_value)
        else:
            # 对于其他类型，直接设置
            setattr(obj, field_name, stored_value)

    def load_config(self) -> bool:
        """从 QSettings 加载配置

        返回:
            是否成功加载配置
        """
        try:
            # 加载采集配置
            self.settings.beginGroup("collect")
            for field_name, field_value in asdict(self._collect_config).items():
                type_param = self._get_type_for_settings(field_value)
                stored_value = self.settings.value(field_name, field_value, type_param)
                self._set_field_value(
                    self._collect_config, field_name, field_value, stored_value
                )
            self.settings.endGroup()

            # 加载信号处理配置
            self.settings.beginGroup("signal")
            for field_name, field_value in asdict(self._signal_config).items():
                type_param = self._get_type_for_settings(field_value)
                stored_value = self.settings.value(field_name, field_value, type_param)
                self._set_field_value(
                    self._signal_config,
                    field_name,
                    field_value,
                    stored_value,
                )
            self.settings.endGroup()

            # 加载数据存储配置
            self.settings.beginGroup("store")
            for field_name, field_value in asdict(self._store_config).items():
                type_param = self._get_type_for_settings(field_value)
                stored_value = self.settings.value(field_name, field_value, type_param)
                self._set_field_value(
                    self._store_config, field_name, field_value, stored_value
                )
            self.settings.endGroup()

            # 加载绘图配置
            self.settings.beginGroup("plot")
            for field_name, field_value in asdict(self._plot_config).items():
                type_param = self._get_type_for_settings(field_value)
                stored_value = self.settings.value(field_name, field_value, type_param)
                self._set_field_value(
                    self._plot_config, field_name, field_value, stored_value
                )
            self.settings.endGroup()

            # 加载网络配置
            self.settings.beginGroup("network")
            for field_name, field_value in asdict(self._network_config).items():
                type_param = self._get_type_for_settings(field_value)
                stored_value = self.settings.value(field_name, field_value, type_param)
                self._set_field_value(
                    self._network_config, field_name, field_value, stored_value
                )
            self.settings.endGroup()

            logger.info("已从 QSettings 加载配置")
            return True

        except Exception as e:
            logger.error(f"加载配置失败: {e}")
            return False

    def save_config(self, config_types: Optional[List[ConfigType]] = None) -> bool:
        """保存配置到 QSettings

        参数:
            config_types: 要保存的配置类型列表，如果为None则保存所有配置

        返回:
            是否成功保存配置
        """
        # 如果未指定配置类型，则保存所有配置
        if config_types is None:
            types_to_save = list(ConfigType)
        else:
            types_to_save = config_types

        try:
            # 保存采集配置
            if ConfigType.COLLECT in types_to_save:
                self.settings.beginGroup("collect")
                for field_name, field_value in asdict(self._collect_config).items():
                    # 将值转换为可存储的形式
                    converted_value = self._get_value_for_settings(field_value)
                    self.settings.setValue(field_name, converted_value)
                self.settings.endGroup()
                if ConfigType.COLLECT in self._dirty_configs:
                    self._dirty_configs.remove(ConfigType.COLLECT)

            # 保存信号处理配置
            if ConfigType.SIGNAL in types_to_save:
                self.settings.beginGroup("signal")
                for field_name, field_value in asdict(self._signal_config).items():
                    # 将值转换为可存储的形式
                    converted_value = self._get_value_for_settings(field_value)
                    self.settings.setValue(field_name, converted_value)
                self.settings.endGroup()
                if ConfigType.SIGNAL in self._dirty_configs:
                    self._dirty_configs.remove(ConfigType.SIGNAL)

            # 保存数据存储配置
            if ConfigType.STORE in types_to_save:
                self.settings.beginGroup("store")
                for field_name, field_value in asdict(self._store_config).items():
                    # 将值转换为可存储的形式
                    converted_value = self._get_value_for_settings(field_value)
                    self.settings.setValue(field_name, converted_value)
                self.settings.endGroup()
                if ConfigType.STORE in self._dirty_configs:
                    self._dirty_configs.remove(ConfigType.STORE)

            # 保存绘图配置
            if ConfigType.PLOT in types_to_save:
                self.settings.beginGroup("plot")
                for field_name, field_value in asdict(self._plot_config).items():
                    # 将值转换为可存储的形式
                    converted_value = self._get_value_for_settings(field_value)
                    self.settings.setValue(field_name, converted_value)
                self.settings.endGroup()
                if ConfigType.PLOT in self._dirty_configs:
                    self._dirty_configs.remove(ConfigType.PLOT)

            # 保存网络配置
            if ConfigType.NETWORK in types_to_save:
                self.settings.beginGroup("network")
                for field_name, field_value in asdict(self._network_config).items():
                    # 将值转换为可存储的形式
                    converted_value = self._get_value_for_settings(field_value)
                    self.settings.setValue(field_name, converted_value)
                self.settings.endGroup()
                if ConfigType.NETWORK in self._dirty_configs:
                    self._dirty_configs.remove(ConfigType.NETWORK)

            # 同步到存储
            self.settings.sync()

            logger.info("已保存配置到 QSettings")
            return True

        except Exception as e:
            logger.error(f"保存配置失败: {e}")
            return False

    @property
    def collect_config(self) -> CollectConfig:
        """获取采集配置"""
        return self._collect_config

    @collect_config.setter
    def collect_config(self, config: CollectConfig) -> None:
        """设置采集配置

        参数:
            config: 新的采集配置
        """
        self._collect_config = config
        self._dirty_configs.add(ConfigType.COLLECT)
        self.save_config([ConfigType.COLLECT])
        self.config_changed.emit(ConfigType.COLLECT)

    def update_collect_config(self, **kwargs) -> None:
        """更新采集配置的特定字段

        参数:
            **kwargs: 需要更新的字段名和值
        """
        for key, value in kwargs.items():
            if hasattr(self._collect_config, key):
                setattr(self._collect_config, key, value)
            else:
                logger.warning(f"采集配置中不存在字段: {key}")

        self._dirty_configs.add(ConfigType.COLLECT)
        self.save_config([ConfigType.COLLECT])
        self.config_changed.emit(ConfigType.COLLECT)

    @property
    def signal_config(self) -> SignalConfig:
        """获取信号处理配置"""
        return self._signal_config

    @signal_config.setter
    def signal_config(self, config: SignalConfig) -> None:
        """设置信号处理配置

        参数:
            config: 新的信号处理配置
        """
        self._signal_config = config
        self._dirty_configs.add(ConfigType.SIGNAL)
        self.save_config([ConfigType.SIGNAL])
        self.config_changed.emit(ConfigType.SIGNAL)

    def update_signal_config(self, **kwargs) -> None:
        """更新信号处理配置的特定字段

        参数:
            **kwargs: 需要更新的字段名和值
        """
        for key, value in kwargs.items():
            if hasattr(self._signal_config, key):
                setattr(self._signal_config, key, value)
            else:
                logger.warning(f"信号处理配置中不存在字段: {key}")

        self._dirty_configs.add(ConfigType.SIGNAL)
        self.save_config([ConfigType.SIGNAL])
        self.config_changed.emit(ConfigType.SIGNAL)

    @property
    def store_config(self) -> StoreConfig:
        """获取数据保存配置"""
        return self._store_config

    @store_config.setter
    def store_config(self, config: StoreConfig) -> None:
        """设置数据保存配置

        参数:
            config: 新的数据保存配置
        """
        self._store_config = config
        self._dirty_configs.add(ConfigType.STORE)
        self.save_config([ConfigType.STORE])
        self.config_changed.emit(ConfigType.STORE)

    def update_store_config(self, **kwargs) -> None:
        """更新数据保存配置的特定字段

        参数:
            **kwargs: 需要更新的字段名和值
        """
        for key, value in kwargs.items():
            if hasattr(self._store_config, key):
                setattr(self._store_config, key, value)
            else:
                logger.warning(f"数据保存配置中不存在字段: {key}")

        self._dirty_configs.add(ConfigType.STORE)
        self.save_config([ConfigType.STORE])
        self.config_changed.emit(ConfigType.STORE)

    @property
    def plot_config(self) -> PlotConfig:
        """获取绘图配置"""
        return self._plot_config

    @plot_config.setter
    def plot_config(self, config: PlotConfig) -> None:
        """设置绘图配置

        参数:
            config: 新的绘图配置
        """
        self._plot_config = config
        self._dirty_configs.add(ConfigType.PLOT)
        self.save_config([ConfigType.PLOT])
        self.config_changed.emit(ConfigType.PLOT)

    def update_plot_config(self, **kwargs) -> None:
        """更新绘图配置的特定字段

        参数:
            **kwargs: 需要更新的字段名和值
        """
        for key, value in kwargs.items():
            if hasattr(self._plot_config, key):
                setattr(self._plot_config, key, value)
            else:
                logger.warning(f"绘图配置中不存在字段: {key}")

        self._dirty_configs.add(ConfigType.PLOT)
        self.save_config([ConfigType.PLOT])
        self.config_changed.emit(ConfigType.PLOT)

    @property
    def network_config(self) -> NetworkConfig:
        """获取网络配置"""
        return self._network_config

    @network_config.setter
    def network_config(self, config: NetworkConfig) -> None:
        """设置网络配置

        参数:
            config: 新的网络配置
        """
        self._network_config = config
        self._dirty_configs.add(ConfigType.NETWORK)
        self.save_config([ConfigType.NETWORK])
        self.config_changed.emit(ConfigType.NETWORK)

    def update_network_config(self, **kwargs) -> None:
        """更新网络配置的特定字段

        参数:
            **kwargs: 需要更新的字段名和值
        """
        for key, value in kwargs.items():
            if hasattr(self._network_config, key):
                setattr(self._network_config, key, value)
            else:
                logger.warning(f"网络配置中不存在字段: {key}")

        self._dirty_configs.add(ConfigType.NETWORK)
        self.save_config([ConfigType.NETWORK])
        self.config_changed.emit(ConfigType.NETWORK)

    def get_all_configs(self) -> Dict[str, Any]:
        """获取所有配置

        返回:
            所有配置的字典
        """
        return {
            "collect": asdict(self._collect_config),
            "signal": asdict(self._signal_config),
            "store": asdict(self._store_config),
            "plot": asdict(self._plot_config),
            "network": asdict(self._network_config),
        }

    def reset_to_defaults(self, config_type: Optional[ConfigType] = None) -> None:
        """重置配置到默认值

        参数:
            config_type: 要重置的配置类型，如果为None则重置所有配置
        """
        if config_type is None or config_type == ConfigType.COLLECT:
            self._collect_config = CollectConfig()
            self._dirty_configs.add(ConfigType.COLLECT)
            self.config_changed.emit(ConfigType.COLLECT)

        if config_type is None or config_type == ConfigType.SIGNAL:
            self._signal_config = SignalConfig()
            self._dirty_configs.add(ConfigType.SIGNAL)
            self.config_changed.emit(ConfigType.SIGNAL)

        if config_type is None or config_type == ConfigType.STORE:
            self._store_config = StoreConfig()
            self._dirty_configs.add(ConfigType.STORE)
            self.config_changed.emit(ConfigType.STORE)

        if config_type is None or config_type == ConfigType.PLOT:
            self._plot_config = PlotConfig()
            self._dirty_configs.add(ConfigType.PLOT)
            self.config_changed.emit(ConfigType.PLOT)

        if config_type is None or config_type == ConfigType.NETWORK:
            self._network_config = NetworkConfig()
            self._dirty_configs.add(ConfigType.NETWORK)
            self.config_changed.emit(ConfigType.NETWORK)

        # 保存更改的配置
        self.save_config(list(self._dirty_configs))
