#!/usr/bin/env python
"""
发布脚本，用于生成版本号和git标签
使用方法：
    python scripts/release.py [major|minor|patch] [选项]

示例：
    python scripts/release.py patch              # 发布补丁版本
    python scripts/release.py minor --push       # 发布次要版本并自动推送
    python scripts/release.py major --dry-run    # 预览主要版本发布（不实际执行）
    python scripts/release.py --current          # 显示当前版本
"""

import argparse
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Optional, Tuple


# 颜色定义
class Colors:
    RED = "\033[0;31m"
    GREEN = "\033[0;32m"
    YELLOW = "\033[1;33m"
    BLUE = "\033[0;34m"
    PURPLE = "\033[0;35m"
    CYAN = "\033[0;36m"
    WHITE = "\033[1;37m"
    NC = "\033[0m"  # No Color


def colored_print(message: str, color: str = Colors.NC):
    """打印带颜色的消息"""
    print(f"{color}{message}{Colors.NC}")


def run_command(
    command: str, cwd: Optional[Path] = None, capture_output: bool = True
) -> Tuple[bool, str, str]:
    """
    运行命令并返回结果

    Returns:
        Tuple[bool, str, str]: (是否成功, stdout, stderr)
    """
    try:
        result = subprocess.run(
            command, cwd=cwd, shell=True, capture_output=capture_output, text=True
        )
        return result.returncode == 0, result.stdout.strip(), result.stderr.strip()
    except Exception as e:
        return False, "", str(e)


def check_command_exists(command: str) -> bool:
    """检查命令是否存在"""
    success, _, _ = run_command(f"which {command}")
    return success


def check_git_status() -> bool:
    """
    检查git状态，确保工作区干净

    Returns:
        bool: 工作区是否干净
    """
    success, status, error = run_command("git status --porcelain")
    if not success:
        colored_print(f"错误: 无法检查git状态: {error}", Colors.RED)
        return False

    if status:
        colored_print(
            "错误: 工作区不干净，请提交或暂存所有更改后再运行此脚本", Colors.RED
        )
        colored_print("未提交的更改:", Colors.YELLOW)
        print(status)
        return False

    return True


def check_git_remote() -> bool:
    """检查是否配置了远程仓库"""
    success, remotes, _ = run_command("git remote -v")
    if not success or not remotes:
        colored_print("警告: 未配置git远程仓库，无法推送更改", Colors.YELLOW)
        return False
    return True


def get_current_branch() -> Optional[str]:
    """获取当前git分支"""
    success, branch, _ = run_command("git branch --show-current")
    if success:
        return branch
    return None


def bump_version(increment_type: str, dry_run: bool = False) -> Optional[str]:
    """
    使用commitizen更新版本号

    Args:
        increment_type: 版本增量类型
        dry_run: 是否为预览模式

    Returns:
        Optional[str]: 新版本号，失败时返回None
    """
    command = f"cz bump --increment {increment_type}"
    if dry_run:
        command += " --dry-run"

    colored_print(
        f"正在更新版本 ({increment_type}){'[预览模式]' if dry_run else ''}...",
        Colors.BLUE,
    )

    success, result, error = run_command(command)
    if not success:
        colored_print(f"版本更新失败: {error}", Colors.RED)
        return None

    print(result)
    return result


def get_current_version() -> Optional[str]:
    """从pyproject.toml文件中获取当前版本号"""
    try:
        project_root = Path(__file__).parent.parent.absolute()
        pyproject_path = project_root / "pyproject.toml"

        if not pyproject_path.exists():
            colored_print("错误: 找不到pyproject.toml文件", Colors.RED)
            return None

        with open(pyproject_path, "rb") as f:
            data = tomllib.load(f)

        # 优先从commitizen配置中获取版本
        if (
            "tool" in data
            and "commitizen" in data["tool"]
            and "version" in data["tool"]["commitizen"]
        ):
            return data["tool"]["commitizen"]["version"]

        # 从project部分获取版本
        if "project" in data and "version" in data["project"]:
            return data["project"]["version"]

        colored_print("错误: 在pyproject.toml中找不到版本号", Colors.RED)
        return None

    except Exception as e:
        colored_print(f"错误: 获取版本号时出错: {str(e)}", Colors.RED)
        return None


