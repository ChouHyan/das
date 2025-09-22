"""
版本信息工具模块

用于获取应用的版本号
"""

import os
import tomllib

from utils.app import get_path


def get_version() -> str:
    """
    获取应用版本号
    优先从version.txt文件中读取，如果不存在则从pyproject.toml文件中读取
    """
    try:
        version_file_path = get_path("version.txt")

        # 优先从version.txt读取版本号
        if os.path.exists(version_file_path):
            with open(version_file_path, "r", encoding="utf-8") as f:
                version = f.read().strip()
                if version:
                    return version

        # 如果version.txt不存在或内容为空，则从pyproject.toml读取
        pyproject_path = get_path("pyproject.toml")
        if not os.path.exists(pyproject_path):
            return "0.0.0"

        # 读取pyproject.toml文件
        with open(pyproject_path, "rb") as f:
            data = tomllib.load(f)

        # 尝试从project部分获取版本
        if "project" in data and "version" in data["project"]:
            return data["project"]["version"]

        # 尝试从commitizen配置中获取版本
        if (
            "tool" in data
            and "commitizen" in data["tool"]
            and "version" in data["tool"]["commitizen"]
        ):
            return data["tool"]["commitizen"]["version"]

        # 如果都没有找到，返回默认版本
        return "0.0.0"

    except Exception as e:
        # 出现异常时，返回默认版本
        return "0.0.0"


def get_app_name() -> str:
    """获取应用名称"""
    return "南智传感DAS客户端"
