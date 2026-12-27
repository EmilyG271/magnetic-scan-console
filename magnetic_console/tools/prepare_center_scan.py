"""Standby console: retain printer coordinates; move only on a fresh explicit request.

Usage: pythonw tools/prepare_center_scan.py PATH_TO_PREPARED_PLAN
Writes its session nonce and state to artifacts/connected_console_status.json.
The request file supports only connect_sensors, start_prepared_scan and stop.
"""
import json
import os
import sys
import traceback
import uuid
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PySide6 import QtCore, QtGui, QtWidgets as W
import app as console
from prepared import centered_config,centered_points,apply_config

plan_path=Path(sys.argv[1]).resolve()
plan=json.loads(plan_path.read_text(encoding='utf-8'))
if plan.get('expected_center_logical_mm') is None:
    raise ValueError('该计划尚未登记本次中心坐标；未打开设备。请先完成中心确认。')
logs=ROOT/'artifacts'; logs.mkdir(exist_ok=True)
stream=(logs/'prepared_console.log').open('a',encoding='utf-8',buffering=1)
sys.stdout=stream; sys.stderr=stream
sys.excepthook=lambda kind,value,tb:traceback.print_exception(kind,value,tb,file=stream)
status_path=logs/'connected_console_status.json'
request_path=logs/'prepared_scan_request.json'
nonce=uuid.uuid4().hex
prepared=False; blocked=False; pending_start=False; last_request=None; last_error=None
center=None
recovering_reference=False

application=W.QApplication([]); application.setStyle('Fusion'); application.setStyleSheet(console.STYLE)
application.setFont(QtGui.QFont('Microsoft YaHei UI',9))
# Avoid requesting a USB reset; the retained coordinates are still checked below.
console.SerialPrinter=partial(console.SerialPrinter,preserve_reset=True)
window=console.Window()
original_warning=window.warning
def warning(error):
    global last_error
    last_error=str(error)
    window.log(last_error)
    window.stage.setText('操作未完成 · '+last_error)
window.warning=warning
window.mode.setCurrentIndex(1); window.printer_only.setChecked(True)
window.calibration.enabled=False
for port in window.sensor_ports: port.setCurrentText('')
window.show()

def write_status():
    state=('error' if blocked or window.faulted or last_error else
           'scanning' if window.engine is not None else
           'ready' if prepared and window.sensor is not None else
           'ready_printer_only' if prepared else 'connecting')
    data=dict(status=state,updated_at=datetime.now().astimezone().isoformat(),pid=os.getpid(),
        console_nonce=nonce,plan_path=str(plan_path),center_logical_mm=center,
        xyz_logical_mm=window.current_xyz,printer_connected=window.connected,
        probes_verified=window.sensor is not None and not window.faulted,
        operation=getattr(window,'task_kind',None) if window.task is not None else None,
        stage=window.stage.text(),error=last_error,
        motion_requested=pending_start or window.engine is not None,
        session_path=str(window.session_path) if window.session_path else None,
        completed_points=len(window.records),planned_points=len(window.plan),
        acquisition_mode='continuous_rows' if window.connection.get('continuous_motion') else 'point_and_dwell',
        completed_rows=getattr(window,'continuous_rows_done',0),
        live_csv=str(window.monitor_path) if window.monitor_path else None,
        display_values=[value.text() for value,caption in window.metrics],unit=window.calibration.unit,
        log=window.logs.toPlainText()[-5000:])
    temporary=status_path.with_suffix('.json.tmp')
    try:
        temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        temporary.replace(status_path)
    except PermissionError:
        # Windows readers can briefly deny rename. Status telemetry must not
        # cancel a pending start or masquerade as a device/scan failure.
        # The next timer tick retries with the latest state.
        return

