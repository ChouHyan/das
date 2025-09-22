#!/bin/bash

# DAS客户端打包工具

set -e

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 获取版本号
if [ -f "version.txt" ]; then
    VERSION=$(cat version.txt)
    echo -e "${BLUE}DAS客户端打包工具${NC}"
    echo -e "当前版本: ${GREEN}v${VERSION}${NC}"
else
    echo -e "${RED}错误: 找不到version.txt文件${NC}"
    exit 1
fi

# 检测平台
PLATFORM=$(python -c "import platform; print(platform.system().lower().replace('darwin', 'macos'))")
echo -e "当前平台: ${YELLOW}${PLATFORM}${NC}"

echo ""
echo "选择操作:"
echo "1. 构建当前平台包"
echo "2. 构建所有平台包"
echo "3. 清理构建文件"
echo "4. 运行应用"
echo "5. 检查环境"
echo "6. 发布新版本"
echo "7. 退出"
echo ""

read -p "请选择 (1-7): " choice

case $choice in
    1)
        echo ""
        echo -e "${BLUE}构建当前平台包...${NC}"
        python scripts/build_zip.py
        ;;
    2)
        echo ""
        echo -e "${BLUE}构建所有平台包...${NC}"
        python scripts/build_with_version.py all --clean
        ;;
    3)
        echo ""
        echo -e "${YELLOW}清理构建文件...${NC}"
        rm -rf build/ dist/ *.spec.bak
        find . -name "*.pyc" -delete 2>/dev/null || true
        find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
        echo -e "${GREEN}清理完成${NC}"
        ;;
    4)
        echo ""
        echo -e "${BLUE}运行应用...${NC}"
        python run.py
        ;;
    5)
        echo ""
        echo -e "${BLUE}检查环境...${NC}"
        echo "Python: $(python --version)"
        echo "PyInstaller: $(pyinstaller --version 2>/dev/null || echo 'Not installed')"
        echo "UV: $(uv --version 2>/dev/null || echo 'Not installed')"
        echo "当前平台: ${PLATFORM}"
        echo "当前版本: v${VERSION}"
        ;;
    6)
        echo ""
        echo -e "${BLUE}发布新版本...${NC}"
        echo "选择版本类型:"
        echo "1. 补丁版本 (1.6.0 -> 1.6.1)"
        echo "2. 次要版本 (1.6.0 -> 1.7.0)" 
        echo "3. 主要版本 (1.6.0 -> 2.0.0)"
        echo "4. 预览发布"
        read -p "请选择 (1-4): " release_choice
        case $release_choice in
            1) python scripts/release.py patch ;;
            2) python scripts/release.py minor ;;
            3) python scripts/release.py major ;;
            4) python scripts/release.py patch --dry-run ;;
            *) echo -e "${RED}无效选择${NC}" ;;
        esac
        ;;
    7)
        echo "退出"
        exit 0
        ;;
    *)
        echo -e "${RED}无效选择${NC}"
        exit 1
        ;;
esac

echo ""
echo -e "${GREEN}操作完成!${NC}" 
