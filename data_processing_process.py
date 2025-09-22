#!/usr/bin/env python3
"""
数据处理进程实现

负责高性能数据处理，使用线程池技术提高CPU核心利用率
实现FFT、滤波、特征提取等计算密集型任务的并行处理
"""

import os
import time
import threading
import numpy as np
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
from queue import Queue, Empty, Full
from typing import Optional, Callable, Dict, Any, List, Tuple
import psutil
from dataclasses import dataclass
from scipy import signal
from scipy.fft import fft, fftfreq, rfft, rfftfreq
import multiprocessing as mp

from high_performance_multiprocess_architecture import (
    BaseProcess, ProcessType, ProcessConfig, SharedMemoryConfig
)
from utils.logger import get_logger
from core.worker.parallel_process_manager import MemoryPool

logger = get_logger(__name__)


@dataclass
class ProcessingTask:
    """处理任务定义"""
    task_id: str
    task_type: str  # 'fft', 'filter', 'feature_extraction'
    data: np.ndarray
    parameters: Dict[str, Any]
    priority: int = 1
    timestamp: float = 0.0


@dataclass
class ProcessingResult:
    """处理结果"""
    task_id: str
    result_type: str
    data: np.ndarray
    metadata: Dict[str, Any]
    processing_time: float
    timestamp: float


