"""Device adapters. Constructors never open ports or search Bluetooth."""
import json
import math
import queue
import random
import re
import subprocess
import threading
import time
from pathlib import Path
from core import Cancelled, finite


def parse_position(lines):
    # Count X/Y/Z is step-derived; use only the first logical tuple.
    number = r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))"
    for line in lines:
        first = line.split("Count")[0]
        found = [re.search(axis+r"\s*:\s*"+number, first) for axis in "XYZ"]
        if all(found): return tuple(finite(m.group(1)) for m in found)
    raise RuntimeError("M114 未返回完整的逻辑 XYZ 坐标")


def parse_snapshot(lines):
    logical=parse_position(lines)
    counted=None
    for line in lines:
        if "Count" in line:
            try: counted=parse_position([line.split("Count",1)[1]])
            except RuntimeError: pass
            break
    return {"logical":logical, "step_position":counted, "monotonic":time.monotonic(),
        "source":"M114_COUNT_STEPS_NO_ENCODER" if counted is not None else "M114_LOGICAL_ONLY"}


class SimPrinter:
    simulation = True
    def __init__(self): self.xyz = (50., 50., 20.); self.connected = False; self.on_position=None
    def connect(self): self.connected = True; return "模拟移动台已就绪"
    def position(self): return self.xyz
    def wait_idle(self): pass
    def move(self, xyz, feed, stop):
        # This delay is a visual simulation, not a physical travel-time prediction.
        if stop.wait(.018): raise Cancelled()
        self.xyz = tuple(xyz)
        if self.on_position: self.on_position({"logical":self.xyz,"step_position":self.xyz,"monotonic":time.monotonic(),"source":"SIMULATED"})
    def home(self, axis):
        xyz = list(self.xyz); xyz["XYZ".index(axis)] = 0.; self.xyz = tuple(xyz)
    def close(self): self.connected = False


class SimSensor:
    simulation = True
    def __init__(self): self.rng = random.Random(4201)
    def connect(self): return "三通道模拟信号已就绪"
    def read(self, xyz):
        t0 = time.monotonic()
        x, y, z = xyz
        dip = math.exp(-((x-70)**2/38 + (y-60)**2/22 + (z-20)**2/60))
        vals = [1.2+.09*math.sin(x/7)-.24*dip, 1.1+.06*math.cos(y/6)+.13*dip, 1.5-.48*dip]
        vals = [v+self.rng.gauss(0, .002) for v in vals]
        return vals, {"request_start": t0, "response_end": time.monotonic(), "quality": "SIMULATED"}
    def close(self): pass


class SerialPrinter:
    simulation = False
    def __init__(self, port, baud, log=lambda s: None, serial_factory=None, on_position=None, preserve_reset=False):
        self.port, self.baud, self.log = port, baud, log
        self.serial_factory, self.serial = serial_factory, None
        self.on_position=on_position
        self.preserve_reset=preserve_reset

    def connect(self):
        if not re.fullmatch(r"COM[1-9]\d*", self.port, re.I):
            raise ValueError("请输入移动台串口，例如 COM3")
        factory = self.serial_factory
        if factory is None:
            import serial
            factory = serial.Serial
        if self.preserve_reset and self.serial_factory is None:
            # Set modem control lines before opening, then verify the retained
            # coordinates in the caller: some USB drivers can still reset on open.
            self.serial=factory(port=None,baudrate=self.baud,timeout=.15,write_timeout=2)
            self.serial.dtr=False; self.serial.rts=False
            self.serial.port=self.port; self.serial.open()
        else:
            self.serial = factory(self.port, self.baud, timeout=.15, write_timeout=2)
        # Opening USB serial may reset this board. Never issue motion on connect.
        try:
            boot=[]
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                line=self.serial.readline().decode('ascii',errors='replace').strip()
                if line:
                    boot.append(line); self.log('← '+line)
            faults=[line for line in boot if re.search(r'^Error:|MINTEMP|MAXTEMP|Printer stopped|Printer halted',line,re.I)]
            if faults:
                raise RuntimeError('主板已识别，但固件开机报警，未开放运动：'+' / '.join(faults))
            self.serial.reset_input_buffer()
            firmware = self.command("M115", 5)
            self.command("M119", 5)
            xyz = self.position()
            return f"移动台应答 {xyz}；请重新确认参考坐标。" + " ".join(firmware)[:220]
        except Exception:
            self.close(); raise

    def command(self, command, timeout=5):
        if self.serial is None: raise RuntimeError("移动台未连接")
        self.log("→ " + command)
        self.serial.write((command+"\n").encode("ascii"))
        self.serial.flush()
        end = time.monotonic()+timeout
        lines = []
        while time.monotonic() < end:
            line = self.serial.readline().decode("ascii", errors="replace").strip()
            if not line: continue
            self.log("← "+line)
            lines.append(line)
            if re.search(r"(^|\s)(Error:|!!|Resend:|rs\s)|Unknown command|Printer halted|Printer stopped|kill\(\)", line, re.I):
                raise RuntimeError("固件拒绝命令："+line)
            if re.match(r"^ok(?:\s|$)", line, re.I): return lines
        # A timed-out channel is no longer synchronized. Do not send another move.
        raise TimeoutError(f"{command.split()[0]} 等待应答超时；停止调度并重新连接")

    def snapshot(self):
        data=parse_snapshot(self.command("M114"))
        if self.on_position: self.on_position(data)
        return data
    def position(self): return self.snapshot()["logical"]
    def wait_idle(self): self.command("M400",180)

    def move(self, xyz, feed, stop):
        if stop.is_set(): raise Cancelled()
        before = self.position()
        distance = math.dist(before, xyz)
        self.command("G90")
        if stop.is_set(): raise Cancelled()
        self.command("G1 X%.4f Y%.4f Z%.4f F%.1f" % (*xyz, feed))
        # Poll before M400: that command blocks Marlin's command dispatcher while moving.
        # Count XYZ reflects emitted step pulses, not an encoder or measured carriage position.
        if self.on_position:
            end=time.monotonic()+distance/feed*60+.75
            while time.monotonic()<end and not stop.is_set():
                snapshot=self.snapshot()
                counted=snapshot["step_position"]
                if counted is not None and all(abs(a-b)<=.03 for a,b in zip(counted,xyz)): break
                stop.wait(.15)
        # G1's ok means queued. The separate M400 transaction waits for execution.
        self.command("M400", max(30, distance/feed*60*2+15))
        if self.on_position: self.snapshot()
        if stop.is_set(): raise Cancelled()

    def home(self, axis):
        if axis not in "XYZ" or len(axis) != 1: raise ValueError("无效的回零轴")
        self.command("G28 "+axis, 180)
        self.command("M400", 180)

    def close(self):
        if self.serial is not None: self.serial.close(); self.serial = None


