"""Optional row-continuous acquisition. Importing never connects or moves hardware.

Each serial move has one owner; the sensor is read by the scheduler while that
move executes. Voltage samples retain host timing and surrounding step reports,
not fabricated exact sample coordinates. No firmware limits are changed.
"""
import csv
import json
import math
import threading
import time
from datetime import datetime
from pathlib import Path
from acquisition import ScanEngine, utc_now
from core import Cancelled


def scan_rows(points, fast_axis='X'):
    if fast_axis not in ('X','Z'): raise ValueError('连续行轴仅支持 X 或 Z')
    axis='XYZ'.index(fast_axis)
    rows=[]
    for point in points:
        if not rows or rows[-1][0]['row']!=point['row']: rows.append([])
        rows[-1].append(point)
    seen=set()
    for row in rows:
        if row[0]['row'] in seen or len(row)<2: raise ValueError('连续扫描须提供完整且连续的行')
        seen.add(row[0]['row'])
        fixed=tuple(v for i,v in enumerate(row[0]['xyz']) if i!=axis)
        if any(tuple(v for i,v in enumerate(p['xyz']) if i!=axis)!=fixed for p in row):
            raise ValueError(f'连续扫描每行只能沿 {fast_axis} 移动')
        xx=[p['xyz'][axis] for p in row]
        if xx!=sorted(set(xx)) and xx!=sorted(set(xx),reverse=True):
            raise ValueError(f'行内 {fast_axis} 坐标必须单调')
    if not rows: raise ValueError('扫描路径为空')
    return rows


def row_moves(start, target, profile, default_feed):
    if profile is None:
        return [(target, default_feed)]
    center = float(profile['center_x_mm'])
    half_width = float(profile['slow_half_width_mm'])
    slow_feed = float(profile['slow_feed_mm_min'])
    if not math.isfinite(center) or not math.isfinite(half_width) or half_width <= 0 or not 1 <= slow_feed < default_feed:
        raise ValueError('X 中央慢速区参数无效')
    lo, hi = sorted((start[0], target[0]))
    boundaries = sorted(
        (x for x in (center-half_width, center+half_width) if lo < x < hi),
        reverse=target[0] < start[0],
    )
    moves = []
    previous = start[0]
    for x in [*boundaries, target[0]]:
        midpoint = (previous+x)/2
        feed = slow_feed if abs(midpoint-center) <= half_width else default_feed
        moves.append(((x, *target[1:]), feed))
        previous = x
    return moves


def z_row_feed(row, profile, default_feed, fast_axis='X'):
    if profile is None:
        return default_feed
    if fast_axis != 'X':
        raise ValueError('Z 分区行速度仅支持沿 X 扫描')
    center = float(profile['center_z_mm'])
    width = float(profile['slow_half_width_mm'])
    slow = float(profile['slow_feed_mm_min'])
    if not all(math.isfinite(v) for v in (center,width,slow)) or width <= 0 or not 1 <= slow < default_feed:
        raise ValueError('Z 中央慢速区参数无效')
    return slow if abs(row[0]['xyz'][2]-center) <= width else default_feed


