"""Finite, locally executed odometry goal; browser supervision stays separate."""
import json
import math
from pathlib import Path

MIN_SUPERVISION_TIMEOUT_S = 0.5
MAX_SUPERVISION_TIMEOUT_S = 30.0


def load_point_config(path=None):
    path = path or Path(__file__).resolve().parents[1]/"config/web_motion.json"
    value = json.loads(Path(path).read_text())
    bounds = {"supervision_timeout_s": (MIN_SUPERVISION_TIMEOUT_S, MAX_SUPERVISION_TIMEOUT_S), "max_point_distance_m": (0.05, 5.0), "position_tolerance_m": (0.005, 0.05),
              "heading_tolerance_rad": (0.02, 0.15),
              "final_turn_max_radps": (0.04, 0.4),
              "path_lookahead_m": (0.08, 0.5), "drive_max_radps": (0.04, 0.4),
              "drive_min_turn_radius_m": (0.23, 1.0), "yaw_rate_damping": (0, 2.0),
              "yaw_rate_filter_s": (0.05, 1.0), "turn_settle_rate_radps": (0.01, 0.15),
              "stall_timeout_s": (2.0, 10.0), "startup_grace_s": (0, 5.0),
              "turn_enter_rad": (0.2, 0.6), "turn_exit_rad": (0.015, 0.15),
              "distance_progress_m": (0.0001, 0.005), "angle_progress_rad": (0.001, 0.05),
              "max_timeout_s": (30.0, 3600.0)}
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
        self.final_yaw = self.target.get("yaw_rad")
        self.set_path(odom)
        self.filtered_yaw_rate = odom.get("angular_radps",0.0)
        self.last_step = now
        self.cross_track_m = self.line_heading_error_rad = 0.0
        self.max_cross_track_m = 0.0
        distance, error = self.measure(odom)
        self.final_heading_error = self.final_error(odom)
        self.phase = "turn" if abs(error) > config["turn_exit_rad"] else "drive"
        if self.final_yaw is not None and distance <= config["position_tolerance_m"]:
            self.phase = "final_turn"
        self.distance, self.heading_error = distance, error
        self.started = self.progress_at = now
        self.best = abs(self.final_heading_error) if self.phase == "final_turn" else abs(error) if self.phase == "turn" else distance
        self.phase_started = now
        # Include quantized wheel speed, rotation, translation and settling allowance.
        final_rotation = 0.0
        if self.final_yaw is not None:
            approach_yaw = odom["yaw_rad"] if distance <= config["position_tolerance_m"] else odom["yaw_rad"]+error
            final_rotation = abs(math.atan2(math.sin(self.final_yaw-approach_yaw),math.cos(self.final_yaw-approach_yaw)))
        initial_rotation = 0 if self.phase == "final_turn" else abs(error)
        self.timeout_s = min(config["max_timeout_s"], max(30.0, 1.5*(
            initial_rotation/max(speed.angular,0.001)+
            final_rotation/max(min(speed.angular,config["final_turn_max_radps"]),0.001)+
            distance/max(speed.linear, 0.001))+20.0))

    def final_error(self, odom):
        if self.final_yaw is None:
            return None
        angle = self.final_yaw-odom["yaw_rad"]
        return math.atan2(math.sin(angle),math.cos(angle))

    def set_path(self, odom):
        self.path_start = [odom["x_m"],odom["y_m"]]
        self.path_end = [self.target["x_m"],self.target["y_m"]]
        dx,dy = self.path_end[0]-self.path_start[0],self.path_end[1]-self.path_start[1]
        self.path_length = math.hypot(dx,dy)
        self.line_yaw = math.atan2(dy,dx)
        # Choose once per segment/reacquisition, not on every control tick.
        # With no requested final heading, reversing can avoid a large turn.
        self.drive_sign = (-1 if self.final_yaw is None and self.path_length > 1e-9
                           and math.cos(self.line_yaw-odom["yaw_rad"]) < -1e-9 else 1)

    def travel_yaw(self, odom):
        return odom["yaw_rad"]+(math.pi if self.drive_sign < 0 else 0)

    def path_error(self, odom):
        ux,uy = math.cos(self.line_yaw),math.sin(self.line_yaw)
        dx,dy = odom["x_m"]-self.path_start[0],odom["y_m"]-self.path_start[1]
        along = dx*ux+dy*uy
        self.cross_track_m = ux*dy-uy*dx
        self.max_cross_track_m=max(self.max_cross_track_m,abs(self.cross_track_m))
        angle = self.line_yaw-self.travel_yaw(odom)
        self.line_heading_error_rad = math.atan2(math.sin(angle),math.cos(angle))
        # Extend the line beyond its endpoint so steering gain does not explode
        # as the goal gets close. Position completion still uses the real goal.
        preview = max(0,along+self.config["path_lookahead_m"])
        px,py = self.path_start[0]+preview*ux-odom["x_m"],self.path_start[1]+preview*uy-odom["y_m"]
        angle = math.atan2(py,px)-self.travel_yaw(odom)
        return math.atan2(math.sin(angle),math.cos(angle)),math.hypot(px,py)

    def measure(self, odom):
        dx, dy = self.target["x_m"]-odom["x_m"], self.target["y_m"]-odom["y_m"]
        angle = math.atan2(dy, dx)-self.travel_yaw(odom)
        return math.hypot(dx, dy), math.atan2(math.sin(angle), math.cos(angle))

    def step(self, odom, now):
        cfg = self.config
        dt = max(0,min(.5,now-self.last_step));self.last_step = now
        alpha = dt/(cfg["yaw_rate_filter_s"]+dt)
        self.filtered_yaw_rate += alpha*(odom.get("angular_radps",0.0)-self.filtered_yaw_rate)
        self.distance, self.heading_error = self.measure(odom)
        error,preview_distance = self.path_error(odom)
        ux,uy=math.cos(self.line_yaw),math.sin(self.line_yaw)
        along=(odom["x_m"]-self.path_start[0])*ux+(odom["y_m"]-self.path_start[1])*uy
        if along>self.path_length and self.distance>cfg["position_tolerance_m"] and self.phase!="final_turn":
            self.set_path(odom)
            self.distance,self.heading_error=self.measure(odom)
            error,preview_distance=self.path_error(odom)
            self.phase="turn"
            self.best=abs(error);self.phase_started=self.progress_at=now
        self.final_heading_error = self.final_error(odom)
        position_ok = self.distance <= cfg["position_tolerance_m"]
        heading_ok = self.final_yaw is None or abs(self.final_heading_error) <= cfg["heading_tolerance_rad"]
        if position_ok and heading_ok:
            self.phase = "arrived"
            return 0.0, 0.0, True
        if now-self.started >= self.timeout_s:
            raise ValueError("选点总运行时间达到 "+str(round(self.timeout_s, 1))+" 秒，已取消目标")
        phase = self.phase
        if self.final_yaw is not None and (position_ok or (phase == "final_turn" and
                self.distance <= 2*cfg["position_tolerance_m"] and not heading_ok)):
            phase = "final_turn"
            error = self.final_heading_error
        elif phase == "final_turn":
            # Reacquire position if rotating drifted outside its allowed region.
            self.set_path(odom)
            error,preview_distance = self.path_error(odom)
            phase = "turn" if abs(error) > cfg["turn_exit_rad"] else "drive"
        elif phase == "turn" and abs(error) <= cfg["turn_exit_rad"] and abs(self.filtered_yaw_rate) <= cfg["turn_settle_rate_radps"]:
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
        angular = error*1.2-cfg["yaw_rate_damping"]*self.filtered_yaw_rate
        braking_angle = cfg["heading_tolerance_rad"] if phase == "final_turn" else cfg["turn_exit_rad"]
        braking_rate = math.sqrt(2*self.acceleration["angular_accel_radps2"]*max(0,abs(error)-braking_angle/2))
        limit = min(self.speed.angular,braking_rate)
        angular = max(-limit,min(limit,angular))
        if phase == "final_turn":
            braking = math.sqrt(2*self.acceleration["angular_accel_radps2"]*
                                max(0,abs(error)-cfg["heading_tolerance_rad"]/2))
            angular = math.copysign(min(abs(angular),cfg["final_turn_max_radps"],braking),error)
        if rotating:
            # A mathematical zero velocity would terminate the underlying motion lease.
            if abs(angular)<1e-6:angular=math.copysign(1e-5,error or -self.filtered_yaw_rate or 1)
            return 0.0, angular, False
        braking = math.sqrt(2*self.acceleration["linear_accel_mps2"]*
                            max(0.005,self.distance-cfg["position_tolerance_m"]/2))
        linear = min(self.speed.linear, max(0.01, self.distance*0.8),braking)
        # Curvature uses the direction of travel. Yaw-rate sign is unchanged
        # when reversing; only the commanded longitudinal velocity changes sign.
        angular = 2*linear*math.sin(error)/max(preview_distance,cfg["path_lookahead_m"]/2)
        angular -= cfg["yaw_rate_damping"]*self.filtered_yaw_rate
        limit = min(self.speed.angular,cfg["drive_max_radps"],linear/cfg["drive_min_turn_radius_m"])
        angular = max(-limit,min(limit,angular))
        if abs(self.cross_track_m)<.002 and abs(self.line_heading_error_rad)<.01 and abs(self.filtered_yaw_rate)<.015:
            angular=0.0
        return self.drive_sign*linear, angular, False


