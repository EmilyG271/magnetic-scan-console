"""Bounded motion diagnostics without homing or coordinate resets."""
import re
from core import Cancelled

def demo_xz(printer, expected_start, stop, report, *, slow=False):
    """Run a bounded XZ demonstration from the verified start pose."""
    rows, rise = (2, 2) if slow else (4, 5)
    x_feed, z_feed = (200, 45) if slow else (600, 90)
    def check_limits():
        states = {}
        for line in printer.command('M119'):
            match = re.match(r'([xz]_(?:min|max)):\s*(open|TRIGGERED)', line, re.I)
            if match:
                states[match[1].lower()] = match[2].lower()
        for end in ('x_min', 'x_max', 'z_min', 'z_max'):
            if states.get(end) != 'open':
                raise RuntimeError(f'{end} 限位触发或状态缺失，已停止调度')

    def verify_position(snapshot, target):
        for position in (snapshot['logical'], snapshot['step_position']):
            if position is None or any(abs(a-b) > .12 for a, b in zip(position, target)):
                raise RuntimeError('主板坐标与此次走位目标不符，已停止调度')

    printer.wait_idle()
    printer.command('M105')
    check_limits()
    start = printer.snapshot()
    verify_position(start, expected_start)
    x, y, z = start['logical']
    target = (x, y, z)
    for row in range(rows):
        report(f'XZ 蛇形走位 · 第 {row+1}/{rows} 行')
        if row:
            for increment in range(1, rise+1):
                if stop.is_set():
                    raise Cancelled()
                target = (target[0], y, z + rise*(row-1) + increment)
                printer.move(target, z_feed, stop)
                verify_position(printer.snapshot(), target)
                check_limits()
        for increment in range(5, 51, 5):
            if stop.is_set():
                raise Cancelled()
            target = (x + (50-increment if row % 2 else increment), y, z + rise*row)
            printer.move(target, x_feed, stop)
            verify_position(printer.snapshot(), target)
            check_limits()
    return {'status': 'xz_demo_complete', 'start': start['logical'], 'end': target,
            'rows': rows, 'width_mm': 50, 'height_mm': rise*(rows-1),
            'x_feed_mm_min': x_feed, 'z_feed_mm_min': z_feed,
            'physical_motion_verified': False}

def probe_axis(printer,axis,distance,stop,clearance_confirmed=False):
    if not clearance_confirmed: raise ValueError('未确认现场余量')
    if axis not in ('Y','Z'): raise ValueError('此测试仅允许 Y/Z')
    if not 0<distance<=(2 if axis=='Y' else .5): raise ValueError('测试距离超限')
    def limits():
        values={}
        for line in printer.command('M119'):
            m=re.match(r'([xyz]_(?:min|max)):\s*(open|TRIGGERED)',line,re.I)
            if m: values[m[1].lower()]=m[2].lower()
        for end in ('min','max'):
            if values.get(axis.lower()+'_'+end)!='open':
                raise RuntimeError(axis+' 轴限位已触发或状态缺失，未下发下一段移动')
    printer.wait_idle(); limits()
    before=printer.snapshot()
    if before['step_position'] is None: raise RuntimeError('缺少计步位置')
    index='XYZ'.index(axis)
    for part in range(2):
        if stop.is_set(): raise Cancelled()
        limits()
        target=list(before['logical']); target[index]+=distance*(part+1)/2
        printer.move(target,60 if axis=='Y' else 30,stop)
    after=printer.snapshot()
    for i in range(3):
        expected=before['step_position'][i]+(distance if i==index else 0)
        if abs(after['step_position'][i]-expected)>.1:
            raise RuntimeError('计步增量异常；未验证机械位移')
    return {'status':'axis_probe_complete','axis':axis,'travelled_mm':distance,
        'before':before,'after':after,'physical_motion_verified':False}