class ContinuousEngine(ScanEngine):
    """Experimental host-timed stream; no exact equal-space sampling claim."""
    def run(self, points=None, move=True):
        if not move: raise ValueError('连续模式仅用于整行移动扫描')
        self.config.validate()
        if self.config.plane!='XZ': raise ValueError('连续模式当前仅支持 XZ')
        if any(d.simulation!=self.config.simulation for d in (self.printer,self.sensor)):
            raise ValueError('模拟与实际设备不可混用')
        points=self.config.points() if points is None else points
        for p in points: self.config.check_position(p['xyz'])
        fast_axis=self.connection.get('continuous_fast_axis','X')
        rows=scan_rows(points,fast_axis)
        profile=self.connection.get('x_speed_profile')
        if fast_axis!='X' and profile is not None:
            raise ValueError('Z 行扫描不得套用 X 分区速度')
        z_profile=self.connection.get('z_speed_profile')
        if z_profile is not None and profile is not None:
            raise ValueError('X 与 Z 分区速度不可同时启用')
        row_feeds=[z_row_feed(row,z_profile,self.config.feed,fast_axis) for row in rows]
        traversals=[row_moves(row[0]['xyz'],row[-1]['xyz'],profile,feed) for row,feed in zip(rows,row_feeds)]
        duration=self.connection.get('max_duration_s',1800)
        duration=float(duration)
        if not math.isfinite(duration) or duration<=0: raise ValueError('扫描时限必须为正数秒')
        self.config.check_position(self.printer.position())
        # Create a separate schema; point-and-dwell CSV columns cannot describe
        # a moving sensor's physical sample location honestly.
        import uuid
        folder=Path(self.output)/(datetime.now().strftime('%Y%m%d_%H%M%S_')+
            ('SIM_STREAM_' if self.config.simulation else 'REAL_STREAM_')+uuid.uuid4().hex[:6])
        folder.mkdir(parents=True,exist_ok=False)
        self.session_path=folder
        meta=dict(schema_version=2,acquisition_mode='ROW_CONTINUOUS_HOST_TIMED',
            status='running',created_utc=utc_now(),config=self.config.to_dict(),connection=self.connection,
            planned_rows=len(rows),completed_rows=0,sample_count=0,continuous_fast_axis=fast_axis,
            unit='V',position_source='M114 Count step estimate; no encoder',
            timing_limit='No device sample timestamps. Before/after host reports do not establish physical sample time or exact position.',
            motion_flag_definition='Motion task thread is active; may include queue/command latency, start/end ramps or end-of-line wait. Not measured carriage motion.',
            equal_space_sampling_verified=False,hardware_validation='pending short scan comparison')
        def save_meta():
            temp=folder/'session.json.tmp'
            temp.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
            temp.replace(folder/'session.json')
        save_meta(); self.emit('session',str(folder))
        fields=['sample_id','row','utc_response','request_start_monotonic_s','response_end_monotonic_s',
            'v1_V','v2_V','v3_V','motion_active_at_request','motion_active_at_response',
            'position_before_json','position_after_json','timing_json']
        raw=(folder/'stream_samples.csv').open('w',encoding='utf-8-sig',newline='')
        samples=csv.DictWriter(raw,fieldnames=fields); samples.writeheader(); raw.flush()
        pos=(folder/'position_reports.csv').open('w',encoding='utf-8-sig',newline='')
        positions=csv.writer(pos); positions.writerow(['row','host_monotonic_s','logical_target_json','step_estimate_json','source']); pos.flush()
        latest=None; lock=threading.Lock(); row_id=None
        original=getattr(self.printer,'on_position',None)
        def telemetry(snapshot):
            nonlocal latest
            with lock: latest=dict(snapshot)
            positions.writerow([row_id,snapshot['monotonic'],json.dumps(snapshot['logical']),
                json.dumps(snapshot['step_position']),snapshot['source']]); pos.flush()
            if original: original(snapshot)
        self.printer.on_position=telemetry
        deadline=time.monotonic()+duration
        def checkpoint():
            if self.stop.is_set(): raise Cancelled()
            if time.monotonic()>=deadline:
                self.stop_reason='time_limit'; self.stop.set(); raise Cancelled()
        status,error='complete',''
        worker=None
        try:
            for index,row in enumerate(rows):
                checkpoint()
                while self.pause_requested.is_set():
                    self.emit('stage','已暂停 · 连续扫描行间暂停')
                    self.resume.wait(.1); checkpoint()
                row_id=row[0]['row']
                self.emit('stage',f'连续扫描第 {index+1} / {len(rows)} 行 · 沿{fast_axis}行内不停稳采样')
                start,target=row[0]['xyz'],row[-1]['xyz']
                reposition_feed=min(self.config.feed,float(z_profile['slow_feed_mm_min'])) if z_profile else self.config.feed
                self.printer.move(start,reposition_feed,self.stop)
                checkpoint()
                if math.dist(self.printer.position(),start)>self.config.tolerance:
                    raise RuntimeError('连续扫描行起点位置不符')
                # Only this worker owns the serial connection until it joins.
                errors=[]
                def traverse():
                    try:
                        for destination, feed in traversals[index]:
                            self.printer.move(destination,feed,self.stop)
                    except BaseException as exc: errors.append(exc)
                worker=threading.Thread(target=traverse,name='continuous-serial-owner')
                worker.start()
                try:
                    while worker.is_alive():
                        checkpoint()
                        with lock: before=dict(latest) if latest else None
                        active_start=worker.is_alive()
                        hint=before.get('step_position') if before else None
                        volts,timing=self.sensor.read(hint if hint is not None else start)
                        active_end=worker.is_alive()
                        with lock: after=dict(latest) if latest else None
                        if len(volts)!=3 or not all(math.isfinite(v) for v in volts):
                            raise RuntimeError('三通道连续读数无效')
                        meta['sample_count']+=1
                        samples.writerow(dict(sample_id=meta['sample_count'],row=row_id,utc_response=utc_now(),
                            request_start_monotonic_s=timing['request_start'],response_end_monotonic_s=timing['response_end'],
                            v1_V=volts[0],v2_V=volts[1],v3_V=volts[2],
                            motion_active_at_request=active_start,motion_active_at_response=active_end,
                            position_before_json=json.dumps(before),position_after_json=json.dumps(after),
                            timing_json=json.dumps(timing))); raw.flush()
                        self.emit('sample',dict(time=timing['response_end'],values=volts,volts=volts))
                        # Prevent a simulated or unexpectedly fast SDK busy loop.
                        self.stop.wait(.005)
                finally:
                    # A dispatched line may finish; never close serial while its
                    # owner is reading. Software Stop is not a hardware emergency stop.
                    worker.join(); worker=None
                if errors: raise errors[0]
                checkpoint()
                endpoint=self.printer.position()
                if math.dist(endpoint,target)>self.config.tolerance: raise RuntimeError('连续扫描行终点位置不符')
                self.emit('position',endpoint)
                meta['completed_rows']+=1; save_meta()
                self.emit('continuous_progress',dict(done=index+1,total=len(rows),samples=meta['sample_count']))
        except Cancelled: status='stopped'
        except Exception as exc: status,error='error',str(exc)
        finally:
            if worker is not None: worker.join()
            self.printer.on_position=original
            raw.close(); pos.close()
            meta.update(status=status,error=error,stop_reason=self.stop_reason,ended_utc=utc_now())
            save_meta()
        self.emit('finished',dict(status=status,error=error,path=str(folder),stop_reason=self.stop_reason))
        return status
