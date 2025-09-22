#!/usr/bin/env python
"""
带版本号的打包脚本
使用方法：
    python scripts/build_with_version.py [platform]

其中platform可选值: windows, macos, linux, all (默认为当前平台)
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import zipfile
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


def run_command(command, cwd=None):
    """运行命令并返回输出"""
    print(f"执行命令: {command}")
    result = subprocess.run(
        command, cwd=cwd, shell=True, capture_output=True, text=True
    )
    if result.returncode != 0:
        print(f"命令执行失败: {command}")
        print(f"错误信息: {result.stderr}")
        return False
    print(f"命令执行成功: {result.stdout.strip()}")
    return True


def detect_platform():
    """检测当前平台"""
    system = platform.system().lower()
    if system == "windows":
        return "windows"
    elif system == "darwin":
        return "macos"
    elif system == "linux":
        return "linux"
    else:
        print(f"不支持的平台: {system}")
        sys.exit(1)


def build_platform(platform_name, version):
    """构建指定平台的包"""
    project_root = Path(__file__).parent.parent.absolute()

    # 选择对应的spec文件
    spec_file = f"build-{platform_name}.spec"
    spec_path = project_root / spec_file

    if not spec_path.exists():
        print(f"错误: 找不到{spec_file}文件")
        return False

    print(f"\n正在构建 {platform_name} 平台的包...")

    # 运行PyInstaller
    if not run_command(f"pyinstaller {spec_file} --clean", cwd=project_root):
        return False

    # 确定输出目录
    if platform_name == "macos":
        # macOS创建的是.app bundle
        dist_dir = project_root / "dist"
        app_path = dist_dir / "das-client.app"
        if not app_path.exists():
            print(f"错误: 找不到构建的应用程序 {app_path}")
            return False

        # 创建带版本号的zip文件
        zip_name = f"das-client-v{version}-{platform_name}.zip"
        zip_path = dist_dir / zip_name

        print(f"正在创建zip压缩包: {zip_name}")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, dirs, files in os.walk(app_path):
                for file in files:
                    file_path = Path(root) / file
                    arcname = file_path.relative_to(dist_dir)
                    zipf.write(file_path, arcname)

    else:
        # Windows和Linux创建的是目录
        dist_dir = project_root / "dist"
        app_dir = dist_dir / "das-client"

        if not app_dir.exists():
            print(f"错误: 找不到构建的应用程序目录 {app_dir}")
            return False

        # 创建带版本号的zip文件
        zip_name = f"das-client-v{version}-{platform_name}.zip"
        zip_path = dist_dir / zip_name

        print(f"正在创建zip压缩包: {zip_name}")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
            for root, dirs, files in os.walk(app_dir):
                for file in files:
                    file_path = Path(root) / file
                    arcname = file_path.relative_to(dist_dir)
                    zipf.write(file_path, arcname)

    print(f"✅ {platform_name} 平台构建完成: {zip_path}")
    return True


def clean_dist():
    """清理dist目录"""
    project_root = Path(__file__).parent.parent.absolute()
    dist_dir = project_root / "dist"

    if dist_dir.exists():
        print("清理dist目录...")
        shutil.rmtree(dist_dir)

    # 同时清理build目录
    build_dir = project_root / "build"
    if build_dir.exists():
        print("清理build目录...")
        shutil.rmtree(build_dir)


def main():
    parser = argparse.ArgumentParser(description="构建DAS客户端带版本号的发布包")
    parser.add_argument(
        "platform",
        nargs="?",
        choices=["windows", "macos", "linux", "all"],
        default=None,
        help="目标平台: windows, macos, linux, all (默认为当前平台)",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="构建前清理dist和build目录",
    )

    args = parser.parse_args()

    # 确保当前目录是项目根目录
    script_dir = Path(__file__).parent.absolute()
    project_root = script_dir.parent
    os.chdir(project_root)

    # 获取版本号
    version = get_current_version()
    print(f"当前版本: v{version}")

    # 清理目录
    if args.clean:
        clean_dist()

    # 确定要构建的平台
    if args.platform is None:
        # 自动检测当前平台
        target_platforms = [detect_platform()]
    elif args.platform == "all":
        target_platforms = ["windows", "macos", "linux"]
    else:
        target_platforms = [args.platform]

    print(f"将构建以下平台: {', '.join(target_platforms)}")

    # 构建各平台
    success_count = 0
    for platform_name in target_platforms:
        if build_platform(platform_name, version):
            success_count += 1
        else:
            print(f"❌ {platform_name} 平台构建失败")

    print(f"\n构建完成: {success_count}/{len(target_platforms)} 个平台成功")

    if success_count > 0:
        print(f"\n所有构建文件位于 dist/ 目录中:")
        dist_dir = project_root / "dist"
        if dist_dir.exists():
            for zip_file in dist_dir.glob("*.zip"):
                print(f"  - {zip_file.name}")


if __name__ == "__main__":
    main()
