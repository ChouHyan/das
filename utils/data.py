import os
import pickle
from dataclasses import dataclass
from typing import Optional

import numpy as np

from utils.app import get_absolute_path, get_production_path, is_production
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class DataClassIO:
    def save_pickle(self, filename: str):
        with open(filename, "wb") as f:
            pickle.dump(self, f, protocol=pickle.HIGHEST_PROTOCOL)

    @staticmethod
    def load_pickle(filename: str):
        with open(filename, "rb") as f:
            return pickle.load(f)


@dataclass
class PeaksResult(DataClassIO):
    """寻峰结果"""

    peak_indices: np.ndarray
    peaks: np.ndarray
    local_evaluate: float
    amplitude: np.ndarray
    cut_index_for: Optional[int]
    cut_index_be: Optional[int]

    @staticmethod
    def init(ch: int = 1):
        tmp_dir = get_absolute_path("tmp")
        if is_production():
            tmp_dir = get_production_path("tmp")
        os.makedirs(tmp_dir, exist_ok=True)
        if not os.path.exists(os.path.join(tmp_dir, f"peaks_result_{ch}.pkl")):
            return None
        try:
            return PeaksResult.load_pickle(
                os.path.join(tmp_dir, f"peaks_result_{ch}.pkl")
            )
        except Exception as e:
            logger.error(f"Error loading peaks result: {e}")
            return None

    def save(self, ch: int = 1):
        tmp_dir = get_absolute_path("tmp")
        if is_production():
            tmp_dir = get_production_path("tmp")
        os.makedirs(tmp_dir, exist_ok=True)

        # 临时保存amplitude并从对象中移除，以减小文件大小
        amplitude_backup = None
        if hasattr(self, "amplitude") and self.amplitude is not None:
            amplitude_backup = self.amplitude
            self.amplitude = None

        # 保存对象
        self.save_pickle(os.path.join(tmp_dir, f"peaks_result_{ch}.pkl"))

        # 恢复amplitude属性
        if amplitude_backup is not None:
            self.amplitude = amplitude_backup
