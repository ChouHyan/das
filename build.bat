@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

echo DAS客户端打包工具
echo.

REM 获取版本号
if exist version.txt (
    set /p VERSION=<version.txt
    echo 当前版本: v!VERSION!
) else (
    echo 错误: 找不到version.txt文件
    pause
    exit /b 1
)

echo.
echo 选择操作:
echo 1. 构建当前平台包
echo 2. 构建所有平台包
echo 3. 清理构建文件
echo 4. 运行应用
echo 5. 发布新版本
echo 6. 退出
echo.

set /p choice=请选择 (1-6): 

if "%choice%"=="1" (
    echo.
    echo 构建当前平台包...
    python scripts\build_zip.py
) else if "%choice%"=="2" (
    echo.
    echo 构建所有平台包...
    python scripts\build_with_version.py all --clean
) else if "%choice%"=="3" (
    echo.
    echo 清理构建文件...
    if exist build rmdir /s /q build
    if exist dist rmdir /s /q dist
    echo 清理完成
) else if "%choice%"=="4" (
    echo.
    echo 运行应用...
    python run.py
) else if "%choice%"=="5" (
    echo.
    echo 发布新版本...
    echo 选择版本类型:
    echo 1. 补丁版本 (1.6.0 -^> 1.6.1^)
    echo 2. 次要版本 (1.6.0 -^> 1.7.0^)
    echo 3. 主要版本 (1.6.0 -^> 2.0.0^)
    echo 4. 预览发布
    set /p release_choice=请选择 (1-4^): 
    if "!release_choice!"=="1" (
        python scripts\release.py patch
    ) else if "!release_choice!"=="2" (
        python scripts\release.py minor
    ) else if "!release_choice!"=="3" (
        python scripts\release.py major
    ) else if "!release_choice!"=="4" (
        python scripts\release.py patch --dry-run
    ) else (
        echo 无效选择
    )
) else if "%choice%"=="6" (
    echo 退出
    exit /b 0
) else (
    echo 无效选择
    pause
    exit /b 1
)

echo.
pause 
