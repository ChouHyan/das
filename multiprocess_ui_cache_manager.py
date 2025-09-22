#!/usr/bin/env python3
"""
多进程UI数据缓存管理器

重新设计的缓存系统，完全支持多进程环境：
1. 分离线程逻辑，使缓存管理器可序列化
2. 使用共享内存和信号量进行进程间通信
3. 提供独立的缓存更新进程
4. 优化内存管理和资源清理
"""

import time
import numpy as np
import multiprocessing as mp
from multiprocessing import shared_memory, Process, Value, Array, Event
from typing import Optional, Dict, Any, Tuple
from dataclasses import dataclass
import ctypes
import struct

from utils.logger import get_logger
from high_performance_multiprocess_architecture import LockFreeRingBuffer

logger = get_logger(__name__)


@dataclass
class MultiprocessCacheConfig:
    """多进程缓存配置"""
    # 缓存大小配置
    high_freq_buffer_size: int = 100      # 高频缓存大小
    ui_cache_size: int = 50               # UI缓存大小
    
    # 数据配置
    data_channels: int = 8                # 数据通道数
    samples_per_frame: int = 1024         # 每帧样本数
    
    # 频率配置
    cache_update_freq: float = 30.0       # 缓存更新频率 (Hz)
    
    # 性能配置
    max_batch_size: int = 10              # 最大批处理大小


