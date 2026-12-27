"""Validate a stationary center and build a relative XZ scan without hardware IO."""
from core import ScanConfig, finite, axis_values


def centered_points(config, center, plan):
    """Build row-dependent X/Z spacing; no hardware access or coordinate reset."""
    zones=plan.get('step_zones')
    fast_axis=plan.get('continuous_fast_axis','X')
    if fast_axis not in ('X','Z'): raise ValueError('行内扫描轴仅支持 X 或 Z')
    if fast_axis=='Z':
        if config.plane!='XZ' or zones:
            raise ValueError('ZX路径需要XZ平面与独立的均匀网格，不复用Z分区行定义')
        config.validate()
        xx=axis_values(config.a_start,config.a_end,config.a_step)
        zz=axis_values(config.b_start,config.b_end,config.b_step)
        if len(xx)*len(zz)>10000: raise ValueError('单次扫描最多 10000 点')
        result=[]
        for row,x in enumerate(xx):
            order=range(len(zz)) if row%2==0 else range(len(zz)-1,-1,-1)
            for col in order:
                xyz=(x,config.fixed,zz[col]);config.check_position(xyz)
                result.append(dict(id=len(result)+1,row=row,col=col,xyz=xyz))
        return result
    if not zones: return config.points()
    if config.plane!='XZ': raise ValueError('分区步长仅支持 XZ 扫描')
    config.validate()
    x0,x1=map(finite,plan['x_offsets_mm'])
    z0,z1=map(finite,plan['z_offsets_mm'])
    rows={}
    last_end=None
    for zone in zones:
        lo,hi=map(finite,zone['z_offsets_mm'])
        step=finite(zone['step_mm'])
        if lo<z0 or hi>z1 or (last_end is not None and lo!=last_end):
            raise ValueError('分区须按 Z 顺序连续覆盖扫描范围')
        if last_end is None and lo!=z0: raise ValueError('分区缺少起始区域')
        # Shared boundaries belong to the finer zone.
        for z in axis_values(lo,hi,step): rows[z]=min(rows.get(z,step),step)
        last_end=hi
    if last_end!=z1: raise ValueError('分区缺少结束区域')
    points=[]
    for row,(z,step) in enumerate(sorted(rows.items())):
        xx=axis_values(x0,x1,step)
        cols=range(len(xx)) if row%2==0 else range(len(xx)-1,-1,-1)
        for col in cols:
            xyz=(finite(center[0])+xx[col],finite(center[1]),finite(center[2])+z)
            config.check_position(xyz)
            points.append(dict(id=len(points)+1,row=row,col=col,xyz=xyz))
    if len(points)>10000: raise ValueError('单次扫描最多 10000 点')
    return points


def centered_config(base, center, plan):
    if len(center)!=3: raise ValueError('中心必须包含 XYZ')
    xyz=tuple(finite(value,'中心坐标') for value in center)
    config=ScanConfig.from_dict(base.to_dict())
    config.plane='XZ'
    config.a_start=xyz[0]+finite(plan['x_offsets_mm'][0])
    config.a_end=xyz[0]+finite(plan['x_offsets_mm'][1])
    config.a_step=finite(plan['step_mm'])
    config.b_start=xyz[2]+finite(plan['z_offsets_mm'][0])
    config.b_end=xyz[2]+finite(plan['z_offsets_mm'][1])
    config.b_step=config.a_step
    config.fixed=xyz[1]
    config.feed=finite(plan['feed_mm_min'])
    config.settle_ms=int(plan.get('settle_ms',500))
    config.samples=int(plan.get('samples_per_point',5))
    config.interval_ms=int(plan.get('interval_ms',50))
    # Raw voltage remains authoritative until a separate calibration is verified.
    config.calibration.enabled=False
    config.check_position(xyz)
    centered_points(config,xyz,plan)  # Reject the entire path before any motor command.
    return config


def apply_config(window, config, custom_points=None):
    window.plane.setCurrentIndex(1)
    for fields,values in zip(window.ranges,((config.a_start,config.a_end,config.a_step),
                                          (config.b_start,config.b_end,config.b_step))):
        for field,value in zip(fields,values): field.setValue(value)
    window.fixed.setValue(config.fixed); window.feed.setValue(config.feed)
    window.settle.setValue(config.settle_ms); window.samples.setValue(config.samples)
    window.interval.setValue(config.interval_ms)
    window.calibration=config.calibration
    window.prepared_scan_points=custom_points
    window.prepared_scan_config=config.to_dict() if custom_points is not None else None
    if window.preview(silent=True) is None: raise ValueError('扫描预览失败')
