"""Point-and-dwell scheduler and append-only session files."""
import csv
import json
import math
import statistics
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from core import Cancelled


def utc_now(): return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def segment_feed(start, end, profile, default):
    if not profile: return default
    center=float(profile['center_z_mm'])
    half=float(profile['slow_half_width_mm'])
    slow=float(profile['slow_feed_mm_min']); fast=float(profile['fast_feed_mm_min'])
    if half<0 or not all(math.isfinite(v) for v in (center,half,slow,fast)) or not (1<=slow<=3000 and 1<=fast<=3000):
        raise ValueError('分区速度设置无效')
    low,high=sorted((start[2],end[2]))
    return slow if low<=center+half and high>=center-half else fast


class Session:
    def __init__(self, output, config, connection):
        name = datetime.now().strftime("%Y%m%d_%H%M%S_") + ("SIM_" if config.simulation else "REAL_") + uuid.uuid4().hex[:6]
        self.path = Path(output)/name
        self.path.mkdir(parents=True, exist_ok=False)
        self.meta = {"schema_version": 1, "created_utc": utc_now(), "status": "running", "config": config.to_dict(),
            "connection": connection, "mode": "SIMULATED" if config.simulation else "HARDWARE_UNVALIDATED",
            "position_source": "simulated" if config.simulation else "Marlin M114 logical position; NO encoder feedback",
            "synchronization": "move -> M400 -> settle -> M114 -> drain queued sensor samples, then fetch new arrivals",
            "timing_limit": "Host receive times only; device-to-host latency and channel skew remain unverified",
            "point_count": 0, "sample_count": 0}
        self.files = []
        self.raw = self.writer("samples.csv", ["mode", "point_id", "sample_index", "x_mm", "y_mm", "z_mm", "utc_response",
            "request_start_monotonic_s", "response_end_monotonic_s", "v1_V", "v2_V", "v3_V", "timing_json"])
        self.points = self.writer("points.csv", ["mode", "point_id", "row", "col", "x_mm", "y_mm", "z_mm", "utc_completed",
            "move_completed_monotonic_s", "stable_monotonic_s", "sample_count", "v1_mean_V", "v2_mean_V", "v3_mean_V",
            "v1_std_V", "v2_std_V", "v3_std_V", "display1", "display2", "display3", "display_unit", "move_feed_mm_min"])
        self.save_meta()

    def writer(self, name, fields):
        f = (self.path/name).open("w", newline="", encoding="utf-8-sig")
        self.files.append(f)
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader(); f.flush()
        return writer

    def sample(self, point, sample_index, xyz, volts, timing):
        self.raw.writerow(dict(mode=self.meta["mode"], point_id=point["id"], sample_index=sample_index,
            x_mm=xyz[0], y_mm=xyz[1], z_mm=xyz[2], utc_response=utc_now(),
            request_start_monotonic_s=timing["request_start"], response_end_monotonic_s=timing["response_end"],
            v1_V=volts[0], v2_V=volts[1], v3_V=volts[2], timing_json=json.dumps(timing)))
        self.meta["sample_count"] += 1
        self.files[0].flush()

    def point(self, record):
        self.points.writerow(record)
        self.files[1].flush()
        self.meta["point_count"] += 1

    def save_meta(self):
        temporary = self.path/"session.json.tmp"
        temporary.write_text(json.dumps(self.meta, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path/"session.json")

    def finish(self, status, error=""):
        self.meta.update(status=status, error=error, ended_utc=utc_now())
        try: self.save_meta()
        finally:
            for f in self.files: f.close()


class ScanEngine:
    def __init__(self, printer, sensor, config, output, connection, emit=lambda kind, data: None):
        self.printer, self.sensor, self.config = printer, sensor, config
        self.output, self.connection, self.emit = output, connection, emit
        self.stop = threading.Event()
        self.pause_requested = threading.Event()
        self.resume = threading.Event(); self.resume.set()
        self.session = None
        self.stop_reason = None

    def request_pause(self): self.pause_requested.set(); self.resume.clear()
    def request_resume(self): self.pause_requested.clear(); self.resume.set()
    def request_stop(self):
        self.stop_reason='operator'; self.stop.set(); self.resume.set()

    def wait(self, seconds):
        if self.stop.wait(seconds): raise Cancelled()

    def run(self, points=None, move=True):
        # Validate the full path before creating a session or moving any axis.
        points = self.config.points() if points is None else points
        self.config.validate()
        duration=self.connection.get('max_duration_s')
        if duration is not None:
            duration=float(duration)
            if not math.isfinite(duration) or duration<=0: raise ValueError('扫描时限必须是正数秒')
        if any(device.simulation != self.config.simulation for device in (self.printer,self.sensor)):
            raise ValueError("模拟与实际设备不可混用；未执行运动或采集")
        for p in points: self.config.check_position(p["xyz"])
        previous_xyz=self.printer.position()
        self.config.check_position(previous_xyz)
        profile=self.connection.get('z_speed_profile')
        for point in points:
            segment_feed(previous_xyz,point['xyz'],profile,self.config.feed)
            previous_xyz=point['xyz']
        previous_xyz=self.printer.position()
        self.session = Session(self.output, self.config, self.connection)
        deadline=time.monotonic()+duration if duration is not None else None
        self.session.meta['planned_point_count']=len(points)
        self.session.meta['time_limit_policy']='No new point dispatched after max_duration_s; current point may finish'
        self.session.save_meta()
        self.emit("session", str(self.session.path))
        status, error = "complete", ""
        try:
            for point in points:
                if deadline is not None and time.monotonic()>=deadline:
                    self.stop_reason='time_limit'; raise Cancelled()
                if self.stop.is_set(): raise Cancelled()
                if self.pause_requested.is_set():
                    self.emit("stage", "已暂停 · 当前位置保持")
                    while not self.resume.wait(.1):
                        if self.stop.is_set(): raise Cancelled()
                        if deadline is not None and time.monotonic()>=deadline:
                            self.stop_reason='time_limit'; raise Cancelled()
                if self.stop.is_set(): raise Cancelled()
                if deadline is not None and time.monotonic()>=deadline:
                    self.stop_reason='time_limit'; raise Cancelled()
                self.emit("stage", f"移动至第 {point['id']} / {len(points)} 点" if move else "定点采集")
                feed=segment_feed(previous_xyz,point['xyz'],profile,self.config.feed)
                if move: self.printer.move(point["xyz"], feed, self.stop)
                else: self.printer.wait_idle()
                moved = time.monotonic()
                self.emit("stage", "等待探头稳定")
                self.wait(.015 if self.config.simulation else self.config.settle_ms/1000)
                stable = time.monotonic()
                xyz = self.printer.position()
                if any(abs(a-b) > self.config.tolerance for a,b in zip(xyz, point["xyz"])):
                    raise RuntimeError(f"逻辑位置与目标不符：{xyz} / {point['xyz']}；未保存该点均值")
                self.emit("position", xyz)
                samples = []
                self.emit("stage", "采集三个通道")
                for i in range(self.config.samples):
                    if self.stop.is_set(): raise Cancelled()
                    v, timing = self.sensor.read(xyz)
                    display = self.config.calibration.convert(v)
                    if timing["request_start"] < stable:
                        raise RuntimeError("采样请求早于稳定时刻")
                    self.session.sample(point, i+1, xyz, v, timing)
                    samples.append(v)
                    self.emit("sample", {"time": timing["response_end"], "values": display, "volts": v})
                    if i+1 < self.config.samples:
                        self.wait(.006 if self.config.simulation else self.config.interval_ms/1000)
                means = [statistics.fmean(v[j] for v in samples) for j in range(3)]
                std = [statistics.stdev(v[j] for v in samples) if len(samples)>1 else None for j in range(3)]
                converted = self.config.calibration.convert(means)
                record = dict(mode=self.session.meta["mode"], point_id=point["id"], row=point["row"], col=point["col"],
                    x_mm=xyz[0], y_mm=xyz[1], z_mm=xyz[2], utc_completed=utc_now(), move_completed_monotonic_s=moved,
                    stable_monotonic_s=stable, sample_count=len(samples),
                    v1_mean_V=means[0], v2_mean_V=means[1], v3_mean_V=means[2],
                    v1_std_V=std[0], v2_std_V=std[1], v3_std_V=std[2],
                    display1=converted[0], display2=converted[1], display3=converted[2], display_unit=self.config.calibration.unit,
                    move_feed_mm_min=feed)
                self.session.point(record)
                previous_xyz=xyz
                self.emit("point", record)
        except Cancelled:
            status = "stopped"
            try: self.emit("position", self.printer.position())
            except Exception as exc: status, error = "error", str(exc)
        except Exception as exc:
            status, error = "error", str(exc)
        finally:
            self.session.meta['stop_reason']=self.stop_reason
            self.session.finish(status, error)
        self.emit("finished", {"status": status, "error": error, "path": str(self.session.path),"stop_reason":self.stop_reason})
        return status