def update_version_files(version: str, dry_run: bool = False) -> bool:
    """
    更新所有版本文件

    Args:
        version: 新版本号
        dry_run: 是否为预览模式

    Returns:
        bool: 是否成功
    """
    project_root = Path(__file__).parent.parent.absolute()
    version_files = [
        project_root / "version.txt",
        project_root / "assets" / "version.txt",
    ]

    try:
        for version_file in version_files:
            if dry_run:
                colored_print(
                    f"[预览] 将更新 {version_file.relative_to(project_root)}: {version}",
                    Colors.CYAN,
                )
            else:
                # 确保目录存在
                version_file.parent.mkdir(parents=True, exist_ok=True)

                with open(version_file, "w", encoding="utf-8") as f:
                    f.write(version)

                colored_print(
                    f"已更新 {version_file.relative_to(project_root)}: {version}",
                    Colors.GREEN,
                )

        if not dry_run:
            # 同步uv.lock文件
            colored_print("同步依赖文件...", Colors.BLUE)
            success, _, error = run_command("uv sync")
            if not success:
                colored_print(f"警告: uv sync失败: {error}", Colors.YELLOW)

            # 提交version.txt文件的更改
            files_to_add = [
                str(f.relative_to(project_root)) for f in version_files if f.exists()
            ]
            files_to_add.append("uv.lock")

            add_command = f"git add {' '.join(files_to_add)}"
            success, _, error = run_command(add_command)
            if not success:
                colored_print(f"警告: git add失败: {error}", Colors.YELLOW)
                return False

            commit_command = f'git commit -m "chore: 更新版本文件为 v{version}"'
            success, _, error = run_command(commit_command)
            if not success:
                colored_print(f"警告: git commit失败: {error}", Colors.YELLOW)
                return False

            colored_print("版本文件更新完成", Colors.GREEN)

        return True

    except Exception as e:
        colored_print(f"错误: 更新版本文件时出错: {str(e)}", Colors.RED)
        return False


def push_changes(push_tags: bool = True) -> bool:
    """推送更改到远程仓库"""
    try:
        colored_print("推送更改到远程仓库...", Colors.BLUE)

        # 推送分支
        success, _, error = run_command("git push")
        if not success:
            colored_print(f"推送分支失败: {error}", Colors.RED)
            return False

        if push_tags:
            # 推送标签
            success, _, error = run_command("git push --tags")
            if not success:
                colored_print(f"推送标签失败: {error}", Colors.RED)
                return False

        colored_print("推送完成!", Colors.GREEN)
        return True

    except Exception as e:
        colored_print(f"推送失败: {str(e)}", Colors.RED)
        return False


def show_version_info():
    """显示版本信息"""
    current_version = get_current_version()
    if current_version:
        colored_print(f"当前版本: v{current_version}", Colors.GREEN)

        # 显示最新的几个标签
        success, tags, _ = run_command("git tag --sort=-version:refname | head -5")
        if success and tags:
            colored_print("最近的标签:", Colors.BLUE)
            for tag in tags.split("\n"):
                print(f"  {tag}")
    else:
        colored_print("无法获取版本信息", Colors.RED)


def pre_release_checks() -> bool:
    """发布前检查"""
    colored_print("🔍 执行发布前检查...", Colors.WHITE)

    checks = [
        ("Git工作区状态", check_git_status),
        ("Git远程仓库", check_git_remote),
    ]

    # 检查必要的命令
    required_commands = ["git", "cz", "uv"]
    for cmd in required_commands:
        if not check_command_exists(cmd):
            colored_print(f"错误: 找不到命令 '{cmd}'", Colors.RED)
            if cmd == "cz":
                colored_print(
                    "请安装commitizen: uv add --dev commitizen", Colors.YELLOW
                )
            elif cmd == "uv":
                colored_print("请安装uv: https://docs.astral.sh/uv/", Colors.YELLOW)
            return False

    # 执行检查
    for check_name, check_func in checks:
        if not check_func():
            colored_print(f"❌ {check_name}检查失败", Colors.RED)
            return False
        colored_print(f"✅ {check_name}检查通过", Colors.GREEN)

    return True