class FFTProcessor:
    """FFT处理器 - 优化的多线程FFT计算"""
    
    def __init__(self, max_workers: int = None):
        self.max_workers = max_workers or mp.cpu_count()
        
        # 设置NumPy多线程
        os.environ['OMP_NUM_THREADS'] = str(self.max_workers)
        os.environ['MKL_NUM_THREADS'] = str(self.max_workers)
        os.environ['NUMEXPR_NUM_THREADS'] = str(self.max_workers)
        
        # FFT计划缓存
        self.fft_plans = {}
        
        logger.info(f"FFT处理器初始化: {self.max_workers}个工作线程")
    
    def compute_fft_parallel(self, data: np.ndarray, sample_rate: float = 1.0) -> Tuple[np.ndarray, np.ndarray]:
        """并行FFT计算"""
        start_time = time.time()
        
        try:
            if data.ndim == 1:
                # 单通道FFT
                fft_result = rfft(data)
                freqs = rfftfreq(len(data), 1/sample_rate)
            else:
                # 多通道并行FFT
                fft_result = self._parallel_multichannel_fft(data, sample_rate)
                freqs = rfftfreq(data.shape[0], 1/sample_rate)
            
            processing_time = time.time() - start_time
            logger.debug(f"FFT计算完成: 耗时={processing_time:.4f}s, 形状={data.shape}")
            
            return fft_result, freqs
            
        except Exception as e:
            logger.error(f"FFT计算错误: {e}")
            raise
    
    def _parallel_multichannel_fft(self, data: np.ndarray, sample_rate: float) -> np.ndarray:
        """多通道并行FFT"""
        n_samples, n_channels = data.shape
        
        # 如果通道数少，直接计算
        if n_channels <= 4:
            return rfft(data, axis=0)
        
        # 分块并行处理
        chunk_size = max(1, n_channels // self.max_workers)
        chunks = [data[:, i:i+chunk_size] for i in range(0, n_channels, chunk_size)]
        
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = [executor.submit(rfft, chunk, axis=0) for chunk in chunks]
            results = [future.result() for future in as_completed(futures)]
        
        # 合并结果
        return np.concatenate(results, axis=1)
    
    def compute_spectrogram(self, data: np.ndarray, sample_rate: float, 
                          nperseg: int = 256, noverlap: int = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """计算频谱图"""
        try:
            if noverlap is None:
                noverlap = nperseg // 2
            
            if data.ndim == 1:
                f, t, Sxx = signal.spectrogram(data, fs=sample_rate, 
                                             nperseg=nperseg, noverlap=noverlap)
            else:
                # 多通道频谱图
                spectrograms = []
                for channel in range(data.shape[1]):
                    f, t, Sxx_ch = signal.spectrogram(data[:, channel], fs=sample_rate,
                                                    nperseg=nperseg, noverlap=noverlap)
                    spectrograms.append(Sxx_ch)
                
                Sxx = np.stack(spectrograms, axis=0)
            
            return f, t, Sxx
            
        except Exception as e:
            logger.error(f"频谱图计算错误: {e}")
            raise


class DigitalFilter:
    """数字滤波器"""
    
    def __init__(self):
        self.filter_cache = {}
        logger.info("数字滤波器初始化")
    
    def design_filter(self, filter_type: str, sample_rate: float, 
                     cutoff: float, order: int = 4) -> Tuple[np.ndarray, np.ndarray]:
        """设计滤波器"""
        cache_key = f"{filter_type}_{sample_rate}_{cutoff}_{order}"
        
        if cache_key in self.filter_cache:
            return self.filter_cache[cache_key]
        
        try:
            nyquist = sample_rate / 2
            normalized_cutoff = cutoff / nyquist
            
            if filter_type == 'lowpass':
                b, a = signal.butter(order, normalized_cutoff, btype='low')
            elif filter_type == 'highpass':
                b, a = signal.butter(order, normalized_cutoff, btype='high')
            elif filter_type == 'bandpass':
                if isinstance(cutoff, (list, tuple)) and len(cutoff) == 2:
                    low, high = cutoff
                    b, a = signal.butter(order, [low/nyquist, high/nyquist], btype='band')
                else:
                    raise ValueError("带通滤波器需要两个截止频率")
            else:
                raise ValueError(f"不支持的滤波器类型: {filter_type}")
            
            self.filter_cache[cache_key] = (b, a)
            return b, a
            
        except Exception as e:
            logger.error(f"滤波器设计错误: {e}")
            raise
    
    def apply_filter(self, data: np.ndarray, b: np.ndarray, a: np.ndarray) -> np.ndarray:
        """应用滤波器"""
        try:
            if data.ndim == 1:
                return signal.filtfilt(b, a, data)
            else:
                # 多通道滤波
                filtered_data = np.zeros_like(data)
                for channel in range(data.shape[1]):
                    filtered_data[:, channel] = signal.filtfilt(b, a, data[:, channel])
                return filtered_data
                
        except Exception as e:
            logger.error(f"滤波器应用错误: {e}")
            raise


class FeatureExtractor:
    """特征提取器"""
    
    def __init__(self):
        logger.info("特征提取器初始化")
    
    def extract_time_domain_features(self, data: np.ndarray) -> Dict[str, np.ndarray]:
        """提取时域特征"""
        try:
            features = {}
            
            if data.ndim == 1:
                data = data.reshape(-1, 1)
            
            # 统计特征
            features['mean'] = np.mean(data, axis=0)
            features['std'] = np.std(data, axis=0)
            features['rms'] = np.sqrt(np.mean(data**2, axis=0))
            features['peak'] = np.max(np.abs(data), axis=0)
            features['crest_factor'] = features['peak'] / features['rms']
            features['skewness'] = self._calculate_skewness(data)
            features['kurtosis'] = self._calculate_kurtosis(data)
            
            return features
            
        except Exception as e:
            logger.error(f"时域特征提取错误: {e}")
            raise
    
    def extract_frequency_domain_features(self, fft_data: np.ndarray, 
                                        freqs: np.ndarray) -> Dict[str, np.ndarray]:
        """提取频域特征"""
        try:
            features = {}
            
            # 功率谱密度
            psd = np.abs(fft_data)**2
            
            if psd.ndim == 1:
                psd = psd.reshape(-1, 1)
            
            # 频域统计特征
            features['spectral_centroid'] = self._calculate_spectral_centroid(psd, freqs)
            features['spectral_bandwidth'] = self._calculate_spectral_bandwidth(psd, freqs)
            features['spectral_rolloff'] = self._calculate_spectral_rolloff(psd, freqs)
            features['spectral_flux'] = self._calculate_spectral_flux(psd)
            
            # 频带能量
            features['low_freq_energy'] = np.sum(psd[:len(psd)//4], axis=0)
            features['mid_freq_energy'] = np.sum(psd[len(psd)//4:3*len(psd)//4], axis=0)
            features['high_freq_energy'] = np.sum(psd[3*len(psd)//4:], axis=0)
            
            return features
            
        except Exception as e:
            logger.error(f"频域特征提取错误: {e}")
            raise
    
    def _calculate_skewness(self, data: np.ndarray) -> np.ndarray:
        """计算偏度"""
        mean = np.mean(data, axis=0)
        std = np.std(data, axis=0)
        return np.mean(((data - mean) / std)**3, axis=0)
    
    def _calculate_kurtosis(self, data: np.ndarray) -> np.ndarray:
        """计算峰度"""
        mean = np.mean(data, axis=0)
        std = np.std(data, axis=0)
        return np.mean(((data - mean) / std)**4, axis=0) - 3
    
    def _calculate_spectral_centroid(self, psd: np.ndarray, freqs: np.ndarray) -> np.ndarray:
        """计算频谱重心"""
        return np.sum(freqs.reshape(-1, 1) * psd, axis=0) / np.sum(psd, axis=0)
    
    def _calculate_spectral_bandwidth(self, psd: np.ndarray, freqs: np.ndarray) -> np.ndarray:
        """计算频谱带宽"""
        centroid = self._calculate_spectral_centroid(psd, freqs)
        return np.sqrt(np.sum((freqs.reshape(-1, 1) - centroid)**2 * psd, axis=0) / np.sum(psd, axis=0))
    
    def _calculate_spectral_rolloff(self, psd: np.ndarray, freqs: np.ndarray, 
                                  rolloff_percent: float = 0.85) -> np.ndarray:
        """计算频谱滚降点"""
        cumsum_psd = np.cumsum(psd, axis=0)
        total_energy = cumsum_psd[-1]
        rolloff_energy = rolloff_percent * total_energy
        
        rolloff_indices = np.argmax(cumsum_psd >= rolloff_energy, axis=0)
        return freqs[rolloff_indices]
    
    def _calculate_spectral_flux(self, psd: np.ndarray) -> np.ndarray:
        """计算频谱通量"""
        if len(psd) < 2:
            return np.zeros(psd.shape[1] if psd.ndim > 1 else 1)
        
        diff = np.diff(psd, axis=0)
        return np.mean(np.abs(diff), axis=0)


class TaskScheduler:
    """任务调度器"""
    
    def __init__(self, max_workers: int):
        self.max_workers = max_workers
        self.task_queue = Queue()
        self.result_queue = Queue()
        self.thread_pool = ThreadPoolExecutor(max_workers=max_workers, 
                                            thread_name_prefix="DataProc")
        
        # 处理器实例
        self.fft_processor = FFTProcessor(max_workers)
        self.digital_filter = DigitalFilter()
        self.feature_extractor = FeatureExtractor()
        
        # 任务统计
        self.task_stats = {
            'total_tasks': 0,
            'completed_tasks': 0,
            'failed_tasks': 0,
            'average_processing_time': 0.0
        }
        
        logger.info(f"任务调度器初始化: {max_workers}个工作线程")
    
    def submit_task(self, task: ProcessingTask) -> bool:
        """提交处理任务"""
        try:
            self.task_queue.put(task, timeout=0.1)
            self.task_stats['total_tasks'] += 1
            return True
        except Full:
            logger.warning("任务队列已满，任务被拒绝")
            return False
    
    def get_result(self, timeout: float = None) -> Optional[ProcessingResult]:
        """获取处理结果"""
        try:
            return self.result_queue.get(timeout=timeout)
        except Empty:
            return None
    
    def process_task(self, task: ProcessingTask) -> ProcessingResult:
        """处理单个任务"""
        start_time = time.time()
        
        try:
            if task.task_type == 'fft':
                result_data, freqs = self.fft_processor.compute_fft_parallel(
                    task.data, task.parameters.get('sample_rate', 1.0)
                )
                metadata = {'frequencies': freqs}
                
            elif task.task_type == 'spectrogram':
                f, t, Sxx = self.fft_processor.compute_spectrogram(
                    task.data, 
                    task.parameters.get('sample_rate', 1.0),
                    task.parameters.get('nperseg', 256),
                    task.parameters.get('noverlap', None)
                )
                result_data = Sxx
                metadata = {'frequencies': f, 'times': t}
                
            elif task.task_type == 'filter':
                b, a = self.digital_filter.design_filter(
                    task.parameters['filter_type'],
                    task.parameters['sample_rate'],
                    task.parameters['cutoff'],
                    task.parameters.get('order', 4)
                )
                result_data = self.digital_filter.apply_filter(task.data, b, a)
                metadata = {'filter_coeffs': (b, a)}
                
            elif task.task_type == 'time_features':
                features = self.feature_extractor.extract_time_domain_features(task.data)
                result_data = np.array(list(features.values()))
                metadata = {'feature_names': list(features.keys())}
                
            elif task.task_type == 'freq_features':
                fft_data = task.parameters['fft_data']
                freqs = task.parameters['frequencies']
                features = self.feature_extractor.extract_frequency_domain_features(fft_data, freqs)
                result_data = np.array(list(features.values()))
                metadata = {'feature_names': list(features.keys())}
                
            else:
                raise ValueError(f"不支持的任务类型: {task.task_type}")
            
            processing_time = time.time() - start_time
            
            result = ProcessingResult(
                task_id=task.task_id,
                result_type=task.task_type,
                data=result_data,
                metadata=metadata,
                processing_time=processing_time,
                timestamp=time.time()
            )
            
            self.task_stats['completed_tasks'] += 1
            self._update_average_processing_time(processing_time)
            
            return result
            
        except Exception as e:
            logger.error(f"任务处理错误 {task.task_id}: {e}")
            self.task_stats['failed_tasks'] += 1
            
            # 返回错误结果
            return ProcessingResult(
                task_id=task.task_id,
                result_type='error',
                data=np.array([]),
                metadata={'error': str(e)},
                processing_time=time.time() - start_time,
                timestamp=time.time()
            )
    
    def _update_average_processing_time(self, processing_time: float):
        """更新平均处理时间"""
        completed = self.task_stats['completed_tasks']
        if completed == 1:
            self.task_stats['average_processing_time'] = processing_time
        else:
            current_avg = self.task_stats['average_processing_time']
            self.task_stats['average_processing_time'] = (
                (current_avg * (completed - 1) + processing_time) / completed
            )
    
    def start_processing(self):
        """开始处理任务"""
        for _ in range(self.max_workers):
            self.thread_pool.submit(self._worker_loop)
        logger.info("任务处理已启动")
    
    def _worker_loop(self):
        """工作线程循环"""
        while True:
            try:
                task = self.task_queue.get(timeout=1.0)
                result = self.process_task(task)
                self.result_queue.put(result)
                self.task_queue.task_done()
                
            except Empty:
                continue
            except Exception as e:
                logger.error(f"工作线程错误: {e}")
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return self.task_stats.copy()
    
    def shutdown(self):
        """关闭调度器"""
        self.thread_pool.shutdown(wait=True, timeout=10.0)
        logger.info("任务调度器已关闭")


class DataProcessingProcess(BaseProcess):
    """数据处理进程 - 集成内存池优化"""
    
    def __init__(self, process_type: ProcessType, config: ProcessConfig):
        super().__init__(process_type, config)
        
        # 初始化内存池 - 针对高频处理优化
        self.memory_pool = MemoryPool(
            buffer_size=config.buffer_size,
            pool_size=config.get('memory_pool_size', 1500),  # 处理进程池大小
            enable_preallocation=True,
            enable_numa_optimization=True
        )
        
        # 处理参数
        self.processing_config = config.get('processing_config', {})
        self.batch_size = self.processing_config.get('batch_size', 1000)
        self.max_frequency = self.processing_config.get('max_frequency', 10000)
        
        # 预分配处理缓冲区
        self.input_buffer_size = self.batch_size * 64 * 4  # 64通道 * 4字节
        self.output_buffer_size = self.input_buffer_size
        
        self.input_buffer = self.memory_pool.get_buffer(self.input_buffer_size)
        self.output_buffer = self.memory_pool.get_buffer(self.output_buffer_size)
        
        # 性能统计
        self.processing_stats = {
            'samples_processed': 0,
            'processing_time_total': 0.0,
            'memory_allocations': 0,
            'allocation_time_total': 0.0,
            'last_processing_time': 0.0
        }
        
        logger.info(f"数据处理进程初始化 - 批处理大小: {self.batch_size}, "
                   f"最大频率: {self.max_frequency}Hz")
    
    def _allocate_processing_buffer(self, size: int) -> np.ndarray:
        """使用内存池分配处理缓冲区"""
        start_time = time.perf_counter()
        
        try:
            # 从内存池获取缓冲区
            buffer = self.memory_pool.get_buffer(size)
            
            # 转换为float32数组用于处理
            samples_count = size // 4  # float32 = 4 bytes
            buffer_view = buffer[:size].view(dtype=np.float32)
            buffer_shaped = buffer_view.reshape(-1)[:samples_count]
            
            allocation_time = time.perf_counter() - start_time
            
            # 更新统计
            self.processing_stats['memory_allocations'] += 1
            self.processing_stats['allocation_time_total'] += allocation_time
            
            return buffer_shaped
            
        except Exception as e:
            logger.error(f"处理缓冲区分配失败，回退到标准分配: {e}")
            # 回退到标准numpy分配
            samples_count = size // 4
            return np.zeros(samples_count, dtype=np.float32)
    
    def _return_processing_buffer(self, buffer: np.ndarray):
        """归还处理缓冲区到内存池"""
        try:
            # 如果是从内存池分配的缓冲区，归还到池中
            if hasattr(buffer, 'base') and buffer.base is not None:
                original_buffer = buffer.base
                self.memory_pool.return_buffer(original_buffer)
            else:
                self.memory_pool.return_buffer(buffer)
                
        except Exception as e:
            logger.debug(f"归还处理缓冲区失败: {e}")
            pass
    
    def _process_data_batch_optimized(self, data_batch: np.ndarray) -> np.ndarray:
        """优化的批量数据处理"""
        start_time = time.perf_counter()
        
        try:
            # 使用预分配的缓冲区进行处理
            batch_size = len(data_batch)
            required_size = batch_size * data_batch.shape[1] * 4  # float32
            
            if required_size <= self.output_buffer_size:
                # 使用预分配缓冲区
                output_view = self.output_buffer[:required_size].view(dtype=np.float32)
                output_shaped = output_view.reshape(data_batch.shape)
                
                # 执行处理算法（示例：简单滤波）
                # 这里应该是实际的信号处理算法
                np.copyto(output_shaped, data_batch)
                
                # 简单的低通滤波示例
                if batch_size > 2:
                    for i in range(1, batch_size - 1):
                        output_shaped[i] = (data_batch[i-1] + data_batch[i] + data_batch[i+1]) / 3.0
                
                result = output_shaped.copy()
            else:
                # 数据太大，使用临时分配
                temp_buffer = self._allocate_processing_buffer(required_size)
                temp_shaped = temp_buffer.reshape(data_batch.shape)
                
                # 执行处理
                np.copyto(temp_shaped, data_batch)
                if batch_size > 2:
                    for i in range(1, batch_size - 1):
                        temp_shaped[i] = (data_batch[i-1] + data_batch[i] + data_batch[i+1]) / 3.0
                
                result = temp_shaped.copy()
                self._return_processing_buffer(temp_buffer)
            
            processing_time = time.perf_counter() - start_time
            
            # 更新统计
            self.processing_stats['samples_processed'] += batch_size
            self.processing_stats['processing_time_total'] += processing_time
            self.processing_stats['last_processing_time'] = processing_time
            
            return result
            
        except Exception as e:
            logger.error(f"批量数据处理失败: {e}")
            return data_batch.copy()  # 返回原始数据作为回退

    def initialize(self):
        """初始化进程"""
        try:
            # 设置进程优先级
            current_process = psutil.Process()
            current_process.nice(psutil.HIGH_PRIORITY_CLASS if os.name == 'nt' else -10)
            
            # 初始化任务调度器
            self.task_scheduler = TaskScheduler(self.config.thread_count)
            
            # 连接到共享内存
            raw_data_config = SharedMemoryConfig(
                "raw_data_buffer", 1024*1024*4, np.float32, (1024, 1024)
            )
            self.shared_raw_data = self.shared_memory_manager.attach_shared_memory(
                "raw_data_buffer", raw_data_config
            )
            
            processed_data_config = SharedMemoryConfig(
                "processed_data_buffer", 1024*1024*2, np.float32, (512, 1024)
            )
            self.shared_processed_data = self.shared_memory_manager.create_shared_memory(
                processed_data_config
            )
            
            # 获取进程间通信通道
            self.input_semaphore = self.ipc.get_data_channel("acquisition_to_processing")
            self.output_semaphore = self.ipc.create_data_channel("processing_to_display")
            self.control_queue = self.ipc.get_control_queue("system_control")
            
            logger.info("数据处理进程初始化完成")
            
        except Exception as e:
            logger.error(f"数据处理进程初始化失败: {e}")
            raise
    
    def run(self):
        """运行进程主循环"""
        try:
            # 启动任务调度器
            self.task_scheduler.start_processing()
            
            # 启动数据输入线程
            input_thread = threading.Thread(target=self._data_input_loop, daemon=True)
            input_thread.start()
            
            # 启动数据输出线程
            output_thread = threading.Thread(target=self._data_output_loop, daemon=True)
            output_thread.start()
            
            # 启动性能监控线程
            monitor_thread = threading.Thread(target=self._performance_monitoring_loop, daemon=True)
            monitor_thread.start()
            
            logger.info("数据处理进程开始运行")
            
            # 主循环 - 处理数据和控制指令
            while self.running:
                try:
                    # 处理输入数据
                    self._process_input_data()
                    
                    # 处理控制指令
                    self._handle_control_commands()
                    
                    time.sleep(0.002)  # 从1ms调整到2ms，降低主循环频率以减少CPU占用
                    
                except Exception as e:
                    logger.error(f"主循环错误: {e}")
                    time.sleep(0.01)
            
        except Exception as e:
            logger.error(f"数据处理进程运行错误: {e}")
    
    def _data_input_loop(self):
        """数据输入循环"""
        logger.info("数据输入线程启动")
        
        while self.running:
            try:
                # 等待数据可用信号
                if self.input_semaphore and self.input_semaphore.acquire(timeout=0.1):
                    # 从共享内存读取数据
                    data = self._read_from_shared_memory()
                    if data is not None:
                        self.input_buffer.put(data, timeout=0.01)
                
            except Exception as e:
                logger.error(f"数据输入错误: {e}")
                time.sleep(0.001)
    
    def _read_from_shared_memory(self) -> Optional[np.ndarray]:
        """从共享内存读取数据"""
        try:
            # 简化的读取逻辑 - 实际应该有更复杂的索引管理
            data = self.shared_raw_data.copy()
            return data
            
        except Exception as e:
            logger.error(f"读取共享内存错误: {e}")
            return None
    
    def _process_input_data(self):
        """处理输入数据"""
        try:
            # 从输入缓冲区获取数据
            data = self.input_buffer.get(timeout=0.01)
            
            # 创建处理任务
            tasks = self._create_processing_tasks(data)
            
            # 提交任务到调度器
            for task in tasks:
                self.task_scheduler.submit_task(task)
            
            self.performance_stats['tasks_processed'] += len(tasks)
            
        except Empty:
            pass
        except Exception as e:
            logger.error(f"处理输入数据错误: {e}")
    
    def _create_processing_tasks(self, data: np.ndarray) -> List[ProcessingTask]:
        """创建处理任务"""
        tasks = []
        timestamp = time.time()
        
        try:
            # 任务1: FFT计算
            fft_task = ProcessingTask(
                task_id=f"fft_{timestamp}",
                task_type='fft',
                data=data,
                parameters={'sample_rate': self.processing_params['sample_rate']},
                priority=1,
                timestamp=timestamp
            )
            tasks.append(fft_task)
            
            # 任务2: 低通滤波
            lowpass_task = ProcessingTask(
                task_id=f"lowpass_{timestamp}",
                task_type='filter',
                data=data,
                parameters={
                    'filter_type': 'lowpass',
                    'sample_rate': self.processing_params['sample_rate'],
                    'cutoff': self.processing_params['filter_params']['lowpass_cutoff'],
                    'order': self.processing_params['filter_params']['order']
                },
                priority=2,
                timestamp=timestamp
            )
            tasks.append(lowpass_task)
            
            # 任务3: 时域特征提取
            time_features_task = ProcessingTask(
                task_id=f"time_features_{timestamp}",
                task_type='time_features',
                data=data,
                parameters={},
                priority=3,
                timestamp=timestamp
            )
            tasks.append(time_features_task)
            
            return tasks
            
        except Exception as e:
            logger.error(f"创建处理任务错误: {e}")
            return []
    
    def _data_output_loop(self):
        """数据输出循环"""
        logger.info("数据输出线程启动")
        
        while self.running:
            try:
                # 获取处理结果
                result = self.task_scheduler.get_result(timeout=0.1)
                if result:
                    # 将结果写入共享内存
                    self._write_to_shared_memory(result)
                    
                    # 通知显示进程
                    if self.output_semaphore:
                        self.output_semaphore.release()
                
            except Exception as e:
                logger.error(f"数据输出错误: {e}")
                time.sleep(0.001)
    
    def _write_to_shared_memory(self, result: ProcessingResult):
        """写入共享内存"""
        try:
            # 简化的写入逻辑
            if result.data.size > 0:
                # 确保数据形状兼容
                data_to_write = result.data
                if data_to_write.ndim == 1:
                    data_to_write = data_to_write.reshape(-1, 1)
                
                # 写入到共享内存
                rows, cols = data_to_write.shape
                max_rows, max_cols = self.shared_processed_data.shape
                
                rows_to_write = min(rows, max_rows)
                cols_to_write = min(cols, max_cols)
                
                self.shared_processed_data[:rows_to_write, :cols_to_write] = \
                    data_to_write[:rows_to_write, :cols_to_write]
            
        except Exception as e:
            logger.error(f"写入共享内存错误: {e}")
    
    def _performance_monitoring_loop(self):
        """性能监控循环"""
        logger.info("性能监控线程启动")
        
        last_task_count = 0
        last_time = time.time()
        
        while self.running:
            try:
                time.sleep(1.0)  # 每秒更新一次
                
                current_time = time.time()
                current_tasks = self.performance_stats['tasks_processed']
                
                # 计算处理速率
                elapsed = current_time - last_time
                if elapsed > 0:
                    tasks_per_sec = (current_tasks - last_task_count) / elapsed
                    self.performance_stats['processing_rate'] = tasks_per_sec
                
                # 更新系统资源使用情况
                process = psutil.Process()
                self.performance_stats['cpu_utilization'] = process.cpu_percent()
                self.performance_stats['memory_usage_mb'] = process.memory_info().rss / 1024 / 1024
                
                # 更新队列利用率
                input_size = self.input_buffer.qsize()
                output_size = self.output_buffer.qsize()
                self.performance_stats['queue_utilization'] = (input_size + output_size) / 200 * 100
                
                # 记录性能信息
                if self.performance_stats['processing_rate'] > 0:
                    logger.debug(f"处理性能: 速率={self.performance_stats['processing_rate']:.1f}tasks/s, "
                               f"CPU={self.performance_stats['cpu_utilization']:.1f}%, "
                               f"内存={self.performance_stats['memory_usage_mb']:.1f}MB")
                
                last_task_count = current_tasks
                last_time = current_time
                
            except Exception as e:
                logger.error(f"性能监控错误: {e}")
    
    def _handle_control_commands(self):
        """处理控制指令"""
        try:
            if self.control_queue:
                try:
                    command = self.control_queue.get(timeout=0.001)
                    self._process_control_command(command)
                except Empty:
                    pass
        except Exception as e:
            logger.error(f"处理控制指令错误: {e}")
    
    def _process_control_command(self, command: Dict):
        """处理控制指令"""
        try:
            cmd_type = command.get('type')
            
            if cmd_type == 'update_params':
                new_params = command.get('parameters', {})
                self.processing_params.update(new_params)
                logger.info(f"更新处理参数: {new_params}")
            
            elif cmd_type == 'get_stats':
                stats = self._get_detailed_stats()
                logger.info(f"处理统计: {stats}")
            
            elif cmd_type == 'shutdown':
                logger.info("接收到关闭指令")
                self.running = False
            
        except Exception as e:
            logger.error(f"处理控制指令错误: {e}")
    
    def _get_detailed_stats(self) -> Dict[str, Any]:
        """获取详细统计信息"""
        stats = {
            'process_stats': self.performance_stats.copy(),
            'scheduler_stats': self.task_scheduler.get_stats() if self.task_scheduler else {},
            'processing_params': self.processing_params.copy()
        }
        
        return stats
    
    def cleanup(self):
        """清理资源"""
        try:
            # 关闭任务调度器
            if self.task_scheduler:
                self.task_scheduler.shutdown()
            
            # 清理共享内存
            self.shared_memory_manager.cleanup()
            
            logger.info("数据处理进程资源清理完成")
            
        except Exception as e:
            logger.error(f"数据处理进程清理错误: {e}")


def main():
    """测试主函数"""
    from high_performance_multiprocess_architecture import ProcessConfig, Priority
    
    # 创建进程配置
    config = ProcessConfig(
        process_type=ProcessType.DATA_PROCESSING,
        priority=Priority.HIGH,
        cpu_affinity=[2, 3, 4, 5],
        memory_limit_mb=2048,
        thread_count=4,
        buffer_size=16384
    )
    
    # 创建并运行数据处理进程
    process = DataProcessingProcess(ProcessType.DATA_PROCESSING, config)
    
    try:
        process.start()
    except KeyboardInterrupt:
        logger.info("用户中断")
    finally:
        process.stop()


if __name__ == "__main__":
    main()