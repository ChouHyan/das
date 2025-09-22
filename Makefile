# DAS客户端 Makefile
# 使用方法:
#   make build        # 构建当前平台的zip包
#   make build-all    # 构建所有平台的zip包
#   make clean        # 清理构建文件
#   make release      # 发布新版本

PYTHON := python
VERSION := $(shell cat version.txt)
PLATFORM := $(shell python -c "import platform; print(platform.system().lower().replace('darwin', 'macos'))")

.PHONY: help build build-all clean release release-minor release-major release-push preview-release test

help:
	@echo "DAS客户端构建工具"
	@echo ""
	@echo "可用命令:"
	@echo "  help           显示此帮助信息"
	@echo "  build          构建当前平台的zip包 ($(PLATFORM))"
	@echo "  build-all      构建所有平台的zip包"
	@echo "  clean          清理构建文件"
	@echo "  release        发布补丁版本"
	@echo "  release-minor  发布次要版本"
	@echo "  release-major  发布主要版本"
	@echo "  release-push   发布并自动推送"
	@echo "  preview-release 预览发布"
	@echo "  test           运行应用"
	@echo ""
	@echo "当前版本: v$(VERSION)"

build:
	@echo "构建 $(PLATFORM) 平台的包..."
	$(PYTHON) scripts/build_zip.py

build-all:
	@echo "构建所有平台的包..."
	$(PYTHON) scripts/build_with_version.py all --clean

clean:
	@echo "清理构建文件..."
	@rm -rf build/ dist/ *.spec.bak
	@find . -name "*.pyc" -delete
	@find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

release:
	@echo "发布新版本..."
	$(PYTHON) scripts/release.py patch

release-minor:
	@echo "发布次要版本..."
	$(PYTHON) scripts/release.py minor

release-major:
	@echo "发布主要版本..."
	$(PYTHON) scripts/release.py major

release-push:
	@echo "发布并推送..."
	$(PYTHON) scripts/release.py patch --push

preview-release:
	@echo "预览发布..."
	$(PYTHON) scripts/release.py patch --dry-run

test:
	@echo "运行应用..."
	$(PYTHON) run.py

# 显示当前版本
version:
	@echo "v$(VERSION)"

# 检查环境
check:
	@echo "检查环境..."
	@echo "Python: $(shell python --version)"
	@echo "PyInstaller: $(shell pyinstaller --version 2>/dev/null || echo 'Not installed')"
	@echo "当前平台: $(PLATFORM)"
	@echo "当前版本: v$(VERSION)"

# 安装依赖
install:
	@echo "安装依赖..."
	uv sync

# 快速构建（不清理）
quick-build:
	@echo "快速构建..."
	pyinstaller build-$(PLATFORM).spec 