class WheelTransitionGuard:
    """Brake both wheels before a turn/drive transition, keeping the lease alive.

    Tiny commands use the *new* wheel signs so the existing per-wheel zero-crossing
    ramp reaches exact zero before either wheel is allowed to accelerate again.
    """
    def __init__(self, geometry, timeout_s=3.0):
        self.geometry,self.timeout_s=geometry,timeout_s
        self.phase=None
        self.active=False
        self.started=0
        self.still=0
        self.signs=None

    def filter(self,v,w,status,phase,now):
        desired=self.geometry.wheel_rpm(v,w)
        signs=tuple(1 if x>1e-8 else -1 if x < -1e-8 else 0 for x in desired)
        targets=status.get("physical_target_rpm") or [0,0]
        speeds=status.get("physical_feedback_rpm") or [0,0]
        group="drive" if phase=="drive" else "rotate"
        changed=self.phase is not None and self.phase!=group
        reversed_wheel=any(a*b < -1e-8 for a,b in zip(targets,desired))
        if not self.active and (changed or reversed_wheel):
            self.active=True;self.started=now;self.still=0
        self.phase=group
        if self.active:
            if now-self.started>self.timeout_s:
                raise ValueError("转向与直行衔接未确认静止，已取消目标")
            if signs!=self.signs:self.still=0
            stationary=max(map(abs,targets))<.01 and max(map(abs,speeds))<=.2
            self.still=self.still+1 if stationary else 0
            self.signs=signs
            if self.still>=2:
                self.active=False
            else:
                scale=1e-5/max(abs(v),abs(w),1e-5)
                return v*scale,w*scale,True
        return v,w,False
