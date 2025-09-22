#!/usr/bin/env python3
"""
数据采集进程实现

负责5000Hz及以上频率的数据采集，使用专用I/O线程和缓冲管理线程
实现实时优先级调度和固定CPU核心绑定
"""

import time
import threading
import numpy as np
from concurrent.futures import ThreadPoolExecutor
from queue import Queue, Empty, Full
from typing import Optional, Callable, Dict, Any
import psutil
from dataclasses import dataclass

from high_performance_multiprocess_architecture import (
    BaseProcess, ProcessType, ProcessConfig, LockFreeRingBuffer, 
    DoubleBuffer, SharedMemoryConfig
)
from utils.logger import get_logger
from core.worker.parallel_process_manager import MemoryPool
from multiprocess_ui_cache_manager import MultiprocessUICacheManager, MultiprocessCacheConfig

logger = get_logger(__name__)


@dataclass
class SensorConfig:
    """传感器配置"""
    sensor_id: str
    sample_rate: int  # Hz
    channels: int
    data_type: np.dtype
    buffer_size: int


class HighFrequencyDataCollector:
    """高频数据采集器"""
    
    def __init__(self, sensor_config: SensorConfig, callback: Callable[[np.ndarray], None]):
        self.sensor_config = sensor_config
        self.callback = callback
        self.collecting = False
        
        # 计算采集间隔
        self.sample_interval = 1.0 / sensor_config.sample_rate
        
        # 数据缓冲区
        self.data_buffer = np.zeros(
            (sensor_config.buffer_size, sensor_config.channels),
            dtype=sensor_config.data_type
        )
        self.buffer_index = 0
        
        # 性能统计
        self.samples_collected = 0
        self.last_stats_time = time.time()
        self.actual_sample_rate = 0.0
        
        logger.info(f"高频数据采集器初始化: {sensor_config.sensor_id}, "
                   f"采样率={sensor_config.sample_rate}Hz")
    
    def start_collection(self):
        """开始数据采集"""
        self.collecting = True
        self.collection_thread = threading.Thread(
            target=self._collection_loop,
            name=f"DataCollector_{self.sensor_config.sensor_id}",
            daemon=True
        )
        self.collection_thread.start()
        logger.info(f"开始数据采集: {self.sensor_config.sensor_id}")
    
    def stop_collection(self):
        """停止数据采集"""
        self.collecting = False
        if hasattr(self, 'collection_thread'):
            self.collection_thread.join(timeout=2.0)
        logger.info(f"停止数据采集: {self.sensor_config.sensor_id}")
    
    def _collection_loop(self):
        """数据采集循环"""
        next_sample_time = time.time()
        
        while self.collecting:
            try:
                current_time = time.time()
                
                # 精确时间控制
                if current_time < next_sample_time:
                    sleep_time = next_sample_time - current_time
                    if sleep_time > 0.001:  # 大于1ms才sleep
                        time.sleep(sleep_time * 0.9)  # 提前一点醒来
                    continue
                
                # 采集数据
                data = self._acquire_sample()
                
                # 存储到缓冲区
                self.data_buffer[self.buffer_index] = data
                self.buffer_index = (self.buffer_index + 1) % self.sensor_config.buffer_size
                
                # 如果缓冲区满了，触发回调
                if self.buffer_index == 0:
                    self.callback(self.data_buffer.copy())
                
                # 更新统计信息
                self.samples_collected += 1
                self._update_stats()
                
                # 计算下一次采样时间
                next_sample_time += self.sample_interval
                
                # 如果延迟太大，重置时间基准
                if current_time - next_sample_time > self.sample_interval * 2:
                    next_sample_time = current_time + self.sample_interval
                    logger.warning(f"采集延迟过大，重置时间基准: {self.sensor_config.sensor_id}")
                    
            except Exception as e:
                logger.error(f"数据采集错误: {e}")
                time.sleep(0.001)  # 短暂延迟后继续
    
    def _acquire_sample(self) -> np.ndarray:
        """采集单个样本 - 模拟实现"""
        # 这里应该是实际的硬件接口调用
        # 目前使用模拟数据
        return np.random.randn(self.sensor_config.channels).astype(self.sensor_config.data_type)
    
    def _update_stats(self):
        """更新性能统计"""
        current_time = time.time()
        if current_time - self.last_stats_time >= 1.0:  # 每秒更新一次
            elapsed = current_time - self.last_stats_time
            self.actual_sample_rate = self.samples_collected / elapsed
            
            # 重置计数器
            self.samples_collected = 0
            self.last_stats_time = current_time
            
            # 检查采样率偏差
            rate_error = abs(self.actual_sample_rate - self.sensor_config.sample_rate)
            if rate_error > self.sensor_config.sample_rate * 0.01:  # 1%误差
                logger.warning(f"采样率偏差: 期望={self.sensor_config.sample_rate}Hz, "
                             f"实际={self.actual_sample_rate:.1f}Hz")
    
    def get_stats(self) -> Dict[str, float]:
        """获取统计信息"""
        return {
            'actual_sample_rate': self.actual_sample_rate,
            'target_sample_rate': self.sensor_config.sample_rate,
            'rate_accuracy': (1.0 - abs(self.actual_sample_rate - self.sensor_config.sample_rate) 
                            / self.sensor_config.sample_rate) * 100
        }


