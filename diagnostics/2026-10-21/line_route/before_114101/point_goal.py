"""Finite, locally executed odometry goal; browser supervision stays separate."""
import json
import math
from pathlib import Path


def load_point_config(path=None):
    path = path or Path(__file__).resolve().parents[1]/"config/web_motion.json"
    value = json.loads(Path(path).read_text())
    bounds = {"supervision_timeout_s": (0.5, 1.0), "position_tolerance_m": (0.005, 0.05),
              "heading_tolerance_rad": (0.02, 0.15),
              "final_turn_max_radps": (0.04, 0.4),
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
    def __init__(self, odom, target, speed, config, now, acceleration=None):
        self.target, self.speed, self.config = dict(target), speed, config
        self.acceleration = acceleration or {"linear_accel_mps2":0.12,"angular_accel_radps2":0.4}
        distance, error = self.measure(odom)
        self.final_yaw = self.target.get("yaw_rad")
        self.final_heading_error = self.final_error(odom)
        self.phase = "turn" if abs(error) > config["turn_exit_rad"] else "drive"
        if self.final_yaw is not None and distance <= config["position_tolerance_m"]:
            self.phase = "final_turn"
        self.distance, self.heading_error = distance, error
        self.started = self.progress_at = now
        self.best = abs(self.final_heading_error) if self.phase == "final_turn" else abs(error) if self.phase == "turn" else distance
        self.phase_started = now
        # Include rotation, translation and acceleration/settling allowance.
        final_rotation = 0.0
        if self.final_yaw is not None:
            approach_yaw = odom["yaw_rad"] if distance <= config["position_tolerance_m"] else odom["yaw_rad"]+error
            final_rotation = abs(math.atan2(math.sin(self.final_yaw-approach_yaw),math.cos(self.final_yaw-approach_yaw)))
        initial_rotation = 0 if self.phase == "final_turn" else abs(error)
        self.timeout_s = min(config["max_timeout_s"], max(30.0,
            initial_rotation/max(speed.angular,0.001)+
            final_rotation/max(min(speed.angular,config["final_turn_max_radps"]),0.001)+
            distance/max(speed.linear, 0.001)+20.0))

    def final_error(self, odom):
        if self.final_yaw is None:
            return None
        angle = self.final_yaw-odom["yaw_rad"]
        return math.atan2(math.sin(angle),math.cos(angle))

    def measure(self, odom):
        dx, dy = self.target["x_m"]-odom["x_m"], self.target["y_m"]-odom["y_m"]
        angle = math.atan2(dy, dx)-odom["yaw_rad"]
        return math.hypot(dx, dy), math.atan2(math.sin(angle), math.cos(angle))

    def step(self, odom, now):
        cfg = self.config
        self.distance, self.heading_error = self.measure(odom)
        self.final_heading_error = self.final_error(odom)
        position_ok = self.distance <= cfg["position_tolerance_m"]
        heading_ok = self.final_yaw is None or abs(self.final_heading_error) <= cfg["heading_tolerance_rad"]
        if position_ok and heading_ok:
            self.phase = "arrived"
            return 0.0, 0.0, True
        if now-self.started >= self.timeout_s:
            raise ValueError("选点总运行时间达到 "+str(round(self.timeout_s, 1))+" 秒，已取消目标")
        error = self.heading_error
        phase = self.phase
        if self.final_yaw is not None and (position_ok or (phase == "final_turn" and
                self.distance <= 2*cfg["position_tolerance_m"] and not heading_ok)):
            phase = "final_turn"
            error = self.final_heading_error
        elif phase == "final_turn":
            # Reacquire position if rotating drifted outside its allowed region.
            phase = "turn" if abs(error) > cfg["turn_exit_rad"] else "drive"
        elif phase == "turn" and abs(error) <= cfg["turn_exit_rad"]:
            phase = "drive"
        elif phase == "drive" and abs(error) > cfg["turn_enter_rad"]:
            phase = "turn"
        rotating = phase in ("turn","final_turn")
        metric = abs(error) if rotating else self.distance
        threshold = cfg["angle_progress_rad"] if rotating else cfg["distance_progress_m"]
        if phase != self.phase:
            self.phase, self.best, self.phase_started, self.progress_at = phase, metric, now, now
        if metric <= self.best-threshold:
            self.best, self.progress_at = metric, now
        grace_end = max(self.started+cfg["startup_grace_s"], self.phase_started)
        if now-max(self.progress_at, grace_end) > cfg["stall_timeout_s"]:
            label = "到点朝向调整未产生角度进展" if phase == "final_turn" else "转向未产生角度进展" if phase == "turn" else "行驶未接近目标"
            raise ValueError("选点"+label+"，已取消目标")
        angular = max(-self.speed.angular, min(self.speed.angular, error*1.5))
        if phase == "final_turn":
            braking = math.sqrt(2*self.acceleration["angular_accel_radps2"]*
                                max(0,abs(error)-cfg["heading_tolerance_rad"]/2))
            angular = math.copysign(min(abs(angular),cfg["final_turn_max_radps"],braking),error)
        if rotating:
            return 0.0, angular, False
        if abs(error) < 0.03:
            angular = 0.0
        braking = math.sqrt(2*self.acceleration["linear_accel_mps2"]*
                            max(0.005,self.distance-cfg["position_tolerance_m"]/2))
        linear = min(self.speed.linear, max(0.01, self.distance*0.8),braking)
        return linear, angular, False
