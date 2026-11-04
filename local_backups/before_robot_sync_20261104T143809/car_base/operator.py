"""Operator terminal input, atomic speed preferences, and compact telemetry."""
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import select
import sys
import tempfile
import termios
import tty
from .model import finite


@dataclass(frozen=True)
class ManualSpeed:
    linear: float = 0.03
    angular: float = 0.1

    def checked(self, cfg):
        finite(self.linear, self.angular)
        limits = cfg["limits"]
        if not 0 < self.linear <= limits["linear_mps"]:
            raise ValueError(f"线速度需大于0且不超过 {limits['linear_mps']:g} m/s")
        if not 0 < self.angular <= limits["angular_radps"]:
            raise ValueError(f"转向速度需大于0且不超过 {limits['angular_radps']:g} rad/s")
        return self

    def scaled(self, factor, cfg):
        finite(factor)
        if factor <= 0:
            raise ValueError("速度倍率需大于零")
        limits = cfg["limits"]
        ratio = min(factor, limits["linear_mps"]/self.linear, limits["angular_radps"]/self.angular)
        return ManualSpeed(min(limits["linear_mps"], self.linear*ratio),
                           min(limits["angular_radps"], self.angular*ratio)).checked(cfg)

    def action_request(self, name, cfg):
        self.checked(cfg)
        rate = self.angular
        if name.startswith("arc_"):
            rate = min(rate, 1.8*self.linear/cfg["geometry"]["track_m"])
        return {"op": "action", "name": name, "speed": self.linear, "turn_rate": rate}


PRESETS = {"l": ("低速", ManualSpeed(0.02, 0.08)),
           "m": ("中速", ManualSpeed(0.10, 0.30)),
           "h": ("高速", ManualSpeed(0.20, 0.60))}


class SpeedSession:
    def __init__(self, cfg, speed=None, path=None):
        self.cfg, self.path = cfg, Path(path) if path else None
        self.speed = (speed or ManualSpeed()).checked(cfg)
        self.label = "自定义"

    def update(self, speed, label="自定义"):
        self.speed = speed.checked(self.cfg)
        self.label = label

    def key(self, key):
        if key in ("+", "=", "-"):
            self.update(self.speed.scaled(0.8 if key == "-" else 1.25, self.cfg))
        elif key in PRESETS:
            label, speed = PRESETS[key]
            # Profiles are still constrained by a more restrictive installation config.
            limits = self.cfg["limits"]
            self.update(ManualSpeed(min(speed.linear, limits["linear_mps"]),
                                    min(speed.angular, limits["angular_radps"])), label)
        else:
            return False
        return True

    def load(self):
        if self.path and self.path.exists():
            value = json.loads(self.path.read_text())
            if value.get("version") != 1:
                raise ValueError("不支持的速度设置版本")
            self.update(ManualSpeed(value["linear_mps"], value["angular_radps"]))
            # Display strings come from local constants rather than arbitrary saved text.
            for label, speed in PRESETS.values():
                if self.speed == speed:
                    self.label = label

    def save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".speed-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as out:
                json.dump({"version": 1, "linear_mps": self.speed.linear,
                           "angular_radps": self.speed.angular}, out, allow_nan=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def preference_path(target):
    folder = Path(os.environ.get("XDG_STATE_HOME", str(Path.home()/".local/state")))
    identity = hashlib.sha256(target.encode()).hexdigest()[:12]
    return folder/"norco_car"/f"manual_speed_{identity}.json"


class TerminalKeys:
    """cbreak input; SSH/menu calls never fabricate key-release events."""
    def __init__(self, stream=None):
        self.stream = stream or sys.stdin
        self.fd, self.saved = None, None

    def __enter__(self):
        if self.stream.isatty():
            self.fd = self.stream.fileno()
            self.saved = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
        return self

    def __exit__(self, *args):
        if self.saved is not None:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)

    def read(self, timeout=0.04):
        if self.fd is None:
            return ""
        if not select.select([self.fd], [], [], timeout)[0]:
            return ""
        data = os.read(self.fd, 64)
        if not data:
            raise EOFError("操作终端已关闭")
        return data.decode("utf-8", errors="ignore").lower()


def dashboard(status, session=None):
    feedback = status.get("feedback") or {}
    odom = status.get("odometry") or {}
    def number(value, digits=2):
        return "--" if value is None else f"{value:.{digits}f}"
    target = status.get("physical_target_rpm", [None, None])
    actual = status.get("physical_feedback_rpm") or [None, None]
    age = status.get("feedback_age_s")
    stale = age is None or age > 0.3
    lines = [f"状态 {status['state']} | {'已使能' if status.get('enabled') else '未使能'} | "
             f"来源 {status.get('owner') or '无'} | 反馈 {number(age, 3)} s{' [过期]' if stale else ''}",
             f"停车/运行原因：{status.get('reason', '')}",
             f"左右轮 RPM 目标 [{number(target[0])}, {number(target[1])}] "
             f"实际 [{number(actual[0])}, {number(actual[1])}]（物理前进为正）",
             f"车体 v={number(odom.get('linear_mps'), 3)} m/s  "
             f"w={number(odom.get('angular_radps'), 3)} rad/s | "
             f"x={number(odom.get('x_m'), 3)} y={number(odom.get('y_m'), 3)} m "
             f"朝向={number(math.degrees(odom.get('yaw_rad', 0)), 1)}°",
             f"本次累计行驶距离 {number(odom.get('distance_total_m'), 3)} m（编码器计算）",
             f"母线 {number(feedback.get('bus_voltage_V'))} V | "
             f"电流左/右 {number(feedback.get('current_left_A'))}/{number(feedback.get('current_right_A'))} A | "
             f"驱动器温度 {number(feedback.get('driver_temperature_C'), 1)} °C",
             f"电机温度左/右 {number(feedback.get('temperature_left_C'), 1)}/"
             f"{number(feedback.get('temperature_right_C'), 1)} °C",
             f"故障左/右 {feedback.get('fault_left_hex', '--')}/{feedback.get('fault_right_hex', '--')} | "
             f"指令剩余 {number(status.get('command_remaining_s'), 3)} s"]
    if session:
        lines.append(f"设定 {session.label}：{session.speed.linear:g} m/s，{session.speed.angular:g} rad/s")
    if status.get("goal"):
        lines.append(f"目标 {status['goal']['kind']}：剩余 {status['goal']['remaining']:.4f}")
    return "\n".join(lines)