class BufferManager:
    """缓冲区管理器 - 支持多种缓冲区类型"""
    
    def __init__(self, buffer_configs: Dict[str, Dict], shared_memory_manager=None):
        """初始化缓冲区管理器
        
        Args:
            buffer_configs: 缓冲区配置字典
            shared_memory_manager: 共享内存管理器，用于连接现有共享内存
        """
        self.ring_buffers = {}
        self.double_buffers = {}
        self.shared_memory_manager = shared_memory_manager
        
        # 创建各种类型的缓冲区
        for name, config in buffer_configs.items():
            buffer_type = config.get('type', 'ring')
            
            if buffer_type == 'ring':
                # 如果有共享内存管理器，尝试连接现有的环形缓冲区
                if self.shared_memory_manager and hasattr(self.shared_memory_manager, 'get_ring_buffer'):
                    try:
                        self.ring_buffers[name] = self.shared_memory_manager.get_ring_buffer(name)
                        logger.info(f"连接到现有环形缓冲区: {name}")
                    except Exception as e:
                        logger.warning(f"无法连接到现有环形缓冲区 {name}: {e}, 创建新的")
                        self.ring_buffers[name] = LockFreeRingBuffer(
                            size=config['size'],
                            element_size=config['element_size']
                        )
                else:
                    # 创建新的环形缓冲区
                    self.ring_buffers[name] = LockFreeRingBuffer(
                        size=config['size'],
                        element_size=config['element_size']
                    )
            elif buffer_type == 'double':
                self.double_buffers[name] = DoubleBuffer(
                    buffer_size=config['size'],
                    dtype=config.get('dtype', np.float32)
                )
        
        # 缓冲区使用统计
        self.buffer_stats = {name: {'writes': 0, 'reads': 0, 'overflows': 0} 
                           for name in buffer_configs.keys()}
        
        logger.info(f"缓冲区管理器初始化: {len(buffer_configs)}个缓冲区")
    
    def write_to_ring_buffer(self, name: str, data: bytes) -> bool:
        """写入环形缓冲区"""
        if name not in self.ring_buffers:
            return False
        
        success = self.ring_buffers[name].write(data)
        
        if success:
            self.buffer_stats[name]['writes'] += 1
        else:
            self.buffer_stats[name]['overflows'] += 1
            logger.warning(f"环形缓冲区溢出: {name}")
        
        return success
    
    def read_from_ring_buffer(self, name: str) -> Optional[bytes]:
        """从环形缓冲区读取"""
        if name not in self.ring_buffers:
            return None
        
        data = self.ring_buffers[name].read()
        if data is not None:
            self.buffer_stats[name]['reads'] += 1
        
        return data
    
    def write_to_double_buffer(self, name: str, data: np.ndarray):
        """写入双缓冲区"""
        if name not in self.double_buffers:
            return
        
        write_buffer = self.double_buffers[name].get_write_buffer()
        np.copyto(write_buffer[:len(data)], data)
        self.double_buffers[name].swap_buffers()
        
        self.buffer_stats[name]['writes'] += 1
    
    def read_from_double_buffer(self, name: str) -> Optional[np.ndarray]:
        """从双缓冲区读取"""
        if name not in self.double_buffers:
            return None
        
        read_buffer = self.double_buffers[name].get_read_buffer()
        self.buffer_stats[name]['reads'] += 1
        
        return read_buffer.copy()
    
    def get_buffer_stats(self) -> Dict[str, Dict]:
        """获取缓冲区统计信息"""
        return self.buffer_stats.copy()
    
    def cleanup(self):
        """清理缓冲区资源"""
        for ring_buffer in self.ring_buffers.values():
            ring_buffer.cleanup()
        
        self.ring_buffers.clear()
        self.double_buffers.clear()
        logger.info("缓冲区资源已清理")


