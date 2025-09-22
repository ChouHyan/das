import functools
import time

from utils.logger import get_logger

# 获取模块日志记录器
logger = get_logger(__name__)


def singleton(cls):
    """
    单例模式装饰器
    确保一个类只有一个实例，并提供全局访问点

    用法示例:
    @singleton
    class MyClass:
        pass
    """
    instances = {}

    @functools.wraps(cls)
    def get_instance(*args, **kwargs):
        if cls not in instances:
            instances[cls] = cls(*args, **kwargs)
        return instances[cls]

    return get_instance


def timeit(func=None, log_level="info"):
    """
    函数调用时间装饰器
    测量函数执行所需的时间并记录

    参数:
        log_level: 日志级别，可选值为 'debug', 'info', 'warning', 'error'

    用法示例:
    @timeit
    def slow_function():
        pass

    @timeit(log_level='debug')
    def another_function():
        pass
    """

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            start_time = time.time()
            result = fn(*args, **kwargs)
            end_time = time.time()
            elapsed_time = end_time - start_time

            log_message = f"函数 {fn.__name__} 执行耗时: {elapsed_time:.4f} 秒"

            if log_level == "debug":
                logger.debug(log_message)
            elif log_level == "info":
                logger.info(log_message)
            elif log_level == "warning":
                logger.warning(log_message)
            elif log_level == "error":
                logger.error(log_message)
            else:
                logger.info(log_message)

            return result

        return wrapper

    # 处理直接调用或带参数调用的情况
    if func is None:
        return decorator
    return decorator(func)
