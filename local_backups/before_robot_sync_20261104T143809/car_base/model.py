"""SI-unit differential kinematics and signed encoder odometry."""
from dataclasses import dataclass
import json
import math
from pathlib import Path


def finite(*values):
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise ValueError("参数必须是有限数值")


def angle_wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def count_delta(current, previous):
    return (int(current) - int(previous) + 2**31) % 2**32 - 2**31


@dataclass(frozen=True)
class Geometry:
    track: float
    left_radius: float
    right_radius: float
    counts_per_turn: int
    channels: tuple
    signs: tuple

    @classmethod
    def from_config(cls, cfg):
        g = cfg["geometry"]
        values = [g["track_m"], g["left_diameter_m"], g["right_diameter_m"]]
        finite(*values)
        if min(values) <= 0 or not g.get("mapping_confirmed"):
            raise ValueError("轮距、轮径或两轮通道方向尚未确认")
        channels = (g["left_channel"], g["right_channel"])
        signs = (g["left_forward_sign"], g["right_forward_sign"])
        if set(channels) != {0, 1} or any(s not in (-1, 1) for s in signs):
            raise ValueError("通道必须各用一次，前进符号必须为 ±1")
        counts = g["counts_per_turn"]
        if isinstance(counts, bool) or not isinstance(counts, int) or counts <= 0:
            raise ValueError("编码器每圈计数无效")
        return cls(values[0], values[1]/2, values[2]/2, counts, channels, signs)

    def wheel_rpm(self, v, w):
        finite(v, w)
        return ((v-w*self.track/2)*60/(2*math.pi*self.left_radius),
                (v+w*self.track/2)*60/(2*math.pi*self.right_radius))

    def body_velocity(self, left, right):
        vl, vr = left*2*math.pi*self.left_radius/60, right*2*math.pi*self.right_radius/60
        return (vl+vr)/2, (vr-vl)/self.track

    def to_channels(self, physical):
        result = [0.0, 0.0]
        for index, channel in enumerate(self.channels):
            result[channel] = physical[index]*self.signs[index]
        return result

    def to_physical(self, channels):
        return tuple(channels[ch]*sign for ch, sign in zip(self.channels, self.signs))

    def limited_rpm(self, v, w, limits):
        finite(v, w)
        scale = min(1.0, limits["linear_mps"]/abs(v) if v else 1,
                    limits["angular_radps"]/abs(w) if w else 1)
        rpm = self.wheel_rpm(v*scale, w*scale)
        peak = max(map(abs, rpm))
        scale = min(1.0, limits["wheel_rpm"]/peak if peak else 1)
        return tuple(n*scale for n in rpm)


def load_config(path):
    cfg = json.loads(Path(path).read_text())
    Geometry.from_config(cfg)
    for group in ("limits", "control"):
        for name, value in cfg[group].items():
            finite(value)
            if value <= 0:
                raise ValueError(f"{group}.{name} 必须大于零")
    if (cfg["limits"]["wheel_rpm"] > 40 or cfg["limits"]["linear_mps"] > 0.30 or
            cfg["limits"]["angular_radps"] > 0.80):
        raise ValueError("当前软件调试上限为40 RPM、0.30 m/s、0.80 rad/s")
    if cfg["control"]["hardware_watchdog_ms"] != 500:
        raise ValueError("硬件超时必须为500 ms")
    if not 5 <= cfg["control"]["hz"] <= 20 or not 0.1 <= cfg["control"]["command_timeout_s"] <= 0.4:
        raise ValueError("控制频率须5～20 Hz，指令超时须0.1～0.4秒")
    if not 1 <= cfg["node"] <= 127:
        raise ValueError("控制器地址无效")
    return cfg


class Odometry:
    def __init__(self, geometry, max_encoder_rpm=400):
        self.g = geometry
        self.max_encoder_rpm = max_encoder_rpm
        self.last_counts = None
        self.last_time = None
        self.x = self.y = self.yaw = self.unwrapped_yaw = 0.0
        self.distance_total = 0.0
        self.v = self.w = 0.0
        self.wheel_positions = [0.0, 0.0]

    def update(self, counts, now):
        finite(now)
        if self.last_counts is None:
            self.last_counts, self.last_time = list(counts), now
            return
        dt = now - self.last_time
        if dt <= 0:
            raise ValueError("里程计时间必须单调递增")
        raw_delta = [count_delta(a, b) for a, b in zip(counts, self.last_counts)]
        maximum = self.max_encoder_rpm/60*self.g.counts_per_turn*dt + 64
        if any(abs(n) > maximum for n in raw_delta):
            raise ValueError("编码器跳变或重置，拒绝将其积分成位移")
        delta = self.g.to_physical(raw_delta)
        rotation = [n*2*math.pi/self.g.counts_per_turn for n in delta]
        dl, dr = rotation[0]*self.g.left_radius, rotation[1]*self.g.right_radius
        ds, dtheta = (dl+dr)/2, (dr-dl)/self.g.track
        self.distance_total += abs(ds)
        half = dtheta/2
        chord = ds*(math.sin(half)/half if abs(half) > 1e-9 else 1)
        self.x += chord*math.cos(self.yaw+half)
        self.y += chord*math.sin(self.yaw+half)
        self.unwrapped_yaw += dtheta
        self.yaw = angle_wrap(self.unwrapped_yaw)
        self.v, self.w = ds/dt, dtheta/dt
        self.wheel_positions = [a+b for a, b in zip(self.wheel_positions, rotation)]
        self.last_counts, self.last_time = list(counts), now

    def snapshot(self):
        return {"x_m": self.x, "y_m": self.y, "yaw_rad": self.yaw,
                "distance_total_m": self.distance_total,
                "unwrapped_yaw_rad": self.unwrapped_yaw, "linear_mps": self.v,
                "angular_radps": self.w, "wheel_positions_rad": list(self.wheel_positions)}


def action_velocity(action, speed=0.03, turn_rate=0.1):
    finite(speed, turn_rate)
    if speed < 0 or turn_rate < 0:
        raise ValueError("动作速度幅值须为非负数")
    actions = {"forward": (speed, 0), "backward": (-speed, 0),
               "spin_left": (0, turn_rate), "spin_right": (0, -turn_rate),
               "arc_left": (speed, turn_rate), "arc_right": (speed, -turn_rate),
               "stop": (0, 0)}
    return actions[action]
