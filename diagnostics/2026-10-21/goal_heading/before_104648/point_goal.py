"""Finite, locally executed odometry goal; browser supervision stays separate."""
import json
import math
from pathlib import Path


def load_point_config(path=None):
    path = path or Path(__file__).resolve().parents[1]/"config/web_motion.json"
    value = json.loads(Path(path).read_text())
    bounds = {"supervision_timeout_s": (0.5, 1.0), "position_tolerance_m": (0.005, 0.05),
              "stall_timeout_s": (2.0, 10.0), "startup_grace_s": (0, 5.0),
              "turn_enter_rad": (0.2, 0.6), "turn_exit_rad": (0.05, 0.2),
              "distance_progress_m": (0.0001, 0.005), "angle_progress_rad": (0.001, 0.05),
              "max_timeout_s": (30.0, 180.0)}
    if set(value) != set(bounds):
        raise ValueError("选点配置字段不完整")
    for key, (low, high) in bounds.items():
        v = value[key]
        if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) or not low <= v <= high:
            raise ValueError("选点配置超出范围："+key)
    if value["turn_exit_rad"] >= value["turn_enter_rad"]:
        raise ValueError("选点转向退出角必须小于进入角")
    return value


class PointGoal:
    def __init__(self, odom, target, speed, config, now):
        self.target, self.speed, self.config = dict(target), speed, config
        distance, error = self.measure(odom)
        self.phase = "turn" if abs(error) > config["turn_exit_rad"] else "drive"
        self.distance, self.heading_error = distance, error
        self.started = self.progress_at = now
        self.best = abs(error) if self.phase == "turn" else distance
        self.phase_started = now
        # Include rotation, translation and acceleration/settling allowance.
        self.timeout_s = min(config["max_timeout_s"], max(30.0,
            abs(error)/max(speed.angular, 0.001)+distance/max(speed.linear, 0.001)+20.0))

    def measure(self, odom):
        dx, dy = self.target["x_m"]-odom["x_m"], self.target["y_m"]-odom["y_m"]
        angle = math.atan2(dy, dx)-odom["yaw_rad"]
        return math.hypot(dx, dy), math.atan2(math.sin(angle), math.cos(angle))

    def step(self, odom, now):
        cfg = self.config
        self.distance, self.heading_error = self.measure(odom)
        if self.distance <= cfg["position_tolerance_m"]:
            self.phase = "arrived"
            return 0.0, 0.0, True
        if now-self.started >= self.timeout_s:
            raise ValueError("选点总运行时间达到 "+str(round(self.timeout_s, 1))+" 秒，已取消目标")
        error = self.heading_error
        phase = self.phase
        if phase == "turn" and abs(error) <= cfg["turn_exit_rad"]:
            phase = "drive"
        elif phase == "drive" and abs(error) > cfg["turn_enter_rad"]:
            phase = "turn"
        metric = abs(error) if phase == "turn" else self.distance
        threshold = cfg["angle_progress_rad"] if phase == "turn" else cfg["distance_progress_m"]
        if phase != self.phase:
            self.phase, self.best, self.phase_started, self.progress_at = phase, metric, now, now
        if metric <= self.best-threshold:
            self.best, self.progress_at = metric, now
        grace_end = max(self.started+cfg["startup_grace_s"], self.phase_started)
        if now-max(self.progress_at, grace_end) > cfg["stall_timeout_s"]:
            label = "转向未产生角度进展" if phase == "turn" else "行驶未接近目标"
            raise ValueError("选点"+label+"，已取消目标")
        angular = max(-self.speed.angular, min(self.speed.angular, error*1.5))
        if phase == "turn":
            return 0.0, angular, False
        if abs(error) < 0.03:
            angular = 0.0
        linear = min(self.speed.linear, max(0.01, self.distance*0.8))
        return linear, angular, False