class MultiprocessUICacheManager:
    """多进程UI数据缓存管理器
    
    完全支持多进程环境的缓存管理器：
    - 无线程对象，可序列化
    - 使用共享内存进行进程间通信
    - 提供简洁的读写接口
    """
    
    def __init__(self, config: MultiprocessCacheConfig):
        """初始化多进程缓存管理器
        
        参数:
            config: 缓存配置
        """
        self.config = config
        
        # 计算数据大小
        self.element_size = config.data_channels * config.samples_per_frame * 8  # float64
        
        # 创建高频环形缓冲区
        self.high_freq_buffer = LockFreeRingBuffer(
            size=config.high_freq_buffer_size,
            element_size=self.element_size
        )
        
        # 创建UI缓存共享内存
        ui_cache_size = config.ui_cache_size * self.element_size
        self.ui_cache_shm = shared_memory.SharedMemory(
            create=True,
            size=ui_cache_size + 64  # 额外空间用于元数据
        )
        
        # UI缓存元数据 (在共享内存开头)
        self.ui_cache_meta = np.frombuffer(
            self.ui_cache_shm.buf[:64], 
            dtype=np.int32
        )
        # [write_pos, read_pos, count, reserved...]
        self.ui_cache_meta[:] = 0
        
        # UI缓存数据区
        ui_cache_data_size = config.ui_cache_size * self.element_size
        self.ui_cache_data = np.frombuffer(
            self.ui_cache_shm.buf[64:64+ui_cache_data_size],
            dtype=np.uint8
        )
        
        # 进程控制
        self.cache_update_process = None
        self.should_stop = Event()
        
        # 统计信息 (使用共享变量)
        self.stats_shm = shared_memory.SharedMemory(create=True, size=64)
        self.stats = np.frombuffer(self.stats_shm.buf, dtype=np.int64)
        # [total_writes, total_reads, cache_hits, cache_misses, update_cycles]
        self.stats[:] = 0
        
        logger.info(f"多进程UI缓存管理器初始化完成 - 高频缓存:{config.high_freq_buffer_size}, UI缓存:{config.ui_cache_size}")

    def write_high_freq_data(self, data: np.ndarray) -> bool:
        """写入高频数据到环形缓冲区
        
        参数:
            data: 数据数组 (channels, samples)
            
        返回:
            bool: 写入是否成功
        """
        try:
            # 序列化数据
            if data.dtype != np.float64:
                data = data.astype(np.float64)
            
            serialized_data = data.tobytes()
            
            # 写入环形缓冲区
            success = self.high_freq_buffer.write(serialized_data)
            
            if success:
                self.stats[0] += 1  # total_writes
                logger.debug(f"成功写入高频数据: {len(serialized_data)} 字节")
            else:
                logger.debug("高频缓冲区已满，写入失败")
                
            return success
            
        except Exception as e:
            logger.error(f"写入高频数据失败: {e}")
            return False

    def read_ui_data(self) -> Optional[np.ndarray]:
        """从UI缓存读取数据
        
        返回:
            Optional[np.ndarray]: 数据数组或None
        """
        try:
            # 检查UI缓存是否有数据
            write_pos = self.ui_cache_meta[0]
            read_pos = self.ui_cache_meta[1]
            count = self.ui_cache_meta[2]
            
            if count == 0:
                # UI缓存为空，尝试从高频缓冲区读取
                serialized_data = self.high_freq_buffer.read()
                if serialized_data:
                    data = self._deserialize_data(serialized_data)
                    self.stats[1] += 1  # total_reads
                    self.stats[3] += 1  # cache_misses
                    logger.debug("从高频缓冲区读取数据")
                    return data
                return None
            
            # 从UI缓存读取
            start_idx = read_pos * self.element_size
            end_idx = start_idx + self.element_size
            data_bytes = bytes(self.ui_cache_data[start_idx:end_idx])
            data = self._deserialize_data(data_bytes)
            
            # 更新读取位置
            self.ui_cache_meta[1] = (read_pos + 1) % self.config.ui_cache_size
            self.ui_cache_meta[2] = count - 1
            
            self.stats[1] += 1  # total_reads
            self.stats[2] += 1  # cache_hits
            logger.debug("从UI缓存读取数据")
            return data
            
        except Exception as e:
            logger.error(f"读取UI数据失败: {e}")
            return None

    def _deserialize_data(self, data_bytes: bytes) -> np.ndarray:
        """反序列化数据
        
        参数:
            data_bytes: 序列化的数据字节
            
        返回:
            np.ndarray: 反序列化的数据数组
        """
        return np.frombuffer(data_bytes, dtype=np.float64).reshape(
            self.config.data_channels, 
            self.config.samples_per_frame
        )

    def start_cache_update_process(self):
        """启动缓存更新进程"""
        if self.cache_update_process is None or not self.cache_update_process.is_alive():
            self.should_stop.clear()
            self.cache_update_process = Process(
                target=self._cache_update_worker,
                args=(
                    self.high_freq_buffer,
                    self.ui_cache_shm.name,
                    self.stats_shm.name,
                    self.config,
                    self.should_stop
                )
            )
            self.cache_update_process.start()
            logger.info("缓存更新进程已启动")

    def stop_cache_update_process(self):
        """停止缓存更新进程"""
        if self.cache_update_process and self.cache_update_process.is_alive():
            self.should_stop.set()
            self.cache_update_process.join(timeout=5.0)
            if self.cache_update_process.is_alive():
                self.cache_update_process.terminate()
                self.cache_update_process.join()
            logger.info("缓存更新进程已停止")

    @staticmethod
    def _cache_update_worker(high_freq_buffer, ui_cache_shm_name, stats_shm_name, config, should_stop):
        """缓存更新工作进程
        
        参数:
            high_freq_buffer: 高频环形缓冲区
            ui_cache_shm_name: UI缓存共享内存名称
            stats_shm_name: 统计信息共享内存名称
            config: 缓存配置
            should_stop: 停止事件
        """
        logger.info("缓存更新工作进程启动")
        
        try:
            # 连接到共享内存
            ui_cache_shm = shared_memory.SharedMemory(name=ui_cache_shm_name)
            stats_shm = shared_memory.SharedMemory(name=stats_shm_name)
            
            # 映射共享内存
            ui_cache_meta = np.frombuffer(ui_cache_shm.buf[:64], dtype=np.int32)
            element_size = config.data_channels * config.samples_per_frame * 8
            ui_cache_data_size = config.ui_cache_size * element_size
            ui_cache_data = np.frombuffer(
                ui_cache_shm.buf[64:64+ui_cache_data_size],
                dtype=np.uint8
            )
            
            stats = np.frombuffer(stats_shm.buf, dtype=np.int64)
            
            update_interval = 1.0 / config.cache_update_freq
            
            while not should_stop.is_set():
                try:
                    # 批量从高频缓冲区读取数据
                    batch_count = 0
                    max_batch = min(config.max_batch_size, config.ui_cache_size // 2)
                    
                    while batch_count < max_batch and not should_stop.is_set():
                        serialized_data = high_freq_buffer.read()
                        if not serialized_data:
                            break
                        
                        # 检查UI缓存是否有空间
                        write_pos = ui_cache_meta[0]
                        count = ui_cache_meta[2]
                        
                        if count >= config.ui_cache_size:
                            # UI缓存已满，跳过最旧的数据
                            ui_cache_meta[1] = (ui_cache_meta[1] + 1) % config.ui_cache_size
                            ui_cache_meta[2] = count - 1
                        
                        # 写入UI缓存
                        start_idx = write_pos * element_size
                        end_idx = start_idx + element_size
                        ui_cache_data[start_idx:end_idx] = np.frombuffer(serialized_data, dtype=np.uint8)
                        ui_cache_meta[0] = (write_pos + 1) % config.ui_cache_size
                        ui_cache_meta[2] = min(ui_cache_meta[2] + 1, config.ui_cache_size)
                        
                        batch_count += 1
                    
                    if batch_count > 0:
                        stats[4] += 1  # update_cycles
                        logger.debug(f"缓存更新: 处理了 {batch_count} 个数据包")
                    
                    # 控制更新频率
                    time.sleep(update_interval)
                    
                except Exception as e:
                    logger.error(f"缓存更新循环异常: {e}")
                    time.sleep(0.1)
            
            # 清理资源 - 先清除numpy数组引用
            del ui_cache_meta
            del ui_cache_data
            del stats
            
            ui_cache_shm.close()
            stats_shm.close()
            
        except Exception as e:
            logger.error(f"缓存更新工作进程异常: {e}")
        
        logger.info("缓存更新工作进程结束")

    def get_cache_stats(self) -> Dict[str, Any]:
        """获取缓存统计信息
        
        返回:
            Dict[str, Any]: 统计信息
        """
        try:
            # 获取环形缓冲区统计
            ring_stats = self.high_freq_buffer.get_stats()
            
            # 获取UI缓存统计
            ui_count = self.ui_cache_meta[2]
            ui_usage = ui_count / self.config.ui_cache_size
            
            return {
                'high_freq_buffer': ring_stats,
                'ui_cache': {
                    'current_count': int(ui_count),
                    'max_size': self.config.ui_cache_size,
                    'usage_ratio': ui_usage
                },
                'operations': {
                    'total_writes': int(self.stats[0]),
                    'total_reads': int(self.stats[1]),
                    'cache_hits': int(self.stats[2]),
                    'cache_misses': int(self.stats[3]),
                    'update_cycles': int(self.stats[4])
                },
                'performance': {
                    'hit_rate': self.stats[2] / max(self.stats[1], 1),
                    'write_success_rate': ring_stats.get('usage_ratio', 0.0)
                }
            }
            
        except Exception as e:
            logger.error(f"获取缓存统计失败: {e}")
            return {}

    def cleanup(self):
        """清理资源"""
        try:
            logger.info("开始清理多进程UI缓存管理器资源")
            
            # 停止缓存更新进程
            self.stop_cache_update_process()
            
            # 清理高频缓冲区
            if hasattr(self, 'high_freq_buffer'):
                self.high_freq_buffer.cleanup()
            
            # 清理UI缓存共享内存 - 先清除numpy数组引用
            if hasattr(self, 'ui_cache_shm'):
                try:
                    # 清除对共享内存的numpy数组引用
                    if hasattr(self, 'ui_cache_meta'):
                        del self.ui_cache_meta
                    if hasattr(self, 'ui_cache_data'):
                        del self.ui_cache_data
                    
                    self.ui_cache_shm.close()
                    self.ui_cache_shm.unlink()
                    del self.ui_cache_shm
                except Exception as e:
                    logger.warning(f"清理UI缓存共享内存时出现警告: {e}")
            
            # 清理统计信息共享内存 - 先清除numpy数组引用
            if hasattr(self, 'stats_shm'):
                try:
                    # 清除对共享内存的numpy数组引用
                    if hasattr(self, 'stats'):
                        del self.stats
                    
                    self.stats_shm.close()
                    self.stats_shm.unlink()
                    del self.stats_shm
                except Exception as e:
                    logger.warning(f"清理统计共享内存时出现警告: {e}")
            
            logger.info("多进程UI缓存管理器资源清理完成")
            
        except Exception as e:
            logger.error(f"清理多进程UI缓存管理器失败: {e}")

    def __del__(self):
        """析构函数"""
        try:
            self.cleanup()
        except Exception:
            pass  # 析构函数中不应该抛出异常


def create_cache_manager(config: MultiprocessCacheConfig) -> MultiprocessUICacheManager:
    """创建缓存管理器的工厂函数
    
    参数:
        config: 缓存配置
        
    返回:
        MultiprocessUICacheManager: 缓存管理器实例
    """
    return MultiprocessUICacheManager(config)