class DataAcquisitionProcess(BaseProcess):
    """数据采集进程实现"""
    
    def __init__(self, process_type: ProcessType, config: ProcessConfig):
        super().__init__(process_type, config)
        
        # 传感器配置
        self.sensor_configs = self._create_sensor_configs()
        
        # 数据采集器
        self.collectors = {}
        
        # 缓冲区管理器
        self.buffer_manager = None
        
        # UI数据缓存管理器 - 新增
        self.ui_cache_manager = None
        
        # 线程池
        self.thread_pool = None
        
        # 数据传输队列
        self.data_queue = Queue(maxsize=1000)
        
        # 性能统计
        self.performance_stats = {
            'total_samples': 0,
            'data_rate_mbps': 0.0,
            'buffer_utilization': 0.0,
            'cpu_usage': 0.0
        }
        
        logger.info("数据采集进程初始化完成")
    
    def _create_sensor_configs(self) -> Dict[str, SensorConfig]:
        """创建传感器配置"""
        configs = {}
        
        # 主传感器 - 5000Hz
        configs['main_sensor'] = SensorConfig(
            sensor_id='main_sensor',
            sample_rate=5000,
            channels=64,
            data_type=np.float32,
            buffer_size=1024
        )
        
        # 辅助传感器 - 1000Hz
        configs['aux_sensor'] = SensorConfig(
            sensor_id='aux_sensor',
            sample_rate=1000,
            channels=16,
            data_type=np.float32,
            buffer_size=256
        )
        
        return configs
    
    def initialize(self):
        """初始化进程"""
        try:
            # 设置进程优先级
            current_process = psutil.Process()
            current_process.nice(psutil.REALTIME_PRIORITY_CLASS if os.name == 'nt' else -20)
            
            # 初始化缓冲区管理器
            buffer_configs = {
                'raw_data_ring': {
                    'type': 'ring',
                    'size': 2048,
                    'element_size': 64 * 4  # 64 channels * 4 bytes (float32)
                },
                'processed_data_double': {
                    'type': 'double',
                    'size': 64 * 1024,  # 64K samples
                    'dtype': np.float32
                }
            }
            
            self.buffer_manager = BufferManager(buffer_configs, self.shared_memory_manager)
            
            # 创建UI缓存管理器
            cache_config = MultiprocessCacheConfig(
                high_freq_buffer_size=1000,  # 高频缓存1000个数据包
                ui_cache_size=50,  # UI缓存50个数据包
                data_channels=64,  # 最大64通道
                samples_per_frame=1024,  # 每帧1024个样本
                cache_update_freq=30.0  # 30Hz UI刷新频率
            )
            self.ui_cache_manager = MultiprocessUICacheManager(cache_config)
            
            # 初始化线程池
            self.thread_pool = ThreadPoolExecutor(
                max_workers=self.config.thread_count,
                thread_name_prefix="DataAcq"
            )
            
            # 创建数据采集器
            for sensor_id, sensor_config in self.sensor_configs.items():
                collector = HighFrequencyDataCollector(
                    sensor_config,
                    callback=lambda data, sid=sensor_id: self._on_data_collected(sid, data)
                )
                self.collectors[sensor_id] = collector
            
            # 连接到共享内存
            raw_data_config = SharedMemoryConfig(
                "raw_data_buffer", 1024*1024*4, np.float32, (1024, 1024)
            )
            self.shared_raw_data = self.shared_memory_manager.attach_shared_memory(
                "raw_data_buffer", raw_data_config
            )
            
            # 获取进程间通信通道
            self.data_semaphore = self.ipc.get_data_channel("acquisition_to_processing")
            self.control_queue = self.ipc.get_control_queue("system_control")
            
            logger.info("数据采集进程初始化完成")
            
        except Exception as e:
            logger.error(f"数据采集进程初始化失败: {e}")
            raise
    
    def run(self):
        """运行进程主循环"""
        try:
            # 启动所有数据采集器
            for collector in self.collectors.values():
                collector.start_collection()
            
            # 启动数据传输线程
            self.thread_pool.submit(self._data_transmission_loop)
            
            # 启动性能监控线程
            self.thread_pool.submit(self._performance_monitoring_loop)
            
            logger.info("数据采集进程开始运行")
            
            # 主循环 - 处理控制指令
            while self.running:
                try:
                    # 检查控制指令
                    if self.control_queue:
                        try:
                            command = self.control_queue.get(timeout=0.1)
                            self._handle_control_command(command)
                        except:
                            pass  # 队列为空
                    
                    time.sleep(0.01)  # 10ms循环间隔
                    
                except Exception as e:
                    logger.error(f"主循环错误: {e}")
                    time.sleep(0.1)
            
        except Exception as e:
            logger.error(f"数据采集进程运行错误: {e}")
        finally:
            self._stop_collectors()
    
    def _on_data_collected(self, sensor_id: str, data: np.ndarray):
        """数据采集回调函数"""
        try:
            # 创建数据包
            data_packet = {
                'sensor_id': sensor_id,
                'data': data,
                'timestamp': time.time(),
                'sample_count': data.shape[0]
            }
            
            # 写入UI缓存管理器 - 新增
            if self.ui_cache_manager:
                self.ui_cache_manager.write_data(data, time.time())
            
            # 原有逻辑：写入数据队列供数据处理进程使用
            try:
                self.data_queue.put_nowait(data_packet)
            except Full:
                logger.warning(f"数据队列已满，丢弃数据包: {sensor_id}")
                
        except Exception as e:
            logger.error(f"数据采集回调错误: {e}")
    
    def _data_transmission_loop(self):
        """数据传输循环"""
        logger.info("数据传输线程启动")
        
        while self.running:
            try:
                # 从队列获取数据
                data_packet = self.data_queue.get(timeout=0.1)
                
                # 写入共享内存
                self._write_to_shared_memory(data_packet)
                
                # 通知数据处理进程
                if self.data_semaphore:
                    self.data_semaphore.release()
                
            except Empty:
                continue
            except Exception as e:
                logger.error(f"数据传输错误: {e}")
                time.sleep(0.001)
    
    def _write_to_shared_memory(self, data_packet: Dict):
        """写入共享内存"""
        try:
            data = data_packet['data']
            
            # 简化的写入逻辑 - 实际应该有更复杂的索引管理
            if data.shape[1] <= self.shared_raw_data.shape[1]:
                rows_to_write = min(data.shape[0], self.shared_raw_data.shape[0])
                self.shared_raw_data[:rows_to_write, :data.shape[1]] = data[:rows_to_write]
            
        except Exception as e:
            logger.error(f"写入共享内存错误: {e}")
    
    def _performance_monitoring_loop(self):
        """性能监控循环"""
        logger.info("性能监控线程启动")
        
        last_sample_count = 0
        last_time = time.time()
        
        while self.running:
            try:
                time.sleep(1.0)  # 每秒更新一次
                
                current_time = time.time()
                current_samples = self.performance_stats['total_samples']
                
                # 计算数据速率
                elapsed = current_time - last_time
                if elapsed > 0:
                    samples_per_sec = (current_samples - last_sample_count) / elapsed
                    # 假设每个样本64个通道，每个通道4字节
                    bytes_per_sec = samples_per_sec * 64 * 4
                    self.performance_stats['data_rate_mbps'] = bytes_per_sec / (1024 * 1024)
                
                # 更新CPU使用率
                self.performance_stats['cpu_usage'] = psutil.Process().cpu_percent()
                
                # 更新缓冲区利用率
                buffer_stats = self.buffer_manager.get_buffer_stats()
                total_operations = sum(stats['writes'] + stats['reads'] 
                                     for stats in buffer_stats.values())
                self.performance_stats['buffer_utilization'] = min(100.0, total_operations / 10.0)
                
                # 记录性能信息
                if self.performance_stats['data_rate_mbps'] > 0:
                    logger.debug(f"性能统计: 数据速率={self.performance_stats['data_rate_mbps']:.2f}MB/s, "
                               f"CPU使用率={self.performance_stats['cpu_usage']:.1f}%")
                
                last_sample_count = current_samples
                last_time = current_time
                
            except Exception as e:
                logger.error(f"性能监控错误: {e}")
    
    def _handle_control_command(self, command: Dict):
        """处理控制指令"""
        try:
            cmd_type = command.get('type')
            
            if cmd_type == 'start_collection':
                sensor_id = command.get('sensor_id')
                if sensor_id in self.collectors:
                    self.collectors[sensor_id].start_collection()
                    logger.info(f"启动传感器采集: {sensor_id}")
            
            elif cmd_type == 'stop_collection':
                sensor_id = command.get('sensor_id')
                if sensor_id in self.collectors:
                    self.collectors[sensor_id].stop_collection()
                    logger.info(f"停止传感器采集: {sensor_id}")
            
            elif cmd_type == 'get_stats':
                stats = self._get_detailed_stats()
                logger.info(f"性能统计: {stats}")
            
            elif cmd_type == 'shutdown':
                logger.info("接收到关闭指令")
                self.running = False
            
        except Exception as e:
            logger.error(f"处理控制指令错误: {e}")
    
    def _get_detailed_stats(self) -> Dict[str, Any]:
        """获取详细统计信息"""
        stats = {
            'process_stats': self.performance_stats.copy(),
            'collector_stats': {},
            'buffer_stats': self.buffer_manager.get_buffer_stats()
        }
        
        for sensor_id, collector in self.collectors.items():
            stats['collector_stats'][sensor_id] = collector.get_stats()
        
        return stats
    
    def _stop_collectors(self):
        """停止所有采集器"""
        for collector in self.collectors.values():
            collector.stop_collection()
        logger.info("所有数据采集器已停止")
    
    def cleanup(self):
        """清理资源"""
        try:
            # 停止数据采集器
            self._stop_collectors()
            
            # 清理缓冲区管理器
            if self.buffer_manager:
                self.buffer_manager.cleanup()
            
            # 清理UI缓存管理器 - 新增
            if self.ui_cache_manager:
                self.ui_cache_manager.cleanup()
            
            # 关闭线程池
            if self.thread_pool:
                self.thread_pool.shutdown(wait=True)
            
            # 清理共享内存
            super().cleanup()
            
            logger.info("数据采集进程清理完成")
            
        except Exception as e:
            logger.error(f"数据采集进程清理失败: {e}")


