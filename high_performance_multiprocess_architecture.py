"""
DAS系统高性能多核多进程架构设计

支持5000Hz及以上数据采集频率的稳定运行，确保用户界面响应流畅。

架构特点：
1. 模块化多进程架构（数据采集、数据处理、界面显示）
2. 进程内多线程优化
3. 高效内存共享机制
4. 优化的进程间通信
5. 智能资源调度策略
6. 实时性能监控
"""

# 全局变量，用于在子进程中访问共享Manager
_global_shared_manager = None

import os
import sys
import time
import threading
import multiprocessing as mp
from multiprocessing import shared_memory, Queue, Event, Semaphore, Condition
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from queue import Queue as ThreadQueue
from threading import Lock, RLock, Condition as ThreadCondition
import numpy as np
import psutil
from typing import Dict, List, Optional, Tuple, Any, Callable
from dataclasses import dataclass
from enum import Enum
import signal
import ctypes
from abc import ABC, abstractmethod

# 导入日志模块
from utils.logger import get_logger

logger = get_logger(__name__)


class ProcessType(Enum):
    """进程类型枚举"""
    DATA_ACQUISITION = "data_acquisition"
    DATA_PROCESSING = "data_processing"
    UI_DISPLAY = "ui_display"


class Priority(Enum):
    """优先级枚举"""
    REALTIME = 0    # 实时优先级
    HIGH = 1        # 高优先级
    NORMAL = 2      # 普通优先级
    LOW = 3         # 低优先级


@dataclass
class ProcessConfig:
    """进程配置"""
    process_type: ProcessType
    priority: Priority
    cpu_affinity: List[int]  # CPU核心绑定
    memory_limit_mb: int     # 内存限制
    thread_count: int        # 线程数量
    buffer_size: int         # 缓冲区大小


@dataclass
class SharedMemoryConfig:
    """共享内存配置"""
    name: str
    size: int
    dtype: np.dtype
    shape: Tuple[int, ...]


