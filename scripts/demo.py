#!/usr/bin/env python
"""
DAS客户端工具演示脚本
展示所有可用的构建和发布功能
"""

import subprocess
import sys
from pathlib import Path


def run_demo():
    """运行演示"""
    print("🚀 DAS客户端工具演示")
    print("=" * 50)

    # 获取当前版本
    print("\n1. 查看当前版本信息:")
    print("   python scripts/release.py --current")
    subprocess.run([sys.executable, "scripts/release.py", "--current"])

    print("\n2. 预览发布 (不实际执行):")
    print("   python scripts/release.py patch --dry-run")
    # 注意：这里不实际运行预览，避免输出过多

    print("\n3. 快速构建当前平台:")
    print("   python scripts/build_zip.py")
    print("   # 或使用: make build")

    print("\n4. 构建所有平台:")
    print("   python scripts/build_with_version.py all --clean")
    print("   # 或使用: make build-all")

    print("\n5. 清理构建文件:")
    print("   make clean")

    print("\n6. 发布新版本:")
    print("   python scripts/release.py patch        # 补丁版本")
    print("   python scripts/release.py minor        # 次要版本")
    print("   python scripts/release.py major        # 主要版本")
    print("   python scripts/release.py patch --push # 发布并推送")

    print("\n7. 交互式工具:")
    print("   ./build.sh    # Unix系统")
    print("   build.bat     # Windows系统")

    print("\n8. Makefile 快捷命令:")
    print("   make help")
    print("   make build")
    print("   make release")
    print("   make preview-release")

    print("\n" + "=" * 50)
    print("🎉 演示完成! 选择适合您的方式开始使用吧！")


if __name__ == "__main__":
    # 确保在项目根目录运行
    script_dir = Path(__file__).parent
    project_root = script_dir.parent
    import os

    os.chdir(project_root)

    run_demo()
