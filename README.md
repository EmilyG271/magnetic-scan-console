# 磁场扫描控制台

用于铁磁性材料表面漏磁实验的 Windows 桌面程序。控制台连接 Marlin 移动台和三路 YSC-4201 电压传感器，可执行定点扫描、按计划连续扫描，显示采集结果并保存 CSV。

![模拟扫描界面](docs/simulation.png)

## 快速开始

在 Windows x64 上安装标准版 Python 3.14，保留 Python Launcher。在仓库根目录运行：

```powershell
.\install.cmd
.\magnetic_console\启动控制台.cmd
```

首次安装从 Python 包索引下载锁定版本的依赖。启动后选择「模拟演示」，依次点击「进入模拟」「预览路径」「开始扫描」。扫描完成后，可通过「打开数据目录」查看 CSV，或导出分布图。模拟模式可在无硬件时运行，输出用于检验软件流程。

## 实验装置

- **移动台**使用 Marlin 固件，通过 USB 串口连接。按本机实际情况填写 COM 端口、波特率和行程限制。
- **三路电压**由厂商 32 位 YXLab SDK 读取。按厂商方式安装 YXLab 与驱动并配对传感器，从仓库根目录运行 `.\build-bridge.ps1`，用自带的 C# 源码编译 x86 桥接程序。
- **扫描方式**可在普通控制台执行停稳定点采样，也可加载 XZ/ZX 计划执行连续扫描。见[接入硬件与连续扫描](docs/hardware.md)。
- **数据字段**见[采集原理与 CSV 字段](docs/data-format.md)。`examples/` 提供扫描模板和同一次硬件扫描的两份 CSV 摘录。

## 验证

安装依赖并编译桥接程序后，从仓库根目录运行：

```powershell
$python = '.\magnetic_console\.venv\Scripts\python.exe'
& $python -m unittest discover -s magnetic_console/tests -p 'test_*.py' -q
& $python magnetic_console/tests/smoke_gui.py
& $python magnetic_console/tests/smoke_live.py
```

自动测试覆盖路径生成、逐点和连续采集、串口协议解析、数据保存及界面流程。测试使用模拟或替身设备，桥接测试仅检查进程应答。Windows 工作流运行同一组验证。实际测量前，需按本次装夹核对位置参考、探头方向、零点及灵敏度。

## 项目文件

| 文件 | 内容 |
| --- | --- |
| `magnetic_console/app.py` | 界面、运行状态和结果显示 |
| `magnetic_console/core.py` | 扫描网格与电压标定 |
| `magnetic_console/acquisition.py`、`continuous.py` | 定点与连续采集、会话文件 |
| `magnetic_console/devices.py`、`bridge/YixiBridge.cs` | 移动台、传感器与 Windows x86 桥接 |
| `magnetic_console/tests/` | 回归与界面测试 |

厂商 YXLab 和设备驱动由使用者从厂商渠道安装。