class LockFreeRingBuffer:
    """无锁环形缓冲区
    
    使用原子操作实现的高性能环形缓冲区，适用于单生产者单消费者场景
    优化版本：增加溢出检测、性能监控和自适应调整
    """
    
    def __init__(self, size: int, element_size: int):
        """初始化环形缓冲区
        
        Args:
            size: 缓冲区大小（元素个数）
            element_size: 每个元素的字节大小
        """
        self.size = size
        self.element_size = element_size
        self.buffer_size = size * element_size
        
        # 计算共享内存总大小：数据缓冲区 + 读写位置 + 统计信息
        metadata_size = 8 + 8 + 64  # write_pos(8) + read_pos(8) + stats(8*8)
        total_size = self.buffer_size + metadata_size
        
        # 创建共享内存
        self.shm = shared_memory.SharedMemory(create=True, size=total_size)
        
        # 设置内存布局
        self.buffer = np.frombuffer(self.shm.buf[:self.buffer_size], dtype=np.uint8)
        
        # 读写位置存储在共享内存中，确保多进程间同步
        self._write_pos_ptr = np.frombuffer(self.shm.buf[self.buffer_size:self.buffer_size+8], dtype=np.int64)
        self._read_pos_ptr = np.frombuffer(self.shm.buf[self.buffer_size+8:self.buffer_size+16], dtype=np.int64)
        
        # 性能统计（使用共享内存存储）
        self._stats_buffer = np.frombuffer(self.shm.buf[self.buffer_size+16:self.buffer_size+80], dtype=np.int64)
        
        # 初始化读写位置和统计信息
        self._write_pos_ptr[0] = 0
        self._read_pos_ptr[0] = 0
        self._stats_buffer[:] = 0  # 清零所有统计
        
        # 创建锁用于同步（每个进程需要独立的锁）
        self._write_lock = mp.Lock()
        self._read_lock = mp.Lock()
        
        # 高频采集优化参数
        self._high_freq_threshold = int(size * 0.8)  # 80%使用率阈值
        self._critical_threshold = int(size * 0.95)   # 95%临界阈值
        self._last_overflow_time = 0
        self._overflow_warning_interval = 1.0  # 溢出警告间隔（秒）
        
        logger.info(f"创建优化环形缓冲区: 大小={size}, 元素大小={element_size}, 高频阈值={self._high_freq_threshold}")

    @classmethod
    def from_existing_memory(cls, existing_shm: shared_memory.SharedMemory, size: int, element_size: int):
        """从现有共享内存创建环形缓冲区实例
        
        Args:
            existing_shm: 现有的共享内存对象
            size: 缓冲区大小（元素个数）
            element_size: 每个元素的字节大小
            
        Returns:
            LockFreeRingBuffer: 连接到现有共享内存的环形缓冲区实例
        """
        # 创建新实例但不初始化共享内存
        instance = cls.__new__(cls)
        
        # 设置基本属性
        instance.size = size
        instance.element_size = element_size
        instance.buffer_size = size * element_size
        
        # 使用现有共享内存
        instance.shm = existing_shm
        
        # 设置内存布局（与__init__中相同）
        instance.buffer = np.frombuffer(instance.shm.buf[:instance.buffer_size], dtype=np.uint8)
        
        # 读写位置存储在共享内存中
        instance._write_pos_ptr = np.frombuffer(instance.shm.buf[instance.buffer_size:instance.buffer_size+8], dtype=np.int64)
        instance._read_pos_ptr = np.frombuffer(instance.shm.buf[instance.buffer_size+8:instance.buffer_size+16], dtype=np.int64)
        
        # 性能统计
        instance._stats_buffer = np.frombuffer(instance.shm.buf[instance.buffer_size+16:instance.buffer_size+80], dtype=np.int64)
        
        # 创建锁用于同步
        instance._write_lock = mp.Lock()
        instance._read_lock = mp.Lock()
        
        # 高频采集优化参数
        instance._high_freq_threshold = int(size * 0.8)
        instance._critical_threshold = int(size * 0.95)
        instance._last_overflow_time = 0
        instance._overflow_warning_interval = 1.0
        
        logger.info(f"连接到现有环形缓冲区: 大小={size}, 元素大小={element_size}")
        return instance

    def write(self, data: bytes) -> bool:
        """写入数据 - 优化版本
        
        Args:
            data: 要写入的数据
            
        Returns:
            bool: 写入成功返回True，失败返回False
        """
        if len(data) != self.element_size:
            return False
        
        with self._write_lock:
            current_write = self._write_pos_ptr[0]
            next_write = (current_write + 1) % self.size
            
            # 检查缓冲区是否已满
            if next_write == self._read_pos_ptr[0]:
                self._stats_buffer[2] += 1  # overflow_count
                current_time = time.time()
                
                # 限制溢出警告频率
                if current_time - self._last_overflow_time > self._overflow_warning_interval:
                    logger.warning(f"环形缓冲区溢出 (第{self._stats_buffer[2]}次)")
                    self._last_overflow_time = current_time
                return False
            
            # 写入数据
            start_idx = current_write * self.element_size
            end_idx = start_idx + self.element_size
            self.buffer[start_idx:end_idx] = np.frombuffer(data, dtype=np.uint8)
            
            # 更新写位置和统计
            self._write_pos_ptr[0] = next_write
            self._stats_buffer[0] += 1  # total_writes
            
            # 更新最大使用率
            current_usage = self._get_usage_count()
            if current_usage > self._stats_buffer[4]:
                self._stats_buffer[4] = current_usage
                
            # 高频采集预警
            if current_usage >= self._critical_threshold:
                logger.critical(f"环形缓冲区使用率达到临界值: {current_usage}/{self.size} ({current_usage/self.size*100:.1f}%)")
            elif current_usage >= self._high_freq_threshold:
                logger.warning(f"环形缓冲区高使用率: {current_usage}/{self.size} ({current_usage/self.size*100:.1f}%)")
            
        return True

    def read(self) -> Optional[bytes]:
        """读取数据 - 优化版本
        
        Returns:
            Optional[bytes]: 读取到的数据，如果缓冲区为空则返回None
        """
        with self._read_lock:
            current_read = self._read_pos_ptr[0]
            
            # 检查是否有数据可读
            if current_read == self._write_pos_ptr[0]:
                self._stats_buffer[3] += 1  # underflow_count
                return None  # 缓冲区空
            
            # 读取数据
            start_idx = current_read * self.element_size
            end_idx = start_idx + self.element_size
            data = bytes(self.buffer[start_idx:end_idx])
            
            # 更新读位置和统计
            self._read_pos_ptr[0] = (current_read + 1) % self.size
            self._stats_buffer[1] += 1  # total_reads
            
        return data

    def get_stats(self) -> Dict[str, int]:
        """获取缓冲区统计信息
        
        Returns:
            Dict[str, int]: 统计信息字典
        """
        return {
            'total_writes': int(self._stats_buffer[0]),
            'total_reads': int(self._stats_buffer[1]),
            'overflow_count': int(self._stats_buffer[2]),
            'underflow_count': int(self._stats_buffer[3]),
            'max_usage': int(self._stats_buffer[4]),
            'current_usage': self._get_usage_count(),
            'usage_ratio': self.get_usage_ratio()
        }

    def cleanup(self):
        """清理共享内存资源"""
        try:
            # 清除对共享内存缓冲区的引用
            if hasattr(self, 'buffer'):
                del self.buffer
            if hasattr(self, '_write_pos_ptr'):
                del self._write_pos_ptr
            if hasattr(self, '_read_pos_ptr'):
                del self._read_pos_ptr
            if hasattr(self, '_stats_buffer'):
                del self._stats_buffer
                
            # 关闭并删除共享内存
            if hasattr(self, 'shm'):
                self.shm.close()
                self.shm.unlink()
                del self.shm
        except Exception as e:
            logger.warning(f"清理共享内存时出错: {e}")

    def _get_usage_count(self) -> int:
        """获取当前使用的元素数量
        
        Returns:
            int: 当前缓冲区中的元素数量
        """
        write_pos = self._write_pos_ptr[0]
        read_pos = self._read_pos_ptr[0]
        if write_pos >= read_pos:
            return write_pos - read_pos
        else:
            return self.size - read_pos + write_pos

    def get_usage_ratio(self) -> float:
        """获取使用率
        
        Returns:
            float: 缓冲区使用率（0.0-1.0）
        """
        return self._get_usage_count() / self.size


