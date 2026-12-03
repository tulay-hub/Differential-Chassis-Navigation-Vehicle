"""One-owner velocity controller with deadman, odometry and feedback-based goals."""
import math
import os
import time
from .model import Geometry, Odometry, angle_wrap, finite


class BaseController:
    def __init__(self, cfg, hardware, allow_motion=False):
        self.cfg, self.hw, self.allow_motion = cfg, hardware, allow_motion
        self.g = Geometry.from_config(cfg)
        self.odom = Odometry(self.g, cfg["limits"]["encoder_plausible_rpm"])
        self.state = "DISABLED"
        self.enabled = False
        self.activation_attempted = False
        self.owner = None
        self.expiry = 0.0
        self.desired = (0.0, 0.0)
        self.commanded = (0.0, 0.0)
        self.goal = None
        self.goal_result = None
        self.feedback = None
        self.feedback_time = None
        self.feedback_stamp_ns = None
        self.manual_resume_allowed = False
        self.manual_turn_braking = False
        self.last_tick = None
        self.stop_started = None
        self.still_samples = 0
        self.reason = "等待指令"
        self.stop_errors = []
        self.motion_profile = None
        self.ramp_reference = (0.0, 0.0)

    def _motion_owner(self, owner, now, ttl, manual_rearm=False):
        if not self.allow_motion:
            raise ValueError("当前为只读观察模式；运动需要以 --allow-motion 启动")
        if self.state in ("FAULT", "ESTOP", "OFFLINE"):
            raise ValueError("故障或急停锁定，先排查并明确复位")
        if self.feedback_time is None or now-self.feedback_time > 0.3:
            raise ValueError("反馈尚未就绪或已经过期")
        if self.state == "STOPPING" and not (manual_rearm and self.manual_resume_allowed and
                not self.stop_errors and self.stop_started is not None and
                now-self.stop_started <= self.cfg["control"]["stop_timeout_s"]):
            raise ValueError("正在验证停车，等待 DISABLED 后再发运动指令")
        if self.owner is not None and self.owner != owner:
            raise ValueError("运动控制权由另一个连接持有，请先停止")
        if not isinstance(owner, str) or not owner or len(owner) > 80:
            raise ValueError("控制来源无效")
        ttl = self.cfg["control"]["command_timeout_s"] if ttl is None else ttl
        finite(ttl)
        if not 0.05 <= ttl <= self.cfg["control"]["command_timeout_s"]:
            raise ValueError("指令存活时间不在允许范围")
        self.owner, self.expiry = owner, now+ttl
        self.stop_started = None
        self.still_samples = 0
        self.manual_resume_allowed = False

    def velocity(self, v, w, owner, now, ttl=None, continuation=False, motion_profile=None, manual_rearm=False):
        if not isinstance(manual_rearm, bool):
            raise ValueError("手动接续标记无效")
        finite(v, w)
        profile = None
        if motion_profile is not None:
            if not isinstance(motion_profile, dict) or set(motion_profile) != {"linear_accel_mps2", "angular_accel_radps2"}:
                raise ValueError("加速度配置字段无效")
            profile = dict(motion_profile)
            linear, angular = profile["linear_accel_mps2"], profile["angular_accel_radps2"]
            finite(linear, angular)
            max_linear = min(self.g.left_radius, self.g.right_radius)*2*math.pi/60*self.cfg["limits"]["wheel_accel_rpmps"]
            if not 0 < linear <= max_linear or not 0 < angular <= 2*max_linear/self.g.track:
                raise ValueError("加速度超过当前已配置的轮加速度上限")
        manual_resume = (manual_rearm and self.manual_resume_allowed and self.owner is None and
                         self.state in ("STOPPING", "DISABLED"))
        if continuation and (self.state != "RUNNING" or self.owner != owner) and not manual_resume:
            raise ValueError("旧运动已经终止，续发指令不能重新起步")
        if v == w == 0:
            self.request_stop(now, "零速指令")
            return
        self._motion_owner(owner, now, ttl, manual_rearm)
        self.manual_turn_braking = manual_rearm
        self.motion_profile = profile
        self.goal = None
        self.goal_result = None
        self.desired = (v, w)
        self.state, self.reason = "RUNNING", "速度控制"

    def heartbeat(self, owner, now):
        if self.owner != owner:
            raise ValueError("此连接不持有运动控制权")
        self.expiry = now+self.cfg["control"]["command_timeout_s"]

    def goal_speed(self, speed, owner, now):
        finite(speed)
        if self.state != "RUNNING" or not self.goal or self.owner != owner:
            raise ValueError("只有当前目标的控制连接可以调整执行速度")
        limit = self.cfg["limits"]["linear_mps" if self.goal["kind"] == "distance" else "angular_radps"]
        if not 0 < speed <= limit:
            raise ValueError("目标速度不在允许范围")
        self.goal["speed"] = speed
        self.heartbeat(owner, now)

    def start_goal(self, kind, value, speed, owner, now):
        finite(value, speed)
        if speed <= 0 or value == 0:
            raise ValueError("目标需非零，速度幅值需大于零")
        if kind == "distance":
            if abs(value) > self.cfg["limits"]["distance_m"]:
                raise ValueError("距离目标超过当前调试上限")
            speed = min(speed, self.cfg["limits"]["linear_mps"])
        elif kind == "angle":
            if abs(value) > self.cfg["limits"]["angle_rad"]:
                raise ValueError("转角目标超过当前调试上限")
            speed = min(speed, self.cfg["limits"]["angular_radps"])
        else:
            raise ValueError("未知位置目标")
        self._motion_owner(owner, now, None)
        self.motion_profile = None
        self.goal = {"kind": kind, "value": value, "speed": speed, "start_time": now,
                     "x": self.odom.x, "y": self.odom.y, "yaw": self.odom.unwrapped_yaw,
                     "last_progress": 0.0, "progress_time": now, "stable": 0,
                     "remaining": value}
        self.goal_result = None
        self.state, self.reason = "RUNNING", "闭环目标执行"

    def _remaining(self, goal):
        if goal["kind"] == "angle":
            progress = self.odom.unwrapped_yaw-goal["yaw"]
        else:
            progress = ((self.odom.x-goal["x"])*math.cos(goal["yaw"]) +
                        (self.odom.y-goal["y"])*math.sin(goal["yaw"]))
        return goal["value"]-progress, progress

    def _goal_velocity(self, now):
        goal = self.goal
        remaining, progress = self._remaining(goal)
        goal["remaining"] = remaining
        tolerance = self.cfg["control"]["angle_tolerance_rad" if goal["kind"] == "angle" else "distance_tolerance_m"]
        threshold = 0.001 if goal["kind"] == "angle" else 0.0001
        if abs(progress-goal["last_progress"]) > threshold:
            goal["last_progress"], goal["progress_time"] = progress, now
        if now-goal["start_time"] > self.cfg["control"]["goal_timeout_s"]:
            raise ValueError("闭环目标执行超时")
        if abs(remaining) <= tolerance:
            goal["stable"] = goal["stable"]+1 if self._stationary() else 0
            if goal["stable"] >= 3:
                self.request_stop(now, "闭环目标到达", goal_candidate=True)
            return (0.0, 0.0)
        goal["stable"] = 0
        if now-goal["progress_time"] > self.cfg["control"]["stall_timeout_s"]:
            raise ValueError("目标执行时编码器无有效进展，疑似堵转或反馈异常")
        # Proportional approach with a braking envelope; wheel ramp is applied later.
        accel = 0.15 if goal["kind"] == "distance" else 0.5
        magnitude = min(goal["speed"], 1.5*abs(remaining), math.sqrt(2*accel*abs(remaining)))
        minimum = (2*math.pi*max(self.g.left_radius, self.g.right_radius)/60
                   if goal["kind"] == "distance" else
                   2*math.pi*max(self.g.left_radius, self.g.right_radius)/60*2/self.g.track)
        magnitude = min(goal["speed"], max(magnitude, minimum))
        output = math.copysign(magnitude, remaining)
        if goal["kind"] == "angle":
            return 0.0, output
        heading_error = angle_wrap(goal["yaw"]-self.odom.unwrapped_yaw)
        return output, max(-0.12, min(0.12, 1.5*heading_error))

    def request_stop(self, now, reason="停止请求", goal_candidate=False, manual_resumable=False):
        self.manual_turn_braking = False
        if not isinstance(manual_resumable, bool):
            raise ValueError("手动停车标记无效")
        self.manual_resume_allowed = bool(not self.goal and
            (manual_resumable or reason == "指令心跳超时"))
        if self.goal and not goal_candidate:
            self.goal_result = {"completed": False, "reason": reason,
                                "remaining": self._remaining(self.goal)[0]}
            self.goal = None
        self.owner = None
        self.motion_profile = None
        self.desired = (0.0, 0.0)
        self.reason = reason
        if self.state in ("FAULT", "ESTOP", "OFFLINE"):
            return
        if self.enabled:
            entering = self.state != "STOPPING"
            self.state = "STOPPING"
            if self.stop_started is None:
                self.stop_started = now
            if entering:
                self.still_samples = 0
        else:
            self.state = "DISABLED"

    def disconnected(self, owner, now):
        if self.owner == owner:
            self.request_stop(now, "控制连接断开")

    def _latch(self, state, reason, force_stop=False):
        self.manual_turn_braking = False
        self.stop_errors = []
        if self.enabled or self.activation_attempted or force_stop:
            try:
                self.stop_errors = self.hw.disable()
            except Exception as error:
                self.stop_errors = [str(error)]
        self.enabled = False
        self.activation_attempted = False
        self.commanded, self.desired = (0.0, 0.0), (0.0, 0.0)
        self.ramp_reference = (0.0, 0.0)
        self.owner = None
        self.motion_profile = None
        if self.goal:
            self.goal_result = {"completed": False, "reason": reason}
            self.goal = None
        self.state, self.reason = state, reason

    def estop(self):
        self._latch("ESTOP", "软件急停锁定，需要明确复位；物理急停独立", force_stop=True)

    def reset(self, now):
        if self.feedback is None or now-self.feedback_time > 0.3 or not self._stationary():
            raise ValueError("复位要求有效且静止的反馈")
        self._check_faults()
        if int(self.feedback["status_hex"], 16) & 0xC1C1:
            raise ValueError("硬件仍处于使能、急停或报警状态")
        self.state, self.reason = "DISABLED", "锁定已复位，等待新的运动指令"
        self.owner = None
        self.stop_started = None
        self.odom.last_counts = [self.feedback["encoder_left_counts"], self.feedback["encoder_right_counts"]]
        self.odom.last_time = self.feedback_time

    def _check_faults(self):
        if any(self.feedback[k] != "0x0000" for k in ("fault_left_hex", "fault_right_hex")):
            raise ValueError("驱动器故障，不自动清故障")
        state = int(self.feedback["status_hex"], 16)
        if any(((state >> shift) & 0xC0) == 0x80 for shift in (0, 8)):
            raise ValueError("驱动器报告急停状态，需现场排查")

    def _stationary(self):
        return max(abs(self.feedback["speed_left_rpm"]), abs(self.feedback["speed_right_rpm"])) <= 0.2

    def _ramp(self, desired, dt):
        # One interpolation factor retains the wheel-speed ratio of the transition.
        previous_rpm = self.ramp_reference
        manual_braking = self.manual_turn_braking and self.motion_profile is not None and self.state == "RUNNING"
        straight = desired[0] * desired[1] > 0 and abs(self.g.body_velocity(*desired)[1]) < 1e-9
        reversing_wheel = any(previous * target < 0 for previous, target in zip(previous_rpm, desired))
        if manual_braking and straight and reversing_wheel:
            # When leaving a spin, brake both wheels before building straight
            # speed. Accelerating the forward wheel early carries yaw into travel.
            desired = (0.0, 0.0)
        else:
            desired = tuple(0.0 if a*b < 0 else b for a, b in zip(previous_rpm, desired))
        if manual_braking:
            _,previous_w=self.g.body_velocity(*previous_rpm)
            target_v,target_w=self.g.body_velocity(*desired)
            if previous_w*target_w<0:
                # Finish braking the previous turn before building the opposite one.
                desired=tuple(self.g.limited_rpm(target_v,0,self.cfg['limits']))
            if (previous_rpm[0]*previous_rpm[1]>0 and desired[0]*desired[1]>0 and
                previous_rpm[0]*desired[0]>0 and abs(desired[0]-desired[1])<1e-9 and
                abs(previous_rpm[0]-previous_rpm[1])>1e-9):
                # Meet at a common wheel speed first: braking the outer wheel
                # must not wait for the inner wheel to reach full straight speed.
                low,high=sorted(map(abs,previous_rpm))
                accel=self.cfg['limits']['wheel_accel_rpmps'];decel=self.cfg['limits']['wheel_decel_rpmps']
                meeting=(decel*low+accel*high)/(accel+decel)
                if abs(desired[0])>=meeting:
                    common=math.copysign(meeting,desired[0]);desired=(common,common)
        allowed = []
        for previous, target in zip(previous_rpm, desired):
            delta = abs(target-previous)
            slowing = abs(target) < abs(previous)
            rate = self.cfg["limits"]["wheel_decel_rpmps" if slowing else "wheel_accel_rpmps"]
            allowed.append(min(1.0, rate*dt/delta) if delta else 1.0)
        alpha = min(allowed)
        if self.motion_profile is not None and self.state == "RUNNING":
            previous_body = self.g.body_velocity(*previous_rpm)
            target_body = self.g.body_velocity(*desired)
            rates = (self.motion_profile["linear_accel_mps2"], self.motion_profile["angular_accel_radps2"])
            for axis,(previous, target, rate) in enumerate(zip(previous_body, target_body, rates)):
                if axis==1 and self.manual_turn_braking and previous*target>=0 and abs(target)<abs(previous):
                    # Wheel accel/decel bounds above still apply. The operator's
                    # turn acceleration must not prolong release back to straight.
                    continue
                delta = abs(target-previous)
                if delta:
                    alpha = min(alpha, rate*dt/delta)
        self.ramp_reference = tuple(a+(b-a)*alpha for a, b in zip(previous_rpm, desired))
        return self.ramp_reference

    def tick(self, now):
        dt = 1/self.cfg["control"]["hz"] if self.last_tick is None else now-self.last_tick
        self.last_tick = now
        try:
            if hasattr(self.hw, "advance"):
                self.hw.advance(now)
            value = self.hw.read()
            self.feedback, self.feedback_time = value, now
            self.odom.update([value["encoder_left_counts"], value["encoder_right_counts"]], now)
            self.feedback_stamp_ns = time.time_ns()
            self._check_faults()
            if self.enabled and not 0 < dt <= 0.4:
                raise ValueError("控制周期超时，禁止继续发送旧速度")
            if self.state in ("FAULT", "ESTOP", "OFFLINE"):
                return
            if self.state == "RUNNING" and now >= self.expiry:
                self.request_stop(now, "指令心跳超时")
            if self.state == "RUNNING":
                desired = self._goal_velocity(now) if self.goal else self.desired
                target = self.g.limited_rpm(*desired, self.cfg["limits"])
                if self.state == "RUNNING" and not self.enabled:
                    self.activation_attempted = True
                    self.hw.enable()
                    self.enabled = True
                    self.activation_attempted = False
                if self.state == "RUNNING":
                    self.commanded = self.hw.set_rpm(self._ramp(target, min(dt, 0.2)))
            if self.state == "STOPPING":
                if now-self.stop_started > self.cfg["control"]["stop_timeout_s"]:
                    raise ValueError("停止确认超时，请使用物理急停")
                if self.enabled:
                    cmd = self._ramp((0.0, 0.0), min(dt, 0.2))
                    self.commanded = self.hw.set_rpm(cmd)
                    if max(map(abs, self.commanded)) < 0.01:
                        self.stop_errors = self.hw.disable()
                        self.enabled = False
                        self.ramp_reference = (0.0, 0.0)
                unlocked = int(value["status_hex"], 16) & 0xC1C1 == 0
                self.still_samples = self.still_samples+1 if not self.enabled and self._stationary() and unlocked else 0
                if self.still_samples >= 3 and self.hw.verify_disabled():
                    if self.goal:
                        remaining = self._remaining(self.goal)[0]
                        tolerance = self.cfg["control"]["angle_tolerance_rad" if self.goal["kind"] == "angle" else "distance_tolerance_m"]
                        self.goal_result = {"completed": abs(remaining) <= tolerance,
                                            "kind": self.goal["kind"], "remaining": remaining,
                                            "reason": "已到达并确认停稳" if abs(remaining) <= tolerance else "停稳后超出容差"}
                        self.goal = None
                    self.state = "DISABLED"
                    self.stop_started = None
            if self.enabled:
                raw = max(abs(value["speed_left_rpm"]), abs(value["speed_right_rpm"]))
                if raw > max(2, self.cfg["limits"]["wheel_rpm"]*1.5):
                    raise ValueError("反馈超速")
        except Exception as error:
            if self.state not in ("FAULT", "OFFLINE"):
                self._latch("FAULT", str(error))
            else:
                self.reason = str(error)

    def snapshot(self, now):
        return {"process_id": os.getpid(), "state": self.state, "reason": self.reason, "enabled": self.enabled,
                "allow_motion": self.allow_motion, "owner": self.owner,
                "manual_resume_allowed": self.state in ("STOPPING", "DISABLED") and self.manual_resume_allowed and not self.stop_errors,
                "configured_limits": dict(self.cfg["limits"]),
                "motion_profile": self.motion_profile,
                "hardware_max_wheel_rpm": getattr(self.hw, "max_rpm", None),
                "feedback_age_s": None if self.feedback_time is None else max(0, now-self.feedback_time),
                "feedback_stamp_ns": self.feedback_stamp_ns,
                "physical_target_rpm": list(self.commanded),
                "physical_feedback_rpm": None if self.feedback is None else list(self.g.to_physical(
                    [self.feedback["speed_left_rpm"], self.feedback["speed_right_rpm"]])),
                "command_remaining_s": max(0, self.expiry-now) if self.owner else 0,
                "channel_target_rpm": self.g.to_channels(self.commanded),
                "feedback": self.feedback, "odometry": self.odom.snapshot(),
                "goal": self.goal, "goal_result": self.goal_result, "stop_errors": self.stop_errors}
