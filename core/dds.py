from typing import Tuple

import numpy as np
import scipy.signal as signal


def find_fbg_peaks(
    amplitude_data: np.ndarray,
    threshold: float = 1000,
    fbg_length: float = 3,
) -> Tuple[np.ndarray, np.ndarray, float]:
    """
    弱光栅寻峰和评价算法

    参数:
    - amplitude_data: 幅值数据，可以是多次采集的数据，shape为(N, M)或(N,)
    - threshold: 寻峰阈值，小于此值的数据将被忽略
    - fbg_length: FBG间距，单位为米
    - data_len: 数据点间距，单位为米，由采样率确定

    返回:
    - locals: 峰值位置数组
    - peaks: 峰值数组
    - local_evaluate: 寻峰质量评分(0-100)
    """
    data_len = 1e8 / 5e8
    # 转换为numpy数组
    amplitude_data = np.asarray(amplitude_data)

    # 如果是多次采集的数据，计算均值
    if len(amplitude_data.shape) > 1:
        amplitude_mean = np.mean(amplitude_data, axis=1)
    else:
        amplitude_mean = amplitude_data

    # 幅值数据处理
    amplitude_change = amplitude_mean.copy()
    amplitude_change[amplitude_change < threshold] = (
        threshold  # 小于阈值的数据设为阈值，忽略这些数据
    )

    # 寻找波峰位置
    # 使用scipy的find_peaks替代MATLAB中的diff(sign(diff()))方法
    peak_indices, peak_properties = signal.find_peaks(
        amplitude_change, height=threshold
    )

    # 过滤首尾的峰值（可能是菲涅尔反射引起的）
    if len(peak_indices) > 2:
        peak_indices = peak_indices[1:-1]

    # 计算理论栅距点数
    fbg_length_point = fbg_length / data_len

    # 位置过滤
    if len(peak_indices) > 1:
        locals_diff = np.diff(peak_indices)
        # 找出间距小于1/2合理间距的错误点
        locals_wrong_mask = locals_diff < (fbg_length_point / 2)
        locals_wrong_indices = np.where(locals_wrong_mask)[0] + 1

        # 删除这些错误点
        if len(locals_wrong_indices) > 0:
            peak_indices = np.delete(peak_indices, locals_wrong_indices)

    # 获取峰值
    peaks = amplitude_change[peak_indices]

    # 寻峰质量评价
    local_evaluate = evaluate_peak_quality(peak_indices, peaks, fbg_length_point)

    return peak_indices.astype(int), peaks, local_evaluate


def evaluate_peak_quality(
    locals: np.ndarray, peaks: np.ndarray, fbg_length_point: float
) -> float:
    """
    评价寻峰质量

    参数:
    - locals: 峰值位置数组
    - peaks: 峰值数组
    - fbg_length_point: 理论栅距点数

    返回:
    - local_evaluate: 评价分数(0-100)
    """
    if len(locals) <= 1:
        return 0.0

    # 1. 点差评价：（末端-首端）/理论间距 = 理论点数，实际点数/理论点数获取比例1
    theoretical_count = (locals[-1] - locals[0]) / fbg_length_point
    locals_less = len(locals) / round(theoretical_count)
    locals_count = 1 - abs(locals_less - 1)

    # 2. 偏移评价：实际间隔与理论间隔偏差分析
    locals_diff = np.diff(locals)

    # 计算每个间隔对应的理论间隔数
    theoretical_intervals = np.round(locals_diff / fbg_length_point)
    # 避免除零
    theoretical_intervals[theoretical_intervals == 0] = 1

    # 计算实际间隔与理论间隔的相对误差
    relative_deviations = abs(locals_diff / theoretical_intervals - fbg_length_point)

    # 计算偏移不超过20%的比例
    locals_offset_proportion = np.sum(
        relative_deviations <= fbg_length_point * 0.2
    ) / len(locals_diff)

    # 3. 低值评价：检测离群小值
    peaks_min_proportion = 1.0
    if len(peaks) > 10:
        peaks_sorted = np.sort(peaks)
        # 去掉3个最大值后的平均值的20%作为阈值
        peaks_sort_value = 0.2 * np.mean(peaks_sorted[-8:-3])
        # 计算没超过阈值的比例
        peaks_min_proportion = 1 - np.sum(peaks < peaks_sort_value) / len(peaks)

    # 计算总评分
    local_evaluate = round(
        locals_count * locals_offset_proportion * peaks_min_proportion * 100, 1
    )

    return local_evaluate
