"""Scan planning and calibration. No hardware access on import."""
from dataclasses import dataclass, field, asdict
from decimal import Decimal
import math


class Cancelled(Exception):
    pass


def finite(value, name="数值"):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name}必须是有限数")
    return value


def axis_values(start, end, step):
    a, b, s = [Decimal(str(finite(v))) for v in (start, end, step)]
    if s <= 0 or b < a:
        raise ValueError("步长必须大于零，终点不得小于起点")
    count = (b - a) / s
    if count != count.to_integral_value():
        raise ValueError("扫描跨度必须能被步长整除")
    if count > 9999:
        raise ValueError("单轴最多 10000 个位置")
    return [float(a + i*s) for i in range(int(count)+1)]


@dataclass
class Calibration:
    enabled: bool = False
    offsets: list = field(default_factory=lambda: [0., 0., 0.])
    sensitivities: list = field(default_factory=lambda: [1., 1., 1.])
    labels: list = field(default_factory=lambda: ["通道 1", "通道 2", "通道 3"])

    def validate(self):
        if any(len(v) != 3 for v in (self.offsets, self.sensitivities, self.labels)):
            raise ValueError("必须设置三个通道")
        for v in self.offsets: finite(v, "零点")
        for v in self.sensitivities:
            if finite(v, "灵敏度") == 0:
                raise ValueError("灵敏度不能为零；单位为 V/mT，可为负值")

    def convert(self, volts):
        self.validate()
        if len(volts) != 3: raise ValueError("传感器必须返回三个通道")
        v = [finite(x, "电压") for x in volts]
        return [(v[i]-self.offsets[i])/self.sensitivities[i] for i in range(3)] if self.enabled else v

    @property
    def unit(self): return "mT" if self.enabled else "V"


@dataclass
class ScanConfig:
    plane: str = "XY"
    a_start: float = 50
    a_end: float = 90
    a_step: float = 2
    b_start: float = 50
    b_end: float = 70
    b_step: float = 2
    fixed: float = 20
    feed: float = 300
    settle_ms: int = 500
    samples: int = 5
    interval_ms: int = 50
    bounds: dict = field(default_factory=lambda: {"X": [0., 100.], "Y": [0., 100.], "Z": [0., 50.]})
    tolerance: float = .15
    simulation: bool = True
    calibration: Calibration = field(default_factory=Calibration)

    def validate(self):
        if self.plane not in ("XY", "XZ"):
            raise ValueError("请选择 XY 或 XZ 扫描平面")
        for axis in "XYZ":
            lo, hi = self.bounds[axis]
            if finite(lo) >= finite(hi): raise ValueError(f"{axis} 安全下限必须小于上限")
        if not 1 <= finite(self.feed) <= 3000: raise ValueError("速度范围为 1～3000 mm/min")
        if not 0 <= self.settle_ms <= 60000: raise ValueError("稳定时间超出范围")
        if not 1 <= self.samples <= 1000: raise ValueError("每点样本数范围为 1～1000")
        if not 10 <= self.interval_ms <= 60000: raise ValueError("采样间隔至少 10 ms")
        if not 0 < finite(self.tolerance) <= 2: raise ValueError("位置容差范围 (0, 2] mm")
        self.calibration.validate()

    def check_position(self, xyz):
        for axis, v in zip("XYZ", xyz):
            value = finite(v, axis)
            lo, hi = self.bounds[axis]
            if not lo <= value <= hi:
                raise ValueError(f"{axis}={value:g} mm 超出已设置范围 [{lo:g}, {hi:g}]")

    def points(self):
        self.validate()
        aa = axis_values(self.a_start, self.a_end, self.a_step)
        bb = axis_values(self.b_start, self.b_end, self.b_step)
        if len(aa)*len(bb) > 10000: raise ValueError("单次扫描最多 10000 点")
        result = []
        for row, b in enumerate(bb):
            cols = range(len(aa)) if row % 2 == 0 else range(len(aa)-1, -1, -1)
            for col in cols:
                xyz = (aa[col], b, self.fixed) if self.plane == "XY" else (aa[col], self.fixed, b)
                self.check_position(xyz)
                result.append(dict(id=len(result)+1, row=row, col=col, xyz=xyz))
        return result

    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, data):
        data = dict(data)
        data["calibration"] = Calibration(**data.get("calibration", {}))
        return cls(**data)
