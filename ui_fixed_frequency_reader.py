#!/usr/bin/env python3
"""
固定频率UI数据读取器

提供稳定的30Hz固定频率数据读取机制，确保UI刷新不受数据采集频率影响：
1. 精确的30Hz定时器
2. 数据缓存读取接口
3. 自适应负载均衡
4. 性能监控和统计
"""

import time
import threading
import numpy as np
from typing import Optional, Dict, Any, Callable
from dataclasses import dataclass
from queue import Queue, Empty
import psutil

from utils.logger import get_logger
from multiprocess_ui_cache_manager import MultiprocessUICacheManager

logger = get_logger(__name__)


@dataclass
class ReaderConfig:
    """读取器配置"""
    # 频率配置
    target_fps: int = 30              # 目标FPS
    max_frame_time_ms: float = 33.33  # 最大帧时间（1000/30）
    
    # 缓冲配置
    output_queue_size: int = 10       # 输出队列大小
    
    # 性能配置
    timing_precision: float = 0.001   # 定时精度
    load_balance_window: int = 100    # 负载均衡窗口大小
    
    # 监控配置
    stats_update_interval: float = 1.0  # 统计更新间隔


class UIFixedFrequencyReader:
    """固定频率UI数据读取器
    
    以精确的30Hz频率从缓存管理器读取数据，确保UI刷新稳定：
    - 高精度定时器：确保30Hz精确频率
    - 自适应调度：根据系统负载调整
    - 数据预处理：为UI显示优化数据格式
    - 性能监控：实时监控读取性能
    """
    
    def __init__(self, cache_manager: MultiprocessUICacheManager, config: ReaderConfig = None):
        self.cache_manager = cache_manager
        self.config = config or ReaderConfig()
        
        # 计算精确的帧间隔
        self.frame_interval = 1.0 / self.config.target_fps
        
        # 输出队列
        self.output_queue = Queue(maxsize=self.config.output_queue_size)
        
        # 读取器状态
        self.running = False
        self.paused = False
        
        # 定时控制
        self.last_frame_time = 0.0
        self.frame_counter = 0
        
        # 性能统计
        self.stats = {
            'frames_read': 0,
            'actual_fps': 0.0,
            'avg_frame_time_ms': 0.0,
            'max_frame_time_ms': 0.0,
            'cache_miss_count': 0,
            'queue_overflow_count': 0,
            'cpu_usage_percent': 0.0,
            'memory_usage_mb': 0.0
        }
        
        # 性能监控
        self.frame_times = []
        self.last_stats_update = 0.0
        
        # 读取线程
        self.reader_thread = None
        self.stats_thread = None
        
        # 数据回调函数
        self.data_callback: Optional[Callable[[Dict[str, Any]], None]] = None
        
        logger.info(f"固定频率UI数据读取器初始化完成 - 目标FPS: {self.config.target_fps}")

    def start(self, data_callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        """启动读取器
        
        Args:
            data_callback: 数据回调函数，接收读取到的数据
        """
        if self.running:
            return
        
        self.data_callback = data_callback
        self.running = True
        self.paused = False
        
        # 启动读取线程
        self.reader_thread = threading.Thread(
            target=self._reader_loop,
            name="UIFixedFrequencyReader",
            daemon=True
        )
        self.reader_thread.start()
        
        # 启动统计线程
        self.stats_thread = threading.Thread(
            target=self._stats_loop,
            name="UIReaderStats",
            daemon=True
        )
        self.stats_thread.start()
        
        logger.info("固定频率UI数据读取器已启动")

    def stop(self):
        """停止读取器"""
        if not self.running:
            return
        
        self.running = False
        
        # 等待线程结束
        if self.reader_thread and self.reader_thread.is_alive():
            self.reader_thread.join(timeout=2.0)
        if self.stats_thread and self.stats_thread.is_alive():
            self.stats_thread.join(timeout=2.0)
        
        # 清理队列
        while not self.output_queue.empty():
            try:
                self.output_queue.get_nowait()
            except Empty:
                break
        
        logger.info("固定频率UI数据读取器已停止")

    def pause(self):
        """暂停读取"""
        self.paused = True
        logger.info("UI数据读取器已暂停")

    def resume(self):
        """恢复读取"""
        self.paused = False
        logger.info("UI数据读取器已恢复")

    def get_latest_data(self, timeout: float = 0.1) -> Optional[Dict[str, Any]]:
        """获取最新数据（非阻塞）
        
        Args:
            timeout: 超时时间
            
        Returns:
            Dict: 最新的UI数据，如果没有数据则返回None
        """
        try:
            return self.output_queue.get(timeout=timeout)
        except Empty:
            return None

    def get_stats(self) -> Dict[str, Any]:
        """获取读取器统计信息"""
        return {
            **self.stats,
            'running': self.running,
            'paused': self.paused,
            'queue_size': self.output_queue.qsize(),
            'frame_interval_ms': self.frame_interval * 1000,
            'cache_stats': self.cache_manager.get_cache_stats()
        }

    def _reader_loop(self):
        """读取器主循环"""
        logger.info("固定频率读取循环已启动")
        
        # 初始化定时
        self.last_frame_time = time.time()
        next_frame_time = self.last_frame_time + self.frame_interval
        
        while self.running:
            try:
                current_time = time.time()
                
                # 检查是否到了下一帧时间
                if current_time >= next_frame_time:
                    if not self.paused:
                        self._process_frame(current_time)
                    
                    # 计算下一帧时间
                    next_frame_time += self.frame_interval
                    
                    # 防止时间漂移
                    if next_frame_time < current_time:
                        next_frame_time = current_time + self.frame_interval
                
                # 精确休眠到下一帧
                sleep_time = next_frame_time - time.time()
                if sleep_time > 0:
                    if sleep_time > self.config.timing_precision:
                        time.sleep(sleep_time - self.config.timing_precision)
                    
                    # 忙等待最后的精确时间
                    while time.time() < next_frame_time:
                        pass
                
            except Exception as e:
                logger.error(f"读取循环错误: {e}")
                time.sleep(0.01)
        
        logger.info("固定频率读取循环已停止")

    def _process_frame(self, current_time: float):
        """处理单帧数据"""
        frame_start_time = current_time
        
        try:
            # 从缓存管理器读取数据
            cache_data = self.cache_manager.read_ui_data()
            
            if cache_data is None:
                self.stats['cache_miss_count'] += 1
                return
            
            # 构建UI数据包
            ui_data = {
                'data': cache_data['data'],
                'timestamp': cache_data['timestamp'],
                'frame_number': self.frame_counter,
                'reader_timestamp': current_time,
                'sample_rate': cache_data['sample_rate'],
                'channels': cache_data['channels'],
                'cache_size': cache_data['cache_size']
            }
            
            # 添加到输出队列
            try:
                self.output_queue.put_nowait(ui_data)
            except:
                # 队列满时，移除最旧的数据
                try:
                    self.output_queue.get_nowait()
                    self.output_queue.put_nowait(ui_data)
                except Empty:
                    pass
                self.stats['queue_overflow_count'] += 1
            
            # 调用数据回调
            if self.data_callback:
                self.data_callback(ui_data)
            
            # 更新统计
            frame_time = (time.time() - frame_start_time) * 1000
            self.frame_times.append(frame_time)
            
            # 限制帧时间历史长度
            if len(self.frame_times) > self.config.load_balance_window:
                self.frame_times.pop(0)
            
            self.stats['frames_read'] += 1
            self.frame_counter += 1
            
            # 更新最大帧时间
            if frame_time > self.stats['max_frame_time_ms']:
                self.stats['max_frame_time_ms'] = frame_time
            
        except Exception as e:
            logger.error(f"处理帧数据失败: {e}")

    def _stats_loop(self):
        """统计更新循环"""
        logger.info("统计更新循环已启动")
        
        last_frame_count = 0
        last_time = time.time()
        
        while self.running:
            try:
                current_time = time.time()
                time_delta = current_time - last_time
                
                if time_delta >= self.config.stats_update_interval:
                    # 计算实际FPS
                    frame_delta = self.stats['frames_read'] - last_frame_count
                    self.stats['actual_fps'] = frame_delta / time_delta
                    
                    # 计算平均帧时间
                    if self.frame_times:
                        self.stats['avg_frame_time_ms'] = np.mean(self.frame_times)
                    
                    # 更新系统资源使用
                    process = psutil.Process()
                    self.stats['cpu_usage_percent'] = process.cpu_percent()
                    self.stats['memory_usage_mb'] = process.memory_info().rss / 1024 / 1024
                    
                    # 更新计数器
                    last_frame_count = self.stats['frames_read']
                    last_time = current_time
                
                time.sleep(0.1)
                
            except Exception as e:
                logger.error(f"统计更新错误: {e}")
                time.sleep(1.0)
        
        logger.info("统计更新循环已停止")

    def _adaptive_timing_adjustment(self):
        """自适应定时调整
        
        根据系统负载和性能表现调整定时策略
        """
        if len(self.frame_times) < 10:
            return
        
        # 计算帧时间统计
        avg_frame_time = np.mean(self.frame_times[-10:])
        max_frame_time = np.max(self.frame_times[-10:])
        
        # 如果帧时间过长，调整定时精度
        if avg_frame_time > self.config.max_frame_time_ms * 0.8:
            self.config.timing_precision = min(0.005, self.config.timing_precision * 1.1)
        elif avg_frame_time < self.config.max_frame_time_ms * 0.3:
            self.config.timing_precision = max(0.0001, self.config.timing_precision * 0.9)


def create_fixed_frequency_reader(
    cache_manager: MultiprocessUICacheManager,
    target_fps: int = 30,
    data_callback: Optional[Callable[[Dict[str, Any]], None]] = None
) -> UIFixedFrequencyReader:
    """创建固定频率读取器的工厂函数
    
    Args:
        cache_manager: UI数据缓存管理器
        target_fps: 目标FPS
        data_callback: 数据回调函数
        
    Returns:
        UIFixedFrequencyReader: 配置好的读取器实例
    """
    config = ReaderConfig(target_fps=target_fps)
    reader = UIFixedFrequencyReader(cache_manager, config)
    
    if data_callback:
        reader.start(data_callback)
    
    return reader