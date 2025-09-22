#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
南智传感DAS客户端启动脚本
"""

import argparse
import sys
from multiprocessing import freeze_support
from pathlib import Path

# 导入资源文件
import assets.resources_rc
from ui.application import Application

print(assets.resources_rc.__file__)


# 确保能够找到项目模块
project_root = Path(__file__).parent.absolute()
sys.path.insert(0, str(project_root))


def parse_args():
    """解析命令行参数"""
    parser = argparse.ArgumentParser(description="南智传感DAS客户端")
    parser.add_argument("--debug", action="store_true", help="启用调试模式")
    return parser.parse_args()


def main():
    """应用入口函数"""
    freeze_support()

    args = parse_args()

    # 常规启动应用
    app = Application(sys.argv, debug=args.debug)
    exit_code = app.exec()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