class BaseProcess(ABC):
    """基础进程类"""
    
    def __init__(self, process_type: ProcessType, config: ProcessConfig):
        """初始化基础进程
        
        Args:
            process_type: 进程类型
            config: 进程配置
        """
        self.process_type = process_type
        self.config = config
        self.running = False
        
    @abstractmethod
    def initialize(self):
        """初始化进程"""
        pass
        
    @abstractmethod
    def run(self):
        """运行进程"""
        pass
        
    @abstractmethod
    def cleanup(self):
        """清理资源"""
        pass


class DoubleBuffer:
    """双缓冲区实现"""
    
    def __init__(self, buffer_size: int, dtype: np.dtype = np.float32):
        """初始化双缓冲区
        
        Args:
            buffer_size: 缓冲区大小
            dtype: 数据类型
        """
        self.buffer_size = buffer_size
        self.dtype = dtype
        self.buffer_a = np.zeros(buffer_size, dtype=dtype)
        self.buffer_b = np.zeros(buffer_size, dtype=dtype)
        self.active_buffer = 0  # 0表示buffer_a，1表示buffer_b
        self.lock = threading.Lock()
        
    def get_write_buffer(self) -> np.ndarray:
        """获取写缓冲区"""
        with self.lock:
            if self.active_buffer == 0:
                return self.buffer_a
            else:
                return self.buffer_b
                
    def get_read_buffer(self) -> np.ndarray:
        """获取读缓冲区"""
        with self.lock:
            if self.active_buffer == 0:
                return self.buffer_b
            else:
                return self.buffer_a
                
    def swap_buffers(self):
        """交换缓冲区"""
        with self.lock:
            self.active_buffer = 1 - self.active_buffer