def main():
    parser = argparse.ArgumentParser(
        description="发布DAS客户端新版本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s patch              发布补丁版本
  %(prog)s minor --push       发布次要版本并自动推送
  %(prog)s major --dry-run    预览主要版本发布
  %(prog)s --current          显示当前版本信息
        """,
    )

    parser.add_argument(
        "increment_type",
        nargs="?",
        choices=["major", "minor", "patch"],
        help="版本增量类型: major, minor或patch",
    )

    parser.add_argument(
        "--current",
        action="store_true",
        help="显示当前版本信息",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="预览模式，不实际执行更改",
    )

    parser.add_argument(
        "--push",
        action="store_true",
        help="发布后自动推送到远程仓库",
    )

    parser.add_argument(
        "--no-push-tags",
        action="store_true",
        help="推送时不包括标签",
    )

    args = parser.parse_args()

    # 确保当前目录是项目根目录
    script_dir = Path(__file__).parent.absolute()
    project_root = script_dir.parent
    os.chdir(project_root)

    # 显示版本信息
    if args.current:
        show_version_info()
        return

    # 检查参数
    if not args.increment_type:
        parser.print_help()
        return

    colored_print("🚀 DAS客户端发布工具", Colors.WHITE)

    # 显示当前状态
    current_version = get_current_version()
    if current_version:
        colored_print(f"当前版本: v{current_version}", Colors.BLUE)

    branch = get_current_branch()
    if branch:
        colored_print(f"当前分支: {branch}", Colors.BLUE)

    if args.dry_run:
        colored_print("🔍 预览模式 - 不会实际执行更改", Colors.YELLOW)

    # 执行发布前检查
    if not args.dry_run and not pre_release_checks():
        colored_print("❌ 发布前检查失败", Colors.RED)
        sys.exit(1)

    # 更新版本号
    result = bump_version(args.increment_type, args.dry_run)
    if not result:
        colored_print("❌ 版本更新失败", Colors.RED)
        sys.exit(1)

    # 获取新版本号
    if not args.dry_run:
        new_version = get_current_version()
        if not new_version:
            colored_print("❌ 无法获取新版本号", Colors.RED)
            sys.exit(1)
    else:
        # 预览模式下从输出中提取版本号
        lines = result.split("\n")
        new_version = None
        for line in lines:
            if "bump to" in line.lower() or "->" in line:
                # 尝试提取版本号
                parts = line.split()
                for part in parts:
                    if part.startswith("v") or "." in part:
                        new_version = part.replace("v", "")
                        break
                if new_version:
                    break

        if not new_version:
            new_version = "x.x.x"  # 预览模式的占位符

    # 更新版本文件
    if not update_version_files(new_version, args.dry_run):
        if not args.dry_run:
            colored_print("❌ 更新版本文件失败", Colors.RED)
            sys.exit(1)

    if args.dry_run:
        colored_print(f"\n🔍 预览完成! 将要发布版本: v{new_version}", Colors.CYAN)
        colored_print("运行时不加 --dry-run 参数来实际执行发布", Colors.YELLOW)
        return

    # 推送更改
    if args.push:
        if not push_changes(not args.no_push_tags):
            colored_print("❌ 推送失败", Colors.RED)
            sys.exit(1)
    else:
        colored_print("\n📌 手动推送提示:", Colors.YELLOW)
        colored_print("git push && git push --tags", Colors.WHITE)

    colored_print(f"\n🎉 发布完成! 新版本: v{new_version}", Colors.GREEN)
    colored_print("CHANGELOG.md已自动更新", Colors.BLUE)


if __name__ == "__main__":
    main()
