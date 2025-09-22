#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
日志配置模块
使用loguru库替代标准的logging库
"""

import os
import sys
from datetime import datetime

from loguru import logger

from utils.app import get_absolute_path, get_production_path, is_production


def get_app_dir():
    """
    获取应用程序目录

    返回:
        Path: 应用程序目录路径
    """
    return get_production_path() if is_production() else get_absolute_path(".")


def get_log_dir():
    """
    获取日志文件目录

    返回:
        Path: 日志文件目录路径
    """
    log_dir = (
        get_production_path("logs") if is_production() else get_absolute_path("logs")
    )
    os.makedirs(log_dir, exist_ok=True)
    return log_dir


# 获取应用目录
APP_DIR = get_app_dir()
# 获取日志目录
LOG_DIR = get_log_dir()

# 确保日志目录存在
os.makedirs(LOG_DIR, exist_ok=True)

# 添加日志记录到日志文件，提示应用启动信息
with open(f"{LOG_DIR}/app_startup.log", "a", encoding="utf-8") as f:
    startup_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    f.write(f"\n应用启动于 {startup_time}")
    f.write(f"\n应用目录: {APP_DIR}")
    f.write(f"\n日志目录: {LOG_DIR}")
    f.write(f"\n打包状态: {'已打包' if is_production() else '未打包'}\n")

# 移除默认的控制台日志处理器
logger.remove()

# 配置日志级别
DEBUG_LEVEL = "DEBUG" if not is_production() else "INFO"

if not is_production():
    # 添加控制台日志处理器
    logger.add(
        sys.stdout,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>",
        level=DEBUG_LEVEL,
        colorize=True,
    )

# 添加文件日志处理器，INFO及以上级别
logger.add(
    LOG_DIR + os.sep + "app_{time:YYYY-MM-DD}.log",
    rotation="00:00",  # 每天零点创建新文件
    retention="30 days",  # 保留30天的日志
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}",
    level="INFO",
    encoding="utf-8",
    compression="zip",  # 压缩旧日志文件
)

# 添加错误日志处理器，单独记录ERROR及以上级别
logger.add(
    LOG_DIR + os.sep + "error_{time:YYYY-MM-DD}.log",
    rotation="00:00",
    retention="60 days",  # 错误日志保留更长时间
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}",
    level="ERROR",
    encoding="utf-8",
    compression="zip",  # 压缩旧日志文件
)

# 如果是打包应用，添加额外的详细日志文件（用于排查问题）
if is_production():
    logger.add(
        LOG_DIR + os.sep + "debug_{time:YYYY-MM-DD}.log",
        rotation="1 week",  # 每周轮换
        retention="7 days",  # 只保留一周
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} - {message}",
        level="DEBUG",
        encoding="utf-8",
        compression="zip",
    )


def get_logger(name):
    """
    获取带有上下文信息的logger

    参数:
        name (str): 日志名称，通常为模块名

    返回:
        loguru.logger: 配置好的logger对象
    """
    return logger.bind(name=name)