class YixiSensor:
    """x86 SDK subprocess using three COM ports or the three lab Bluetooth sensors."""
    simulation = False
    def __init__(self, ports, sdk_dir, log=lambda s: None):
        self.ports, self.sdk_dir, self.log = ports, sdk_dir, log
        self.process = None
        self.responses = queue.Queue()

    def _request(self, command, timeout=8):
        self.process.stdin.write(json.dumps(command)+"\n"); self.process.stdin.flush()
        try: line = self.responses.get(timeout=timeout)
        except queue.Empty:
            self.close(force=True)
            raise TimeoutError("YXLab 通信库超时，采集已停止；请检查蓝牙与设备占用")
        if not line: raise RuntimeError("YXLab 辅助程序已退出")
        data = json.loads(line)
        if not data.get("ok"): raise RuntimeError(data.get("error", "YXLab 通信失败"))
        return data

    def connect(self):
        ports = [p.strip().upper() for p in self.ports]
        bluetooth = len(ports) == 3 and not any(ports)
        if not bluetooth and (len(ports) != 3 or len(set(ports)) != 3
                              or any(not re.fullmatch(r"COM[1-9]\d*", p) for p in ports)):
            raise ValueError("三个探头 COM 栏全部留空可自动连接蓝牙，手动连接时请填写三个不同的 COM 号")
        numbers = [] if bluetooth else [int(p[3:]) for p in ports]
        dll = Path(self.sdk_dir)/"yxsensor.dll"
        if not dll.is_file(): raise ValueError("YXLab 目录中未找到 yxsensor.dll")
        exe = Path(__file__).parent/"bridge"/"YixiStreamBridge_v2.exe"
        self.process = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
        def pump():
            for line in self.process.stdout: self.responses.put(line)
            self.responses.put("")
        threading.Thread(target=pump, daemon=True).start()
        try:
            self._request({"op": "hello"})
            result = self._request({"op": "connect", "sdk_dir": self.sdk_dir, "ports": numbers,
                                    "bluetooth": bluetooth}, timeout=60 if bluetooth else 25)
            self.device_info=result
            return f"探头已连接 · {result['sampling_hz']} Hz · " + "、".join(result["devices"])
        except Exception:
            self.close(force=True); raise

    def read(self, xyz):
        start = time.monotonic()
        data = self._request({"op": "read"})
        values = [finite(v, "SDK读数") for v in data["values"]]
        if len(values) != 3: raise RuntimeError("SDK 通道数错误")
        if any(abs(value)>5.5 for value in values):
            raise RuntimeError('读数超出已初始化的 5 V 电压量程，未作为有效电压保存；请重新连接探头')
        return values, {"request_start": start, "response_end": time.monotonic(),
            "channel_elapsed_ms": data["channel_elapsed_ms"],
            "discarded_samples": data["discarded_samples"],
            "quality": "STREAM_AFTER_HOST_DRAIN_NO_DEVICE_TIMESTAMP"}

    def close(self, force=False):
        process = self.process
        if process is None: return
        try:
            if not force and process.poll() is None:
                process.stdin.write('{"op":"close"}\n'); process.stdin.flush()
                process.wait(timeout=2)
        except Exception: pass
        finally:
            if process.poll() is None: process.kill(); process.wait(timeout=2)
            for stream in (process.stdin, process.stdout):
                if stream:
                    try: stream.close()
                    except Exception: pass
            self.process = None