def poll():
    global prepared,blocked,pending_start,last_request,last_error,center,recovering_reference
    try:
        if window.connected and window.task is None and not prepared and not blocked:
            current=tuple(window.current_xyz)
            expected=plan.get('expected_start_logical_mm',plan['expected_center_logical_mm'])
            if any(abs(a-b)>.15 for a,b in zip(current,expected)):
                if (not recovering_reference and plan.get('restore_local_reference_at_confirmed_center') is True
                        and plan.get('operator_confirmed_physical_center') is True
                        and all(abs(value)<.001 for value in current)):
                    recovering_reference=True
                    def restore():
                        window.printer.command('M400',10)
                        window.printer.command('G92 X%.4f Y%.4f Z%.4f'%tuple(expected))
                        result=window.printer.position()
                        if any(abs(a-b)>.15 for a,b in zip(result,expected)):
                            raise RuntimeError('局部中心坐标登记失败，未启动扫描')
                        return result
                    def restored(result):
                        window.handle_event('position',result)
                        window.log('按操作者确认的当前线圈中心登记局部坐标；这不是机械回零。')
                    window.stage.setText('登记线圈中心的局部参考坐标 · 不执行运动')
                    window.run_task(restore,restored,'register_center')
                    write_status()
                    return
                blocked=True
                raise ValueError('重连后坐标发生变化，禁止按旧中心执行扫描：'+str(current)+' / '+str(expected))
            scan_center=tuple(plan['expected_center_logical_mm'])
            config=centered_config(window.config(),scan_center,plan['scan'])
            points=centered_points(config,scan_center,plan['scan'])
            if plan.get('continuous_motion') is True:
                window.connection['continuous_motion']=True
            fast_axis=plan['scan'].get('continuous_fast_axis','X')
            apply_config(window,config,points if plan['scan'].get('step_zones') or fast_axis=='Z' else None)
            center=scan_center
            window.connection.update(experiment_setup_path=str(plan_path),
                scan_center_logical_mm=list(center),probe_axis_mapping='unconfirmed',
                channel_device_order=['153','154','155'],continuous_fast_axis=fast_axis)
            if plan.get('center_is_coil_center',True):
                window.connection['coil_center_logical_mm']=list(center)
            else:
                window.connection.pop('coil_center_logical_mm',None)
                window.connection['center_definition']=plan.get('center_definition','operator selected scan center')
            if 'current_multiplier' in plan:
                window.connection['current_multiplier']=plan['current_multiplier']
                window.connection['current_regime']=plan['current_regime']
            if plan['scan'].get('x_speed_profile'):
                window.connection['x_speed_profile']={'center_x_mm':center[0],**plan['scan']['x_speed_profile']}
            if plan.get('z_speed_profile'):
                window.connection['z_speed_profile']=plan['z_speed_profile']
            if plan.get('max_duration_s'):
                window.connection['max_duration_s']=plan['max_duration_s']
            if plan['scan'].get('step_zones'):
                window.connection['step_zones']=plan['scan']['step_zones']
            runtime=dict(center_logical_mm=list(center),absolute_config=config.to_dict(),
                point_count=len(points),status='prepared_no_motion',source_plan=str(plan_path))
            (plan_path.parent/'prepared_runtime.json').write_text(json.dumps(runtime,ensure_ascii=False,indent=2),encoding='utf-8')
            prepared=True
            window.stage.setText(f'中心对称 XZ 路径已准备（沿{fast_axis}连续） · 等待探头恢复和开始指令')
            window.log('扫描中心坐标已核实；路径准备期间未发送移动命令。')

        if request_path.exists():
            request=json.loads(request_path.read_text(encoding='utf-8'))
            request_id=request.get('request_id')
            if request.get('console_nonce')==nonce and request_id and request_id!=last_request:
                if request.get('operation')!='stop' and window.task is not None:
                    write_status()
                    return
                last_request=request_id
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(request['requested_at'])).total_seconds()
                if not 0<=age<=120: raise ValueError('指令已过期，未执行')
                operation=request['operation']
                if operation=='stop':
                    pending_start=False; window.stop_scan()
                elif operation in ('connect_sensors','start_prepared_scan'):
                    if not prepared or blocked: raise ValueError('扫描中心尚未准备，未移动')
                    if operation=='start_prepared_scan' and request.get('region_confirmed') is not True:
                        raise ValueError('缺少本次区域确认，未移动')
                    last_error=None
                    pending_start=operation=='start_prepared_scan'
                    window.connect_sensors()
                else: raise ValueError('不支持的指令，未执行')

        if pending_start and window.task is None:
            pending_start=False
            if window.faulted or window.sensor is None:
                raise ValueError('三路探头未通过连续读数检查，未启动扫描')
            if any(abs(a-b)>.15 for a,b in zip(window.current_xyz,plan.get('expected_start_logical_mm',center))):
                raise ValueError('探头离开了准备时的中心，未启动扫描')
            window.reference.setChecked(True)
            window.start_scan()
        write_status()
    except Exception as error:
        last_error=str(error); pending_start=False
        window.log(last_error); window.stage.setText(last_error)
        write_status()

timer=QtCore.QTimer(window); timer.setInterval(500); timer.timeout.connect(poll); timer.start()
write_status()
QtCore.QTimer.singleShot(300,window.connect_devices)
sys.exit(application.exec())
