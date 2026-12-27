# 接入硬件与连续扫描

## 连接与现场检查

1. 安装厂商 YXLab，确认安装目录中有 `yxsensor.dll`。默认目录为 `C:\Program Files (x86)\Yixi\YXLab`。按厂商说明在 Windows 上配对探头，退出占用同一设备的 YXLab 和 Repetier-Host。
2. 使用 Windows .NET Framework 4.x 的 x86 C# 编译器运行仓库的 `build-bridge.ps1`。控制台通过 JSON 行与桥接程序交换指令和读数。
3. 在「设备」页选「实际设备」，按设备管理器中的端口和固件设置填写串口参数。项目装置使用 250000 baud。三个探头端口全部留空时，程序按设备名匹配实验用探头 100-153、100-154、100-155，依次对应 v1、v2、v3。换用其他编号的探头时，应核对桥接源码中的设备匹配。三路物理朝向需要现场登记。
4. 使用「定点采集」检查电压和位置。核实行程、限位、装夹、线缆余量和到首点的移动路径后，再启用运动。软件的「停止调度」会阻止后续运动段，已经下发的运动可能继续执行。

## 连续蛇形扫描

`examples/xz.template.json` 沿 X 往返、Z 每行推进 2 mm。`examples/zx.template.json` 沿 Z 往返、X 每行推进 2 mm。两个模板均固定 Y，覆盖范围和速度写在模板中。

1. 用普通控制台读取本次扫描中心和当前逻辑坐标，保存本机端口和安全范围，然后关闭普通控制台释放串口。
2. 复制模板至自己的计划文件。按本次实验填写 `expected_center_logical_mm`、`expected_start_logical_mm`、试件与工况。对 XZ 模板还需令 `z_speed_profile.center_z_mm` 与中心 Z 一致。按实际装夹核对扫描区域及首段路径后再确认计划。
3. 从仓库根目录加载计划：

   ```powershell
   .\magnetic_console\.venv\Scripts\python.exe .\magnetic_console\tools\prepare_center_scan.py .\my_plan.json
   ```

4. 连接探头并确认三路电压持续更新。检查路径预览与坐标参考后点击「开始扫描」。利用会话状态与实际写入的 CSV 检查运行结果。