def main():
    """测试主函数"""
    import multiprocessing as mp
    from high_performance_multiprocess_architecture import ProcessConfig, Priority
    
    # 创建进程配置
    config = ProcessConfig(
        process_type=ProcessType.DATA_ACQUISITION,
        priority=Priority.REALTIME,
        cpu_affinity=[0, 1],
        memory_limit_mb=512,
        thread_count=2,
        buffer_size=8192
    )
    
    # 创建并运行数据采集进程
    process = DataAcquisitionProcess(ProcessType.DATA_ACQUISITION, config)
    
    try:
        process.start()
    except KeyboardInterrupt:
        logger.info("用户中断")
    finally:
        process.stop()


class DataAcquisitionProcess:
    """数据采集进程 - 集成内存池优化"""
    
    def __init__(self, config: Dict[str, Any], shared_memory_manager, ipc_manager):
        self.config = config
        self.shared_memory_manager = shared_memory_manager
        self.ipc_manager = ipc_manager
        
        # 初始化内存池 - 针对高频采集优化
        buffer_size = config.get('buffer_size', 8192)
        pool_size = config.get('memory_pool_size', 2000)  # 增大池大小以支持10000Hz
        
        self.memory_pool = MemoryPool(
            buffer_size=buffer_size,
            pool_size=pool_size,
            enable_preallocation=True,
            enable_numa_optimization=True
        )
        
        # 采集参数
        self.sample_rate = config.get('sample_rate', 10000)
        self.channels = config.get('channels', 1)
        self.buffer_duration = config.get('buffer_duration', 0.1)  # 100ms缓冲
        
        # 计算缓冲区大小
        samples_per_buffer = int(self.sample_rate * self.buffer_duration)
        bytes_per_sample = 2  # int16
        self.buffer_size_bytes = samples_per_buffer * self.channels * bytes_per_sample
        
        # 使用内存池分配主数据缓冲区
        self.data_buffer = self.memory_pool.get_buffer(self.buffer_size_bytes)
        
        # 性能统计
        self.stats = {
            'samples_acquired': 0,
            'buffers_processed': 0,
            'memory_allocations': 0,
            'allocation_time_total': 0.0,
            'last_allocation_time': 0.0
        }
        
        logger.info(f"数据采集进程初始化 - 采样率: {self.sample_rate}Hz, "
                   f"通道数: {self.channels}, 缓冲区大小: {self.buffer_size_bytes}字节")
    
    def _allocate_buffer_optimized(self, size: int) -> np.ndarray:
        """使用内存池分配缓冲区"""
        start_time = time.perf_counter()
        
        try:
            # 从内存池获取缓冲区
            buffer = self.memory_pool.get_buffer(size)
            
            # 转换为适当的数据类型
            if size == self.buffer_size_bytes:
                # 主数据缓冲区，转换为int16数组
                samples_count = size // 2  # int16 = 2 bytes
                buffer_view = buffer[:size].view(dtype=np.int16)
                buffer_shaped = buffer_view.reshape(-1)[:samples_count]
            else:
                # 其他用途的缓冲区
                buffer_shaped = buffer[:size]
            
            allocation_time = time.perf_counter() - start_time
            
            # 更新统计
            self.stats['memory_allocations'] += 1
            self.stats['allocation_time_total'] += allocation_time
            self.stats['last_allocation_time'] = allocation_time
            
            return buffer_shaped
            
        except Exception as e:
            logger.error(f"内存池分配失败，回退到标准分配: {e}")
            # 回退到标准numpy分配
            if size == self.buffer_size_bytes:
                samples_count = size // 2
                return np.zeros(samples_count, dtype=np.int16)
            else:
                return np.zeros(size, dtype=np.uint8)
    
    def _return_buffer_optimized(self, buffer: np.ndarray):
        """归还缓冲区到内存池"""
        try:
            # 如果是从内存池分配的缓冲区，归还到池中
            if hasattr(buffer, 'base') and buffer.base is not None:
                # 获取原始缓冲区
                original_buffer = buffer.base
                self.memory_pool.return_buffer(original_buffer)
            else:
                # 直接归还
                self.memory_pool.return_buffer(buffer)
                
        except Exception as e:
            logger.debug(f"归还缓冲区失败: {e}")
            # 失败时让Python GC处理
            pass


if __name__ == "__main__":
    main()