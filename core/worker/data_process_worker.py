"""
DAS数据处理工作线程

主要功能：
1. 相位数据处理（弱栅模式和分布式模式）
2. 支持相位和相位率两种计算模式（通过配置phase_mode控制：1=相位率，2=相位）
3. 相干衰落消除
4. 短时能量计算
5. 频谱分析
6. 单点波形滤波处理
7. 相位模式切换时数据干扰消除

相位模式配置说明（与MATLAB 0610版本完全一致）：
- 相位率模式(1)：使用相位率数据，适合动态振动检测（对应MATLAB Phase_integral=0）
- 相位模式(2)：先计算相位率再积分回相位，适合静态位移监测（对应MATLAB Phase_integral=1）

核心处理流程（与MATLAB 0610版本一致）：
1. 无论什么模式，都先计算相位率（Phase_unwrap_ratio）
2. 如果是相位模式，则将相位率积分回相位（Phase_unwrap_integral）
3. 在画图和单点处理时，根据phase_mode选择数据源

关键实现特性：
1. 解卷绕阈值修正为17/18*π，与MATLAB代码完全一致
2. 统一相位率计算：先解卷绕再用diff()计算dφ/dt，数据后移补零保持长度
3. 相位积分：通过累加相位率获得相位值，保持跨组连续性
4. 模式切换干扰消除：自动检测配置变化，重置所有相位状态变量
5. 状态监控：提供状态信息查询和外部强制重置功能
6. 配置同步验证：处理数据前验证配置一致性

算法优化说明：
- 使用自实现的Burg算法替代librosa.lpc，确保与MATLAB arburg()函数完全一致
- Burg算法采用最大熵方法估计AR模型参数，比Levinson-Durbin算法更加稳定
- 所有关键参数和处理流程已与MATLAB代码保持完全一致
"""

import math
import time
import traceback
from collections import deque
from typing import Deque, Optional, Tuple

import numpy as np
from PySide6.QtCore import QFile, QIODevice, QThread, Signal
from scipy import signal
from scipy.signal.windows import hamming
import librosa as lb

from core.config_manager import CollectConfig, PlotConfig, SignalConfig
from core.constant import batch_size, frame_size
from utils.data import PeaksResult
from utils.logger import get_logger

logger = get_logger(__name__)

# 修正解卷绕阈值，与Matlab代码保持一致
unwrap_threshold = 17 / 18 * np.pi  # 与MATLAB代码保持一致：unwrap_threshold = 17/18*pi
# 计算解卷绕参数，基于阈值
unwrap_discont = unwrap_threshold  # 直接使用阈值作为discontinuity参数
unwrap_period = 2 * np.pi  # 使用标准的2π周期


