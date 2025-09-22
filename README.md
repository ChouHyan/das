# 南智传感DAS客户端

南智传感DAS客户端是一个基于PySide6的跨平台桌面应用程序，用于连接和管理南智传感的DAS设备。

## 项目架构

```ascii
+---------------------------+
|        run.py             | 应用程序入口点
+---------------------------+
            |
            v
+---------------------------+
|    ui/application.py      | 应用程序主类
+---------------------------+
            |
            v
+---------------------------+
|    ui/main_window.py      | 主窗口界面
+---------------------------+
            |
            v
+-------------+-------------+-------------+
|             |             |             |
|             |             |             |
 v             v             v             v
+-------------+  +-----------+  +-----------+  +-----------+
| 数据处理线程 |  | 数据保存线程 |  | 音频播放线程 |  | 事件处理线程 |
+-------------+  +-----------+  +-----------+  +-----------+
      |                |              |              |
      v                v              v              v
+----------------------------------------------------------+
|                      core                                 |
|  设备管理、配置管理、数据处理、通信等核心功能              |
+----------------------------------------------------------+
```

### 主要模块

- **ui**: 用户界面相关组件
  - **application.py**: 应用程序主类，负责初始化和管理应用程序实例
  - **main_window.py**: 主窗口实现，包含所有UI元素和交互逻辑
  - **components**: 自定义UI组件（图表、开关等）
  - **dialogs**: 各种对话框实现（设置、关于等）

- **core**: 核心功能模块
  - **device_manager.py**: 设备管理，负责与DAS设备的通信
  - **config_manager.py**: 配置管理，处理应用程序设置
  - **worker**: 各种工作线程实现
    - **data_process_worker.py**: 数据处理线程
    - **storage_worker.py**: 数据保存线程
    - **audio_worker.py**: 音频播放线程
    - **event_worker.py**: 事件处理线程

- **utils**: 工具类和辅助函数
  - **logger.py**: 日志记录
  - **version.py**: 版本信息
  - **data.py**: 数据处理工具
  - **app.py**: 应用程序辅助函数

- **assets**: 资源文件
  - **icons**: 图标资源
  - **styles**: 样式表
  - **data**: 数据文件

## 线程

### 数据处理线程

参数：相位、幅值、峰值、单点索引、上一次最后一组相位值

1. 接收采集卡的幅值、相位数据
2. 根据工作模式判断，调用分布式/弱光栅数据处理方法，生成：短时能量图、瀑布图、频谱图、单点时域曲线、单点频域曲线
3. 相位解卷绕需要结合上一组相位值
4. 将生成数据发送到主线程中，更新图表

### 数据保存线程

接收相位、幅值、峰值，将数据写入文件

### 音频播放线程

参数：单点时域波形、采样率

接收单点时域波形数据，根据采样率对数据进行归一化，实时播放音频

## 打包发布

项目提供了多种打包方式，生成的包名会自动包含版本信息：

### 快速打包（推荐）

#### Windows
```cmd
# 双击运行
build.bat

# 或使用命令行
python scripts/build_zip.py
```

#### macOS/Linux
```bash
# 交互式菜单
./build.sh

# 或直接打包
python scripts/build_zip.py

# 或使用 make
make build
```

### 高级打包选项

```bash
# 构建所有平台的包
python scripts/build_with_version.py all --clean

# 构建指定平台
python scripts/build_with_version.py windows
python scripts/build_with_version.py macos  
python scripts/build_with_version.py linux

# 使用 Makefile (macOS/Linux)
make build-all    # 构建所有平台
make clean        # 清理构建文件
make check        # 检查环境
```

### 输出说明

生成的zip文件格式：`das-client-v{版本号}-{平台}.zip`

例如：
- `das-client-v1.6.0-windows.zip`
- `das-client-v1.6.0-macos.zip`
- `das-client-v1.6.0-linux.zip`

所有构建文件位于 `dist/` 目录中。

### 版本管理

项目使用增强的发布脚本，支持多种版本管理功能：

#### 基本用法

```bash
# 查看当前版本信息
python scripts/release.py --current

# 预览发布（不实际执行）
python scripts/release.py patch --dry-run

# 发布新版本
python scripts/release.py patch   # 修复版本 1.6.0 -> 1.6.1
python scripts/release.py minor   # 次要版本 1.6.0 -> 1.7.0  
python scripts/release.py major   # 主要版本 1.6.0 -> 2.0.0

# 发布并自动推送
python scripts/release.py patch --push
```

#### 便捷方式

```bash
# 使用 Makefile (macOS/Linux)
make release          # 发布补丁版本
make release-minor    # 发布次要版本
make release-major    # 发布主要版本
make release-push     # 发布并推送
make preview-release  # 预览发布

# 使用交互式脚本
./build.sh           # Unix系统，选择选项6
build.bat            # Windows系统，选择选项5
```

#### 功能特性

- ✅ **彩色输出**: 更清晰的状态提示
- ✅ **预览模式**: 支持 `--dry-run` 预览发布
- ✅ **自动检查**: 发布前检查环境和git状态
- ✅ **版本文件同步**: 自动更新多个版本文件
- ✅ **自动推送**: 支持 `--push` 自动推送到远程仓库
- ✅ **错误处理**: 优雅的错误处理和提示
- ✅ **分支显示**: 显示当前分支和版本信息
