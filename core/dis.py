from typing import Tuple

import numpy as np


def find_effective_fiber_range(
    amplitude: np.ndarray, upload_data_rate: int = 2
) -> Tuple[int, int]:
    """
    根据断纤算法确定有效数据分区起止点（基于MATLAB 0610版本最新算法）

    参数:
    -----
    amplitude : numpy.ndarray
        幅值数据
    upload_data_rate : int, optional
        上传数据速率（分频数），默认为2，对应500MSps采样率

    返回:
    -----
    tuple
        (cut_index_for, cut_index_be) - 光纤有效数据的开始和结束位置
    """
    # 幅值数据累加平均
    amplitude_mean = np.mean(amplitude, axis=1)

    # 根据MATLAB 0610版本算法：阈值提取范围自适应分频
    # cut_value = 10*mean(Amplitude_mean(round(200/upload_data_rate):round(300/upload_data_rate)))
    start_idx = int(np.round(200 / upload_data_rate))
    end_idx = int(np.round(300 / upload_data_rate))

    # 确保索引不超出数组范围
    start_idx = max(0, min(start_idx, len(amplitude_mean) - 1))
    end_idx = max(start_idx + 1, min(end_idx, len(amplitude_mean)))

    # 取前面一段噪声作为阈值基底，阈值提取范围自适应分频
    cut_value = 10 * np.mean(amplitude_mean[start_idx:end_idx])

    # 从后向前寻找光纤终点
    cut_index_be = 0
    for i in range(len(amplitude_mean) - 1, -1, -1):
        if amplitude_mean[i] >= cut_value:  # 当数据大于阈值
            cut_index_be = i  # 光纤位置
            break

    # 从前向后寻找光纤起点
    cut_index_for = 0
    for i in range(len(amplitude_mean)):
        if amplitude_mean[i] >= cut_value:  # 当数据大于阈值
            cut_index_for = i  # 光纤位置
            break

    return cut_index_for, cut_index_be