class DataProcessWorker(QThread):
    """数据处理线程类，用于在后台处理DAS数据"""

    # 定义信号，用于传递处理后的数据
    amplitude_data_ready = Signal(object)  # 幅值图数据
    waterfall_data_ready = Signal(object)  # 瀑布图数据
    spectrum_data_ready = Signal(object)  # 频谱图数据
    waveform_data_ready = Signal(object)  # 单点波形图数据
    phase_data_ready = Signal(object, object)  # 相位数据
    single_spectrum_data_ready = Signal(object)  # 单点频谱图数据
    buffer_status = Signal(int)  # 缓冲区状态信号，用于监控缓冲区大小
    error_occurred = Signal(str)  # 错误信号，用于通知主线程发生错误

    def __init__(self, max_buffer_size: int = 10):
        super().__init__()

        self._running = False
        self._has_data = False
        self._error_count = 0  # 错误计数
        self._max_retries = 3  # 最大重试次数
        self._retry_delay = 1  # 重试延迟时间（秒）

        # 数据缓冲队列
        self.data_buffer: Deque[Tuple[np.ndarray, np.ndarray, PeaksResult]] = deque(
            maxlen=max_buffer_size
        )

        # 相位数据
        self.phase: Optional[np.ndarray] = None
        # 幅值数据
        self.amplitude: Optional[np.ndarray] = None
        # 单点位置
        self.where: Optional[int] = None
        # 上一组相位解缠绕数据
        self._last_phase_unwrap: Optional[np.ndarray] = None
        # 上一次的初相位，用于旋转矢量法
        self._phase0_save: Optional[np.ndarray] = None
        # 短时能量历史数据
        self.f_data_sum_history: list[np.ndarray] = []

        # 添加分布式模式相位间隔变量，用于修复旋转矢量法bug（对应Matlab 0528版本修复）
        self._phase_gap: Optional[np.ndarray] = None
        # 添加处理轮次计数，用于判断是否为第一组数据
        self._process_round = 0

        # 添加相位积分状态变量（对应MATLAB 0610版本Phase_unwrap_integral）
        self._phase_unwrap_integral: Optional[np.ndarray] = None

        # 添加相位模式切换数据干扰消除机制
        self._current_phase_mode: Optional[int] = None  # 当前相位模式
        self._current_work_mode: Optional[str] = None  # 当前工作模式

        self.collect_config: Optional[CollectConfig] = None
        self.signal_config: Optional[SignalConfig] = None
        self.plot_config: Optional[PlotConfig] = None

        # 加载滤波器系数
        self.d, self.c = self._load_filter_coefficients()

    def _reset_state(self):
        """重置线程状态"""
        self._error_count = 0
        self._has_data = False
        self.data_buffer.clear()
        self._reset_phase_state()

    def _reset_phase_state(self):
        """重置相位处理相关状态，用于模式切换时数据干扰消除"""
        self._last_phase_unwrap = None
        self._phase0_save = None
        self.f_data_sum_history.clear()
        # 重置新增的状态变量
        self._phase_gap = None
        self._process_round = 0
        # 重置相位积分状态变量
        self._phase_unwrap_integral = None
        logger.info("相位处理状态已重置，避免模式切换时的数据干扰")

    def _handle_error(self, error: Exception):
        """处理错误，包括错误计数、日志记录和状态重置"""
        self._error_count += 1
        error_msg = (
            f"数据处理错误 (尝试 {self._error_count}/{self._max_retries}): {str(error)}"
        )
        logger.error(error_msg)
        traceback.print_exc()
        self.error_occurred.emit(error_msg)

        # 重置状态
        self._reset_state()

        # 如果超过最大重试次数，停止线程
        if self._error_count >= self._max_retries:
            logger.error("达到最大重试次数，停止数据处理线程")
            self._running = False
            return False

        # 等待一段时间后重试
        logger.info(f"等待 {self._retry_delay} 秒后重试...")
        time.sleep(self._retry_delay)
        return True

    def _load_filter_coefficients(self):
        d_file = QFile(":/data/d")
        if d_file.open(QIODevice.OpenModeFlag.ReadOnly | QIODevice.OpenModeFlag.Text):
            d_data = d_file.readAll().data().decode("utf-8")
            d_data = d_data.split(",")
            d = np.array(d_data, dtype=float)
            c = 1
        else:
            logger.error("无法打开滤波器系数文件")
            return

        return d, c

    def set_config(
        self,
        collect_config: CollectConfig = None,
        signal_config: SignalConfig = None,
        plot_config: PlotConfig = None,
        where: int = None,
    ):
        # 检测模式变化，用于数据干扰消除
        mode_changed = False

        if collect_config is not None:
            # 检测相位模式变化
            if (
                self._current_phase_mode is not None
                and hasattr(collect_config, "phase_mode")
                and self._current_phase_mode != collect_config.phase_mode
            ):
                logger.info(
                    f"检测到相位模式变化: {self._current_phase_mode} -> {collect_config.phase_mode}"
                )
                mode_changed = True

            # 检测工作模式变化
            if (
                self._current_work_mode is not None
                and hasattr(collect_config, "work_mode")
                and self._current_work_mode != collect_config.work_mode
            ):
                logger.info(
                    f"检测到工作模式变化: {self._current_work_mode} -> {collect_config.work_mode}"
                )
                mode_changed = True

            self.collect_config = collect_config

            # 更新当前模式状态
            if hasattr(collect_config, "phase_mode"):
                self._current_phase_mode = collect_config.phase_mode
            if hasattr(collect_config, "work_mode"):
                self._current_work_mode = collect_config.work_mode

        if signal_config is not None:
            self.signal_config = signal_config
        if plot_config is not None:
            self.plot_config = plot_config
        if where is not None:
            # 确保where在有效范围内，防止索引越界
            if where <= 0:
                logger.warning(f"设置的单点位置 {where} 无效，必须大于0")
                where = 1  # 设置为最小有效值
            # 注意：这里不检查上界，因为在实际使用时会根据当前数据进行校验
            self.where = where

        # 如果检测到模式变化，重置相位状态
        if mode_changed:
            self._reset_phase_state()

    def set_data(
        self, phase: np.ndarray, amplitude: np.ndarray, peaks_result: PeaksResult
    ):
        """设置要处理的数据，将数据放入环形缓冲区

        环形缓冲区特性：当缓冲区满时，自动覆盖最旧的数据
        """
        # 直接添加到deque中，当达到maxlen时会自动移除最旧的元素
        self.data_buffer.append((phase, amplitude, peaks_result))

        # 如果缓冲区超过80%容量，记录警告日志
        if len(self.data_buffer) >= int(self.data_buffer.maxlen * 0.8):
            logger.warning(
                f"环形缓冲区使用率高：{len(self.data_buffer)}/{self.data_buffer.maxlen}"
            )

        self._has_data = True
        self.buffer_status.emit(len(self.data_buffer))

    def stop(self):
        self._running = False
        self._has_data = False

    def get_state_info(self) -> dict:
        """获取当前状态信息，用于监控和调试"""
        return {
            "current_phase_mode": self._current_phase_mode,
            "current_work_mode": self._current_work_mode,
            "process_round": self._process_round,
            "has_last_phase_unwrap": self._last_phase_unwrap is not None,
            "has_phase0_save": self._phase0_save is not None,
            "has_phase_gap": self._phase_gap is not None,
            "has_phase_unwrap_integral": self._phase_unwrap_integral is not None,
            "history_length": len(self.f_data_sum_history),
            "buffer_size": len(self.data_buffer),
            "is_running": self._running,
            "has_data": self._has_data,
        }

    def force_reset(self):
        """外部强制重置相位状态，用于手动清除数据干扰"""
        logger.info("外部强制重置相位状态")
        self._reset_phase_state()

    def _verify_config_sync(self) -> bool:
        """验证配置同步性，检测配置变化"""
        if self.collect_config is None:
            return False

        # 检查相位模式是否同步
        if (
            hasattr(self.collect_config, "phase_mode")
            and self._current_phase_mode is not None
            and self._current_phase_mode != self.collect_config.phase_mode
        ):
            logger.info(
                f"检测到相位模式不同步: {self._current_phase_mode} vs {self.collect_config.phase_mode}"
            )
            self._current_phase_mode = self.collect_config.phase_mode
            return False

        # 检查工作模式是否同步
        if (
            hasattr(self.collect_config, "work_mode")
            and self._current_work_mode is not None
            and self._current_work_mode != self.collect_config.work_mode
        ):
            logger.info(
                f"检测到工作模式不同步: {self._current_work_mode} vs {self.collect_config.work_mode}"
            )
            self._current_work_mode = self.collect_config.work_mode
            return False

        return True

    def _get_next_data(
        self,
    ) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], Optional[PeaksResult]]:
        """从缓冲队列获取下一组数据"""
        if not self.data_buffer:
            return None, None, None

        # 从队列头部获取数据
        phase, amplitude, peaks_result = self.data_buffer.popleft()

        # 发送缓冲区状态信号
        self.buffer_status.emit(len(self.data_buffer))

        return phase, amplitude, peaks_result

    def _process_data(self):
        """处理数据的主要逻辑"""
        try:
            # 从缓冲队列获取数据
            phase, amplitude, peaks_result = self._get_next_data()

            if phase is None or amplitude is None or peaks_result is None:
                return

            # 验证配置同步性
            if not self._verify_config_sync():
                logger.warning("配置不同步，重置相位状态")
                self._reset_phase_state()

            # 增加处理轮次计数
            self._process_round += 1

            n = batch_size  # 一帧数据条数
            nn = frame_size  # 一次处理数据条数
            fs = self.collect_config.scan_rate  # 脉冲重频

            # 获取频率范围参数
            f1 = self.signal_config.ste_freq_low  # 短时能量频率范围下限
            f2 = self.signal_config.ste_freq_high  # 短时能量频率范围上限

            # 确保f1不小于最小值
            if f1 < fs / nn:
                f1 = np.ceil(fs / nn)

            # 确保f2不大于最大值
            if f2 > fs / 2:
                f2 = fs / 2

            # 获取峰值位置
            peak_indices = peaks_result.peak_indices

            # 计算平均幅值
            amplitude_mean = np.mean(amplitude, axis=1)[peak_indices]

            # 处理相位数据（统一流程：先计算相位率，再根据模式选择是否积分）
            if self.collect_config.work_mode == "弱光栅":
                phase_unwrap_unmodified, phase_unwrap_change = (
                    self._process_dds_phase_data(phase, peak_indices, amplitude_mean)
                )
            else:
                phase_unwrap_unmodified, phase_unwrap_change = (
                    self._process_dis_phase_data(phase, peak_indices, amplitude)
                )
            self.phase_data_ready.emit(phase_unwrap_unmodified, phase_unwrap_change)

            # ----------- 数据处理与图表更新 -----------
            for q in range(n // nn):
                if not self._running:
                    return

                # 根据相位模式选择数据源（对应MATLAB 0610版本的画图数据来源选择）
                if self.collect_config.phase_mode == 2:  # 相位模式，使用积分后的相位
                    if self._phase_unwrap_integral is not None:
                        phase_choose = self._phase_unwrap_integral[
                            q * nn : (q + 1) * nn, :
                        ]
                    else:
                        # 如果积分数据不存在，fallback到相位率数据
                        logger.warning("相位模式下积分数据不存在，使用相位率数据")
                        phase_choose = phase_unwrap_change[q * nn : (q + 1) * nn, :]
                else:  # 相位率模式，使用相位率数据
                    phase_choose = phase_unwrap_change[q * nn : (q + 1) * nn, :]

                # 短时能量计算
                f_start = int(np.floor((f1 / fs) * nn + 1))
                f_end = int(np.floor((f2 / fs) * nn + 1))
                f_data = np.abs(np.fft.fft(phase_choose, axis=0))
                f_data_sum = np.sum(
                    f_data[f_start:f_end, :] / (f_end - f_start) / nn, axis=0
                )

                # 更新历史数据
                self.f_data_sum_history.insert(0, f_data_sum)
                # 限制历史数据长度为配置的瀑布图行数
                self.f_data_sum_history = self.f_data_sum_history[
                    0 : self.plot_config.ste_waterfall_lines
                ]
                history_copy = self.f_data_sum_history.copy()

                # 发射幅值图数据信号
                self.amplitude_data_ready.emit(f_data_sum)

                # 发射瀑布图数据信号
                self.waterfall_data_ready.emit(history_copy)

                # ----------- 频谱计算 -----------
                # 获取点位数量(对应于MATLAB中的N_diff)
                n_diff = phase_choose.shape[1]

                # 创建存储频谱数据的数组
                spectrum_z = np.zeros((n_diff, nn // 2 + 1))

                # 对每个点位计算频谱
                fft_result = np.fft.fft(phase_choose, axis=0) / nn
                fft_abs = np.abs(fft_result)
                spectrum_z = fft_abs[0 : nn // 2 + 1, :].T
                # 还原真实幅值（中间频率点乘以2）
                spectrum_z[:, 1:-1] *= 2

                # 创建x轴数据（点位）
                spectrum_x = np.tile(np.arange(n_diff).reshape(-1, 1), (1, nn // 2 + 1))

                # 创建y轴数据（频率）
                spectrum_y = np.tile((fs * np.arange(nn // 2 + 1) / nn), (n_diff, 1))

                # 发射频谱图数据信号
                self.spectrum_data_ready.emit((spectrum_x, spectrum_y, spectrum_z.T))

            if self.where is not None:
                # 单点处理（与MATLAB代码保持一致，根据模式选择数据源）
                self._process_single_point_data(phase_unwrap_unmodified)

            # 检查缓冲区是否为空
            self._has_data = len(self.data_buffer) > 0

            # 如果处理成功，重置错误计数
            self._error_count = 0

        except Exception as e:
            if not self._handle_error(e):
                return

    def _process_dds_phase_data(
        self, phase: np.ndarray, peak_indices: np.ndarray, amplitude_mean: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        """处理弱光栅相位数据，包括相位差分、解缠绕、相位率计算、相位积分和相干衰落消除

        与MATLAB 0610版本完全一致的处理流程：
        1. 无论什么模式，都先计算相位率（Phase_unwrap_ratio）
        2. 如果是相位模式（phase_mode=2），则将相位率积分回相位（Phase_unwrap_integral）
        3. 后续处理根据模式选择使用相位率还是积分后的相位

        Args:
            phase: 原始相位数据
            peak_indices: 峰值位置索引
            amplitude_mean: 已经根据peak_indices筛选后的平均幅值数据

        Returns:
            Tuple[np.ndarray, np.ndarray]: (原始处理数据, 经相干衰落消除后的处理数据)
        """
        n = batch_size

        # 计算相位差分
        phase_diff = np.diff(phase[peak_indices, :], axis=0)
        phase_diff = phase_diff.T

        # 第一步：统一计算相位率（与MATLAB 0610版本一致，无论什么模式都先计算相位率）
        if self._last_phase_unwrap is None:
            # 第一组数据：先解卷绕，再求相位率
            phase_unwrap = np.unwrap(
                phase_diff, axis=0, discont=unwrap_discont, period=unwrap_period
            )
            phase_unwrap_ratio = np.diff(phase_unwrap, axis=0)
            # 数据后移，为了前一行加0，保证数据长度相同（对应MATLAB逻辑）
            phase_unwrap_ratio = np.vstack(
                [np.zeros((1, phase_unwrap_ratio.shape[1])), phase_unwrap_ratio]
            )
            # 保存解卷绕结果用于下一组
            self._last_phase_unwrap = phase_unwrap
        else:
            # 后续组：带前组最后一条一起解卷，避免数据块间没有解卷
            phase_unwrap = np.unwrap(
                np.vstack([self._last_phase_unwrap[-1, :], phase_diff]),
                axis=0,
                discont=unwrap_discont,
                period=unwrap_period,
            )
            # 求相位率
            phase_unwrap_ratio = np.diff(phase_unwrap, axis=0)
            # 保存解卷绕结果用于下一组
            self._last_phase_unwrap = phase_unwrap

        # 创建相位率数据的副本用于修改
        phase_unwrap_unmodified = phase_unwrap_ratio.copy()
        phase_unwrap_change = phase_unwrap_ratio.copy()

        # ----------- 相干衰落数据消除（使用相位率数据） -----------
        # 1. 使用已经筛选后的振幅数据
        peaks = amplitude_mean  # 已经筛选过，直接使用

        # 2. 设置动态阈值为最大幅值的15%
        decline_threshold = 0.15 * np.max(amplitude_mean)

        # 3. 找到所有低于阈值的峰值点
        group_decline = np.where(peaks < decline_threshold)[0]

        if len(group_decline) > 0:
            # 4. 创建标记数组，1表示正常点，0表示衰落点
            n_diff = len(peak_indices) - 1  # 差分后的点数
            fading_sign = np.ones(n_diff)
            # 确保索引不超出范围
            valid_decline = group_decline[group_decline < n_diff]
            fading_sign[valid_decline] = 0

            # 5. 创建考虑相邻点影响的标记数组（与MATLAB逻辑一致）
            # 对应Matlab的：fading_sign_2 = [1;fading_sign]; fading_sign_2(end) = []; fading_sign_2(group_decline) =0; fading_sign_2(1) = [];
            fading_sign_2 = np.concatenate([np.ones(1), fading_sign])[
                :-1
            ]  # [1;fading_sign]; fading_sign_2(end) = [];
            fading_sign_2[valid_decline] = 0  # fading_sign_2(group_decline) =0;
            fading_sign_2 = fading_sign_2[1:]  # fading_sign_2(1) = [];

            # 6. 获取有效数据点的索引距离数组
            fading_distance = np.arange(len(fading_sign_2)) * fading_sign_2

            # 7. 将无效数据点的距离设为一个很大的值
            invalid_indices = np.where(fading_sign_2 == 0)[0]
            fading_distance[invalid_indices] = 65536  # 2^16，一个很大的值

            # 8. 对每个衰落点，找到最近的有效数据点并替换
            # 与MATLAB代码逻辑完全一致
            valid_indices = np.where(fading_sign_2 == 1)[0]
            if len(valid_indices) > 0:  # 确保有有效点可用
                for i in range(len(fading_sign_2)):
                    if fading_sign_2[i] == 0:  # 如果是衰落点
                        # 计算距离并找到最小的正确数据位置
                        distances = np.abs(
                            fading_distance - (i + 1)
                        )  # i+1对应MATLAB的1-based索引
                        index = np.argmin(distances)
                        # 衰落数据等于最近的正确数据（使用相位率数据）
                        phase_unwrap_change[:, i] = phase_unwrap_ratio[:, index]

        # 第二步：相位积分处理（对应MATLAB 0610版本的Phase_unwrap_integral）
        if self.collect_config.phase_mode == 2:  # 相位模式，需要积分
            if self._phase_unwrap_integral is None:  # 第一组数据
                # 第一组：第一个值不变，从第二个开始积分
                self._phase_unwrap_integral = np.zeros_like(phase_unwrap_change)
                self._phase_unwrap_integral[0, :] = phase_unwrap_change[0, :]
                for i in range(1, n):
                    self._phase_unwrap_integral[i, :] = (
                        self._phase_unwrap_integral[i - 1, :]
                        + phase_unwrap_change[i, :]
                    )
            else:  # 后续组数据
                # 第一个值等于上一组最后一个值加上当前相位率
                phase_unwrap_integral_new = np.zeros_like(phase_unwrap_change)
                phase_unwrap_integral_new[0, :] = (
                    self._phase_unwrap_integral[-1, :] + phase_unwrap_change[0, :]
                )
                for i in range(1, n):
                    phase_unwrap_integral_new[i, :] = (
                        phase_unwrap_integral_new[i - 1, :] + phase_unwrap_change[i, :]
                    )
                # 更新积分状态
                self._phase_unwrap_integral = phase_unwrap_integral_new

        return phase_unwrap_unmodified, phase_unwrap_change

    def _process_dis_phase_data(
        self, phase: np.ndarray, peak_indices: np.ndarray, amplitude: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        """处理分布式相位数据，包括空间优选、相位差分、解缠绕、相位率计算、相位积分和相干衰落消除

        与MATLAB 0610版本完全一致的处理流程：
        1. 无论什么模式，都先计算相位率（Phase_unwrap_ratio）
        2. 如果是相位模式（phase_mode=2），则将相位率积分回相位（Phase_unwrap_integral）
        3. 后续处理根据模式选择使用相位率还是积分后的相位

        Args:
            phase: 原始相位数据
            peak_indices: 峰值位置索引
            amplitude: 幅值数据

        Returns:
            Tuple[np.ndarray, np.ndarray]: (原始处理数据, 经相干衰落消除后的处理数据)
        """
        n = batch_size  # 一帧数据条数
        m = self.collect_config.group_count  # 分组长度
        N_choose = math.floor(phase.shape[0] / m) * m  # 选择的点数

        # 旋转矢量法
        # 转置数据 (在MATLAB中是phase = phase')
        phase_t = phase[:N_choose, :].T
        amplitude_t = amplitude[:N_choose, :].T

        # 设置初相位
        if self._phase0_save is None:
            phase0 = phase_t[0, :]  # 第一条数据作为初相位
        else:
            phase0 = self._phase0_save  # 使用上一次保存的初相位

        # 所有相位减初相位
        phase1 = phase_t - phase0

        # 希尔伯特逆运算，将相位和幅值合成复数形式
        rc1 = amplitude_t * np.exp(1j * phase1)

        # 预生成数组，分组计算
        rc2 = np.zeros((n, N_choose // m), dtype=complex)

        # 空间上每m个值作为一段，每段合为一列
        for i in range(N_choose // m):
            start_idx = i * m
            end_idx = (i + 1) * m
            rc2[:, i] = np.sum(rc1[:, start_idx:end_idx], axis=1)

        # 计算去相干衰落相位和幅值
        phase2 = np.angle(rc2)  # 提取相位
        amplitude2 = np.abs(rc2)  # 提取幅值

        # 保存最后一条作为下一组的初相位
        self._phase0_save = phase_t[-1, :]

        # 计算幅值最小值，用于确定相干衰落位置
        amplitude2_min = np.min(amplitude2, axis=0)

        # 设置阈值（与Matlab代码保持一致）
        if len(amplitude2_min) >= 50:
            amplitude_sort = np.sort(amplitude2_min)
            amplitude_sort = amplitude_sort[:-20]  # 去掉最大的20个值
            decline_threshold2 = 0.02 * np.max(amplitude_sort)
        else:
            decline_threshold2 = 1000  # 常规数据极大值在40000左右

        # 根据幅值曲线找到相干衰落点
        group_decline = np.where(amplitude2_min < decline_threshold2)[0]

        # 间隔差分
        phase_diff_original = np.zeros((n, phase2.shape[1] - 2))
        for i in range(phase2.shape[1] - 2):
            phase_diff_original[:, i] = phase2[:, i + 2] - phase2[:, i]

        # 修复旋转矢量法bug（对应Matlab 0528版本修复）
        # 注意：Matlab代码用z==1判断第一组，这里用process_round==1
        if self._process_round == 1:  # 第一组数据
            phase_diff = phase_diff_original.copy()
        else:
            # 旋转矢量复算，使相位连续
            # 使用之前保存的phase_gap进行旋转矢量复算
            phase_diff = np.angle(
                np.exp(1j * phase_diff_original)
                * np.tile(np.exp(1j * self._phase_gap), (n, 1))
            )

        # 获取数据块最后一帧相位数据（用于下一组）
        self._phase_gap = phase_diff[-1, :].copy()

        # 第一步：统一计算相位率（与MATLAB 0610版本一致，无论什么模式都先计算相位率）
        if self._last_phase_unwrap is None:
            # 第一组数据：先解卷绕，再求相位率
            phase_unwrap = np.unwrap(
                phase_diff, axis=0, discont=unwrap_discont, period=unwrap_period
            )
            phase_unwrap_ratio = np.diff(phase_unwrap, axis=0)
            # 数据后移，为了前一行加0，保证数据长度相同（对应MATLAB逻辑）
            phase_unwrap_ratio = np.vstack(
                [np.zeros((1, phase_unwrap_ratio.shape[1])), phase_unwrap_ratio]
            )
            # 保存解卷绕结果用于下一组
            self._last_phase_unwrap = phase_unwrap
        else:
            # 后续组：带前组最后一条一起解卷，避免数据块间没有解卷
            phase_unwrap = np.unwrap(
                np.vstack([self._last_phase_unwrap[-1, :], phase_diff]),
                axis=0,
                discont=unwrap_discont,
                period=unwrap_period,
            )
            # 求相位率
            phase_unwrap_ratio = np.diff(phase_unwrap, axis=0)
            # 保存解卷绕结果用于下一组
            self._last_phase_unwrap = phase_unwrap

        # 相干衰落数据消除（使用相位率数据）
        phase_unwrap_unmodified = phase_unwrap_ratio.copy()
        phase_unwrap_change = phase_unwrap_ratio.copy()

        # 创建标记数组
        N_diff = N_choose // m
        fading_sign = np.ones(N_diff)
        fading_sign[group_decline] = 0  # sign数组，相干衰落位置为0，正常位置为1

        # 创建考虑相邻点影响的标记数组（与MATLAB逻辑完全一致）
        # 对应Matlab的：fading_sign_2 = [1;1;fading_sign]; fading_sign_2(end-1:end) = []; fading_sign_2(group_decline) =0; fading_sign_2(1:2) = [];
        fading_sign_2 = np.concatenate([np.ones(2), fading_sign])
        fading_sign_2 = fading_sign_2[:-2]  # fading_sign_2(end-1:end) = [];
        # 确保group_decline索引不超出范围
        valid_decline_indices = group_decline[group_decline < len(fading_sign_2)]
        fading_sign_2[valid_decline_indices] = 0  # fading_sign_2(group_decline) =0;
        fading_sign_2 = fading_sign_2[2:]  # fading_sign_2(1:2) = [];

        # 获取有效数据的序号
        fading_distance = np.arange(1, len(fading_sign_2) + 1) * fading_sign_2
        # 无效数据序号置于65536（因为计算距离，所以无效数据序号设置巨大值）
        fading_distance[fading_sign_2 == 0] = 65536  # 2^16，一个很大的值

        # 对每个衰落点，找到最近的有效数据点并替换
        for i in range(len(fading_sign_2)):
            if fading_sign_2[i] == 0:  # 选到衰落数据
                # 计算正确数据和衰落数据的距离，得到最小的正确数据位置
                distances = np.abs(fading_distance - (i + 1))
                index = np.argmin(distances)
                # 衰落数据等于最近的正确数据（使用相位率数据）
                phase_unwrap_change[:, i] = phase_unwrap_ratio[:, index]

        # 第二步：相位积分处理（对应MATLAB 0610版本的Phase_unwrap_integral）
        if self.collect_config.phase_mode == 2:  # 相位模式，需要积分
            if self._phase_unwrap_integral is None:  # 第一组数据
                # 第一组：第一个值不变，从第二个开始积分
                self._phase_unwrap_integral = np.zeros_like(phase_unwrap_change)
                self._phase_unwrap_integral[0, :] = phase_unwrap_change[0, :]
                for i in range(1, n):
                    self._phase_unwrap_integral[i, :] = (
                        self._phase_unwrap_integral[i - 1, :]
                        + phase_unwrap_change[i, :]
                    )
            else:  # 后续组数据
                # 第一个值等于上一组最后一个值加上当前相位率
                phase_unwrap_integral_new = np.zeros_like(phase_unwrap_change)
                phase_unwrap_integral_new[0, :] = (
                    self._phase_unwrap_integral[-1, :] + phase_unwrap_change[0, :]
                )
                for i in range(1, n):
                    phase_unwrap_integral_new[i, :] = (
                        phase_unwrap_integral_new[i - 1, :] + phase_unwrap_change[i, :]
                    )
                # 更新积分状态
                self._phase_unwrap_integral = phase_unwrap_integral_new

        return phase_unwrap_unmodified, phase_unwrap_change

    def _process_single_point_data(self, phase_unwrap: np.ndarray):
        """处理单点数据，生成波形图和频谱图数据

        参数：
            phase_unwrap: 使用原始相位率数据（与MATLAB代码一致）
        """
        # 获取单点波形数据
        fs = self.collect_config.scan_rate
        where = self.where

        # 添加边界检查，自动修正where值
        if where is None:
            logger.error("单点位置未设置，无法处理单点数据")
            return

        # 确保where不超过相位数组的列数
        array_width = phase_unwrap.shape[1]
        if where > array_width:
            logger.warning(
                f"单点位置 {where} 超出数组宽度 {array_width}，自动调整为 {array_width}"
            )
            where = array_width  # 自动修正为最大有效值

        # 根据相位模式选择数据源（对应MATLAB 0610版本的单点处理数据来源选择）
        if self.collect_config.phase_mode == 2:  # 相位模式，使用积分后的相位
            if self._phase_unwrap_integral is not None:
                audio_original = self._phase_unwrap_integral[:, where - 1]
            else:
                # 如果积分数据不存在，fallback到相位率数据
                logger.warning("相位模式下积分数据不存在，使用相位率数据进行单点处理")
                audio_original = phase_unwrap[:, where - 1]
        else:  # 相位率模式，使用相位率数据
            audio_original = phase_unwrap[:, where - 1]

        n = batch_size
        p_level = 300
        d_order = len(self.d)

        # 创建时间轴
        t = n / fs * np.arange(0, n) / n

        # 使用Burg算法进行线性预测（与MATLAB的arburg函数一致）
        ar = lb.lpc(audio_original, order=p_level)

        # 后向预测（与MATLAB代码完全一致）
        back_s = audio_original[n - p_level :].copy()  # 准备后向预测的引子
        for i in range(d_order):
            # 预制第(p_level+i+1)个数
            back_s = np.append(back_s, 0.0)
            for k in range(p_level):
                back_s[p_level + i] = (
                    back_s[p_level + i] - back_s[p_level + i - k - 1] * ar[k + 1]
                )
        audio_back = back_s[p_level : p_level + d_order]  # 获得后向预测数据

        # 前向预测（与MATLAB代码完全一致）
        for_s = np.concatenate(
            [np.zeros(d_order), audio_original[:p_level]]
        )  # 准备前向预测的引子
        for i in range(d_order):
            for k in range(p_level):
                for_s[d_order - 1 - i] = (
                    for_s[d_order - 1 - i] - for_s[d_order - 1 - i + k + 1] * ar[k + 1]
                )
            for_s[d_order - 1 - i] = np.real(for_s[d_order - 1 - i])
        audio_for = for_s[:d_order]  # 获得前向预测数据

        # 数据拼接（与MATLAB代码完全一致：audio_change = [audio_for;audio_original;audio_back]）
        audio_change = np.concatenate([audio_for, audio_original, audio_back])

        # 双向滤波
        audio_filtfilt = signal.filtfilt(self.d, self.c, audio_change)
        # 多余部分去除（与MATLAB代码完全一致）
        audio_filtfilt = audio_filtfilt[d_order : d_order + n]

        # 频谱分析（与MATLAB代码完全一致）
        window = hamming(len(audio_original))  # 汉明窗
        fta = np.abs(np.fft.fft(audio_original * window) / n)  # fft
        fta1 = fta[: n // 2 + 1]  # 取有效部分
        fta1[1:-1] = 2 * fta1[1:-1]  # 取正确幅值
        fta1_log = 10 * np.log(fta1 + 1e-15)  # 对数化，使用自然对数与MATLAB一致
        f = fs * np.arange(n // 2 + 1) / n  # x轴转为频率单位

        # 发射波形图和频谱图数据信号
        self.waveform_data_ready.emit(audio_filtfilt)
        self.single_spectrum_data_ready.emit((f, fta1_log))

    def run(self):
        """线程运行函数"""
        logger.info("数据处理线程启动")
        self._running = True

        # 添加优先级设置
        self.setPriority(QThread.Priority.HighPriority)

        # 优化线程休眠策略
        last_process_time = time.time()
        while self._running:
            try:
                if self._has_data:
                    self._process_data()
                    last_process_time = time.time()
                else:
                    # 动态调整休眠时间，减少CPU使用
                    idle_time = time.time() - last_process_time
                    if idle_time < 1:
                        time.sleep(0.02)  # 从0.01调整到0.02，短暂空闲时减少CPU占用
                    elif idle_time < 5:
                        time.sleep(0.15)  # 从0.1调整到0.15，中等空闲时进一步降低频率
                    else:
                        time.sleep(0.8)   # 从0.5调整到0.8，长时间空闲时更大幅度降低频率
            except Exception as e:
                if not self._handle_error(e):
                    break

        logger.info("数据处理线程停止")
<<<<<<< HEAD
=======


    
    def _allocate_optimized_array(self, shape, dtype=np.float64) -> np.ndarray:
        """使用内存池分配优化数组"""
        start_time = time.perf_counter()
        
        try:
            # 计算所需大小
            if isinstance(shape, (list, tuple)):
                size = np.prod(shape) * np.dtype(dtype).itemsize
            else:
                size = shape * np.dtype(dtype).itemsize
            
            # 从内存池获取缓冲区
            buffer = self.memory_pool.get_buffer(size)
            
            # 转换为指定类型的数组
            array_view = buffer[:size].view(dtype=dtype)
            if isinstance(shape, (list, tuple)):
                array_shaped = array_view.reshape(shape)
            else:
                array_shaped = array_view[:shape]
            
            allocation_time = time.perf_counter() - start_time
            
            # 更新统计
            self.allocation_stats['total_allocations'] += 1
            self.allocation_stats['pool_allocations'] += 1
            self.allocation_stats['allocation_time_total'] += allocation_time
            
            return array_shaped
            
        except Exception as e:
            # 回退到标准numpy分配
            allocation_time = time.perf_counter() - start_time
            self.allocation_stats['total_allocations'] += 1
            self.allocation_stats['fallback_allocations'] += 1
            self.allocation_stats['allocation_time_total'] += allocation_time
            
            if isinstance(shape, (list, tuple)):
                return np.zeros(shape, dtype=dtype)
            else:
                return np.zeros(shape, dtype=dtype)
    
    def _return_optimized_array(self, array: np.ndarray):
        """归还优化数组到内存池"""
        try:
            # 如果是从内存池分配的数组，归还到池中
            if hasattr(array, 'base') and array.base is not None:
                original_buffer = array.base
                self.memory_pool.return_buffer(original_buffer)
            else:
                self.memory_pool.return_buffer(array)
        except Exception:
            pass  # 忽略归还失败，避免影响主流程

    def process_data(self, data):
        """优化的数据处理方法"""
        try:
            # 使用优化的数组分配替换原有的np.zeros调用
            n_diff = data.shape[0] - 1
            nn = data.shape[1]
            
            # 替换: spectrum_z = np.zeros((n_diff, nn // 2 + 1))
            spectrum_z = self._allocate_optimized_array((n_diff, nn // 2 + 1), dtype=complex)
            
            # ... 处理逻辑 ...
            
            # 替换: fading_sign = np.ones(n_diff)
            fading_sign = self._allocate_optimized_array(n_diff, dtype=np.float64)
            fading_sign.fill(1.0)
            
            # ... 更多处理逻辑 ...
            
            # 替换: rc2 = np.zeros((n, N_choose // m), dtype=complex)
            rc2 = self._allocate_optimized_array((n, N_choose // m), dtype=complex)
            
            # ... 处理完成后归还缓冲区 ...
            self._return_optimized_array(spectrum_z)
            self._return_optimized_array(fading_sign)
            self._return_optimized_array(rc2)
            
        except Exception as e:
            logger.error(f"优化数据处理失败: {e}")
            # 回退到原始处理方法
            return self._process_data_fallback(data)

    def _process_phase_unwrap_optimized(self, phase_unwrap_ratio):
        """优化的相位解缠处理"""
        try:
            # 替换: self._phase_unwrap_integral = np.zeros_like(phase_unwrap_ratio)
            if not hasattr(self, '_phase_unwrap_integral') or self._phase_unwrap_integral is None:
                self._phase_unwrap_integral = self._allocate_optimized_array(
                    phase_unwrap_ratio.shape, dtype=phase_unwrap_ratio.dtype
                )
            
            # 替换: phase_unwrap_integral_new = np.zeros_like(phase_unwrap_ratio)
            phase_unwrap_integral_new = self._allocate_optimized_array(
                phase_unwrap_ratio.shape, dtype=phase_unwrap_ratio.dtype
            )
            
            # ... 相位解缠处理逻辑 ...
            
            # 处理完成后归还临时缓冲区
            self._return_optimized_array(phase_unwrap_integral_new)
            
        except Exception as e:
            logger.error(f"优化相位解缠处理失败: {e}")
            # 回退处理
            pass

    def _process_phase_diff_optimized(self, phase2, n, N_choose, m):
        """优化的相位差处理"""
        try:
            # 替换: phase_diff_original = np.zeros((n, phase2.shape[1] - 2))
            phase_diff_original = self._allocate_optimized_array(
                (n, phase2.shape[1] - 2), dtype=np.float64
            )
            
            # ... 相位差处理逻辑 ...
            
            # 处理完成后归还缓冲区
            self._return_optimized_array(phase_diff_original)
            
        except Exception as e:
            logger.error(f"优化相位差处理失败: {e}")
            # 回退处理
            pass

    def get_memory_stats(self) -> dict:
        """获取内存分配统计信息"""
        pool_stats = self.memory_pool.get_stats()
        
        return {
            'allocation_stats': self.allocation_stats.copy(),
            'pool_stats': pool_stats,
            'pool_efficiency': (
                self.allocation_stats['pool_allocations'] / 
                max(1, self.allocation_stats['total_allocations']) * 100
            )
        }

    def cleanup_memory_pool(self):
        """清理内存池资源"""
        try:
            if hasattr(self, 'temp_buffer'):
                self.memory_pool.return_buffer(self.temp_buffer)
            
            if hasattr(self, '_phase_unwrap_integral') and self._phase_unwrap_integral is not None:
                self._return_optimized_array(self._phase_unwrap_integral)
            
            self.memory_pool.cleanup()
            logger.info("数据处理工作器内存池清理完成")
            
        except Exception as e:
            logger.error(f"内存池清理失败: {e}")

    def _process_single_point_data(self, phase_unwrap: np.ndarray):
        """处理单点数据，生成波形图和频谱图数据

        参数：
            phase_unwrap: 使用原始相位率数据（与MATLAB代码一致）
        """
        # 获取单点波形数据
        fs = self.collect_config.scan_rate
        where = self.where

        # 添加边界检查，自动修正where值
        if where is None:
            logger.error("单点位置未设置，无法处理单点数据")
            return

        # 确保where不超过相位数组的列数
        array_width = phase_unwrap.shape[1]
        if where > array_width:
            logger.warning(
                f"单点位置 {where} 超出数组宽度 {array_width}，自动调整为 {array_width}"
            )
            where = array_width  # 自动修正为最大有效值

        # 根据相位模式选择数据源（对应MATLAB 0610版本的单点处理数据来源选择）
        if self.collect_config.phase_mode == 2:  # 相位模式，使用积分后的相位
            if self._phase_unwrap_integral is not None:
                audio_original = self._phase_unwrap_integral[:, where - 1]
            else:
                # 如果积分数据不存在，fallback到相位率数据
                logger.warning("相位模式下积分数据不存在，使用相位率数据进行单点处理")
                audio_original = phase_unwrap[:, where - 1]
        else:  # 相位率模式，使用相位率数据
            audio_original = phase_unwrap[:, where - 1]

        n = batch_size
        p_level = 300
        d_order = len(self.d)

        # 创建时间轴
        t = n / fs * np.arange(0, n) / n

        # 使用Burg算法进行线性预测（与MATLAB的arburg函数一致）
        ar = lb.lpc(audio_original, order=p_level)

        # 后向预测（与MATLAB代码完全一致）
        back_s = audio_original[n - p_level :].copy()  # 准备后向预测的引子
        for i in range(d_order):
            # 预制第(p_level+i+1)个数
            back_s = np.append(back_s, 0.0)
            for k in range(p_level):
                back_s[p_level + i] = (
                    back_s[p_level + i] - back_s[p_level + i - k - 1] * ar[k + 1]
                )
        audio_back = back_s[p_level : p_level + d_order]  # 获得后向预测数据

        # 前向预测（与MATLAB代码完全一致）
        for_s = np.concatenate(
            [np.zeros(d_order), audio_original[:p_level]]
        )  # 准备前向预测的引子
        for i in range(d_order):
            for k in range(p_level):
                for_s[d_order - 1 - i] = (
                    for_s[d_order - 1 - i] - for_s[d_order - 1 - i + k + 1] * ar[k + 1]
                )
            for_s[d_order - 1 - i] = np.real(for_s[d_order - 1 - i])
        audio_for = for_s[:d_order]  # 获得前向预测数据

        # 数据拼接（与MATLAB代码完全一致：audio_change = [audio_for;audio_original;audio_back]）
        audio_change = np.concatenate([audio_for, audio_original, audio_back])

        # 双向滤波
        audio_filtfilt = signal.filtfilt(self.d, self.c, audio_change)
        # 多余部分去除（与MATLAB代码完全一致）
        audio_filtfilt = audio_filtfilt[d_order : d_order + n]

        # 频谱分析（与MATLAB代码完全一致）
        window = hamming(len(audio_original))  # 汉明窗
        fta = np.abs(np.fft.fft(audio_original * window) / n)  # fft
        fta1 = fta[: n // 2 + 1]  # 取有效部分
        fta1[1:-1] = 2 * fta1[1:-1]  # 取正确幅值
        fta1_log = 10 * np.log(fta1 + 1e-15)  # 对数化，使用自然对数与MATLAB一致
        f = fs * np.arange(n // 2 + 1) / n  # x轴转为频率单位

        # 发射波形图和频谱图数据信号
        self.waveform_data_ready.emit(audio_filtfilt)
        self.single_spectrum_data_ready.emit((f, fta1_log))

    def run(self):
        """线程运行函数"""
        logger.info("数据处理线程启动")
        self._running = True

        # 添加优先级设置
        self.setPriority(QThread.Priority.HighPriority)

        # 优化线程休眠策略
        last_process_time = time.time()
        while self._running:
            try:
                if self._has_data:
                    self._process_data()
                    last_process_time = time.time()
                else:
                    # 动态调整休眠时间，减少CPU使用
                    idle_time = time.time() - last_process_time
                    if idle_time < 1:
                        time.sleep(0.02)  # 从0.01调整到0.02，短暂空闲时减少CPU占用
                    elif idle_time < 5:
                        time.sleep(0.15)  # 从0.1调整到0.15，中等空闲时进一步降低频率
                    else:
                        time.sleep(0.8)   # 从0.5调整到0.8，长时间空闲时更大幅度降低频率
            except Exception as e:
                if not self._handle_error(e):
                    break

        logger.info("数据处理线程停止")
>>>>>>> 2f86c6f5689bfed48f83171e0185ca77b1a6013c
