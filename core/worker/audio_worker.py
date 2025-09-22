from typing import Optional

import numpy as np
import sounddevice as sd
from PySide6.QtCore import QThread, Signal


class AudioWorker(QThread):
    """音频工作线程，用于实时音频播放"""

    error_occurred = Signal(str)
    latency_updated = Signal(float)

    def __init__(self):
        super().__init__()
        self._samplerate = 48000  # 默认采样率
        self.blocksize = 256  # 音频块大小
        self.channels = 1  # 单声道
        self.dtype = np.float32  # 数据类型
        self.stream: Optional[sd.OutputStream] = None
        self._running = False
        self._audio_queue = []
        self._lock = False

    @property
    def samplerate(self):
        return self._samplerate

    @samplerate.setter
    def samplerate(self, value):
        if value != self._samplerate:
            self._samplerate = value
            self.restart_stream()

    def update_data(self, data: np.ndarray):
        """更新音频数据

        Args:
            data: 音频数据，numpy数组，shape为(n,)或(n,1)
        """
        if not self._running:
            return

        max_val = 2
        if max_val > 0:
            data = data / max_val

        # 将数据分块
        for i in range(0, len(data), self.blocksize):
            chunk = data[i : i + self.blocksize]
            if len(chunk) < self.blocksize:
                # 如果最后一块不足，用零填充
                chunk = np.pad(chunk, (0, self.blocksize - len(chunk)))
            self._audio_queue.append(chunk)

    def start_playback(self):
        """启动音频播放"""
        if self._running:
            return

        self._running = True
        try:
            self.stream = sd.OutputStream(
                samplerate=self.samplerate,
                channels=self.channels,
                dtype=self.dtype,
                blocksize=self.blocksize,
                callback=self._audio_callback,
            )
            self.stream.start()
            self.latency_updated.emit(self.stream.latency)
        except Exception as e:
            self.error_occurred.emit(f"启动音频流失败: {str(e)}")
            self._running = False

    def stop_playback(self):
        """停止音频播放"""
        self._running = False
        if self.stream:
            self.stream.close()
            self.stream = None
        self._audio_queue.clear()

    def restart_stream(self):
        """重启音频流以应用新参数"""
        if self._running:
            self.stop_playback()
            self.start_playback()

    def _audio_callback(self, outdata, frames, time, status):
        """音频回调函数"""
        if status:
            print("音频状态:", status)
        if not self._running:
            raise sd.CallbackStop()

        try:
            if self._audio_queue:
                # 从队列中获取数据
                data = self._audio_queue.pop(0)
                outdata[:, 0] = data
            else:
                # 队列为空时输出静音
                outdata.fill(0)
        except Exception as e:
            self.error_occurred.emit(f"音频回调错误: {str(e)}")
            outdata.fill(0)

    def run(self):
        """线程运行函数"""
        self.start_playback()
        while self._running:
            self.msleep(100)  # 降低CPU使用率
