#!/usr/bin/env python
"""
快速打包脚本 - 生成带版本号的zip压缩包
使用方法：
    python scripts/build_zip.py
"""

import os
import shutil
import subprocess
import sys
import zipfile
import platform as pf
from pathlib import Path


def get_current_version():
    """从version.txt文件中获取当前版本号"""
    try:
        project_root = Path(__file__).parent.parent.absolute()
        version_file = project_root / "version.txt"

        if version_file.exists():
            with open(version_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        else:
            print("错误: 找不到version.txt文件")
            sys.exit(1)
    except Exception as e:
        print(f"错误: 获取版本号时出错: {str(e)}")
        sys.exit(1)


def detect_platform():
    """检测当前平台"""
    system = pf.system().lower()
    if system == "windows":
        return "windows"
    elif system == "darwin":
        return "macos"
    elif system == "linux":
        return "linux"
    else:
        return "unknown"


def run_command(command, cwd=None):
    """运行命令"""
    print(f"执行: {command}")
    result = subprocess.run(command, cwd=cwd, shell=True)
    return result.returncode == 0


def build_and_zip():
    """构建并创建zip包"""
    project_root = Path(__file__).parent.parent.absolute()
    os.chdir(project_root)

    # 获取版本号和平台
    version = get_current_version()
    platform = detect_platform()

    print(f"版本: v{version}")
    print(f"平台: {platform}")

    # 确定spec文件
    spec_file = f"build-{platform}.spec"
    spec_path = project_root / spec_file

    if not spec_path.exists():
        print(f"错误: 找不到 {spec_file} 文件")
        print("可用的spec文件:")
        for spec in project_root.glob("build-*.spec"):
            print(f"  - {spec.name}")
        sys.exit(1)

    # 清理旧的构建文件
    dist_dir = project_root / "dist"
    build_dir = project_root / "build"

    if dist_dir.exists():
        print("清理dist目录...")
        shutil.rmtree(dist_dir)

    if build_dir.exists():
        print("清理build目录...")
        shutil.rmtree(build_dir)

    # 构建应用
    print(f"\n使用 {spec_file} 构建应用...")
    if not run_command(f"pyinstaller {spec_file} --clean"):
        print("构建失败!")
        sys.exit(1)

    # 创建zip包
    print("\n创建zip压缩包...")

    if platform == "macos":
        # macOS的.app包 - 保持.app结构
        app_path = dist_dir / "das-client.app"
        if not app_path.exists():
            print(f"错误: 找不到应用包 {app_path}")
            sys.exit(1)

        zip_name = f"das-client-v{version}-{platform}.zip"
        zip_path = dist_dir / zip_name

        # 打包.app目录，保持.app作为根目录
        print(f"打包 {app_path.name} -> {zip_name}")
        with zipfile.ZipFile(
            zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as zipf:
            for root, dirs, files in os.walk(app_path):
                for file in files:
                    file_path = Path(root) / file
                    arcname = file_path.relative_to(dist_dir)
                    zipf.write(file_path, arcname)

    else:
        # Windows/Linux的目录 - 减少层级，直接将文件放在zip根目录
        app_dir = dist_dir / "das-client"
        if not app_dir.exists():
            print(f"错误: 找不到应用目录 {app_dir}")
            sys.exit(1)

        zip_name = f"das-client-v{version}-{platform}.zip"
        zip_path = dist_dir / zip_name

        # 打包目录内容，不包含das-client根文件夹
        print(f"打包 {app_dir.name}/* -> {zip_name} (去除顶层文件夹)")
        with zipfile.ZipFile(
            zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as zipf:
            for root, dirs, files in os.walk(app_dir):
                for file in files:
                    file_path = Path(root) / file
                    # 相对于app_dir计算路径，去掉das-client这一层
                    arcname = file_path.relative_to(app_dir)
                    zipf.write(file_path, arcname)

    # 显示结果
    file_size = zip_path.stat().st_size / (1024 * 1024)  # MB
    print(f"\n✅ 打包完成!")
    print(f"文件: {zip_path}")
    print(f"大小: {file_size:.1f} MB")

    return zip_path


def main():
    try:
        zip_path = build_and_zip()
        print(f"\n🎉 成功创建: {zip_path.name}")
    except KeyboardInterrupt:
        print("\n用户取消操作")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ 打包失败: {str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
