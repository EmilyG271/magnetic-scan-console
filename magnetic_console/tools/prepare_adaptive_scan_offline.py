"""Save the pending XZ plan and relative waypoints; never open any hardware."""
import csv
import json
import math
import sys
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from core import ScanConfig
from prepared import centered_config,centered_points


def make_plan():
    return dict(created_at=datetime.now().astimezone().isoformat(),
        status='prepared_offline_awaiting_user_start',start_authorized=False,motion_sent=False,
        operator_confirmed_physical_center=False,region_confirmed_by_user=False,
        expected_center_logical_mm=None,
        coordinate_frame='Relative to physical position when operator confirms start; no machine origin assigned yet',
        scan=dict(x_offsets_mm=[-40,40],z_offsets_mm=[-40,40],step_mm=2.5,
            feed_mm_min=720,settle_ms=200,samples_per_point=1,interval_ms=50,
            step_zones=[dict(z_offsets_mm=[-40,-10],step_mm=2.5),
                        dict(z_offsets_mm=[-10,10],step_mm=2),
                        dict(z_offsets_mm=[10,40],step_mm=2.5)]),
        max_duration_s=1800,
        time_limit_policy='Stop dispatching new points after 1800 seconds; current point may finish. Partial coverage is saved.',
        channel_device_order=['153','154','155'],probe_axis_mapping='unconfirmed',
        raw_voltage_unit='V',magnetic_conversion_enabled=False,current_settings_A=None)


if __name__=='__main__':
    plan=make_plan()
    # This positive local frame is ONLY for offline bounds validation.
    # No G92, homing, serial access, or live-coordinate claim is made here.
    center=(50,0,50)
    base=ScanConfig(bounds={'X':[0,120],'Y':[0,100],'Z':[0,120]},simulation=False)
    config=centered_config(base,center,plan['scan'])
    points=centered_points(config,center,plan['scan'])
    distance=math.dist(center,points[0]['xyz'])+sum(math.dist(a['xyz'],b['xyz']) for a,b in zip(points,points[1:]))
    plan.update(point_count=len(points),rows=len({p['row'] for p in points}),
        path_distance_mm=distance,
        motion_and_settle_lower_bound_min=distance/config.feed+len(points)*config.settle_ms/60000,
        timing_note='Lower bound excludes serial, firmware, Bluetooth latency and acceleration; full coverage within 30 min is unverified.')
    folder=ROOT.parent/'magnetic_data'/datetime.now().strftime('adaptive_scan_preparation_%Y%m%d_%H%M%S')
    folder.mkdir(parents=True,exist_ok=False)
    (folder/'prepared_plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
    with (folder/'relative_scan_points.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(['point_id','row','col','relative_x_mm','relative_y_mm','relative_z_mm','row_step_mm','feed_mm_min'])
        for p in points:
            x,y,z=(a-b for a,b in zip(p['xyz'],center))
            writer.writerow([p['id'],p['row'],p['col'],x,y,z,2 if abs(z)<=10 else 2.5,config.feed])
    (folder/'扫描说明.txt').write_text(
        '待开始的分区步长 XZ 扫描（尚未连接、登记坐标或发送运动）\n'
        '以开始时当前位置为中心，X、Z 各 ±40 mm，Y 保持不变。\n'
        'Z 在 [-10,+10] mm（含边界）内，X 与 Z 步长均为 2 mm；其余区域为 2.5 mm。\n'
        '35 行、1243 点；蛇形；720 mm/min；每点停稳 200 ms，三通道各取 1 次。\n'
        '30 分钟后停止派发新点，当前点可能稍后结束；不能保证届时已覆盖全部点。\n'
        '仅记录三路原始电压 V 与位置，磁场标定及通道方向尚未确认。\n'
        '用户确认开始后再核实连接、登记当前中心坐标；不得复用旧扫描中心。\n',encoding='utf-8')
    print(json.dumps(dict(folder=str(folder),point_count=len(points),path_distance_mm=distance),ensure_ascii=False))
