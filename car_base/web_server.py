"""Local browser control with authenticated sessions and expiring motion leases."""
import argparse
from collections import deque
import copy
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit, parse_qs
from .ipc import Client
from .model import Geometry, action_velocity, finite, load_config
from .operator import ManualSpeed
from .point_goal import (PointGoal, WheelTransitionGuard, load_point_config,
                         MIN_SUPERVISION_TIMEOUT_S, MAX_SUPERVISION_TIMEOUT_S)
from .route_goal import RouteGoal,validate_route,MAX_ROUTE_POINTS,MAX_ROUTE_LOOPS
from .network_status import NetworkInfo, lan_address, DEFAULT_PATH as DEFAULT_NETWORK_CONFIG
from .api_contract import canonical_path, capabilities, health, openapi_document
from .navigation_data import NavigationCache, DEFAULT_CACHE as DEFAULT_NAVIGATION_CACHE
from .map_store import MapStore,MapWorkspaceAPI,MapConflict,DEFAULT_STORE
from .h7_gateway_client import GatewayClient,GatewayUnavailable,GatewayError
from .h7_motion_interlock import MotionInterlock
from .ros_map_import import import_ros_map,list_ros_maps
from .ultrasonic_data import read_snapshot as read_ultrasonic_snapshot
from .navigation_logs import read_navigation_record
from .diagnostic_status import diagnostic_snapshot, router_wifi_snapshot

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT/"web"
DEFAULT_AUTH = Path.home()/".config/norco_car/web_auth.json"
MAX_TIMED_MOTION_S = 10.0
WEB_PRESETS = {"l": ("低速", ManualSpeed(0.05, 0.20)),
               "m": ("中速", ManualSpeed(0.15, 0.40)),
               "h": ("高速", ManualSpeed(0.30, 0.70))}


class ManualLeaseExpired(ValueError):
    """Only fresh held input may request a new lease after this response."""


def point_velocity(odom, target, speed, tolerance):
    """A short odometry-only direct approach; no obstacle avoidance or map localization."""
    dx, dy = target["x_m"]-odom["x_m"], target["y_m"]-odom["y_m"]
    distance = math.hypot(dx, dy)
    if distance <= tolerance:
        return 0.0, 0.0, distance, 0.0
    error = math.atan2(math.sin(math.atan2(dy, dx)-odom["yaw_rad"]),
                       math.cos(math.atan2(dy, dx)-odom["yaw_rad"]))
    angular = max(-speed.angular, min(speed.angular, error*2))
    linear = 0.0 if abs(error) > 0.15 else min(speed.linear, max(0.01, distance*1.2))
    return linear, angular, distance, error


def password_record(password, username="norco"):
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("网页密码至少8个字符")
    salt = secrets.token_hex(16)
    iterations = 240000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()
    return {"username": username, "salt": salt, "iterations": iterations, "hash": digest}


def verify_password(record, username, password):
    if not isinstance(username, str) or not isinstance(password, str) or len(password) > 256:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(record["salt"]),
                                 record["iterations"]).hex()
    return hmac.compare_digest(username, record["username"]) and hmac.compare_digest(digest, record["hash"])


class WebApp:
    def __init__(self, cfg, auth, network_config=DEFAULT_NETWORK_CONFIG, navigation_cache=DEFAULT_NAVIGATION_CACHE,map_store=DEFAULT_STORE,map_export_dir=None):
        self.cfg, self.auth = cfg, auth
        self.point_cfg = load_point_config()
        self.point_results = deque(maxlen=32)
        self.geometry = Geometry.from_config(cfg)
        self.session_lock = threading.RLock()
        self.control_lock = threading.RLock()
        self.observer_lock = threading.Lock()
        self.data_lock = threading.Lock()
        self.sessions, self.attempts = {}, {}
        self.lease = None
        self.manual_recovery_epoch = secrets.randbits(48)
        self.observer = None
        self.latest = {"state": "OFFLINE", "reason": "正在连接底盘", "enabled": False,
                       "feedback_age_s": None, "owner": None}
        self.updated = 0
        self.trail, self.sequence, self.process_id = deque(maxlen=3000), 0, None
        self.stopped = threading.Event()
        self.network = NetworkInfo(network_config)
        self.navigation = NavigationCache(navigation_cache)
        self.maps = MapStore(map_store,export_directory=map_export_dir)
        self.map_api = MapWorkspaceAPI(self.maps,self.navigation)
        self.gateway = GatewayClient()
        self.motion_interlock = MotionInterlock()
        self.gateway_sessions = {}
        self.gateway_cache_lock = threading.Lock()
        self.gateway_cache_value = None
        self.gateway_cache_time = 0.0
        self.listener_manager = None
        self.stream_lock = threading.Lock()
        self.stream_sessions = set()
        self.thread = threading.Thread(target=self.monitor, daemon=True)

    def start(self):
        self.network.start()
        self.thread.start()

    def metadata(self):
        maximum = min(self.geometry.left_radius, self.geometry.right_radius)*2*math.pi/60*self.cfg["limits"]["wheel_accel_rpmps"]
        return {"limits": self.cfg["limits"], "geometry": self.cfg["geometry"],
                "acceleration_limits": {"linear_accel_mps2": math.floor(maximum*1000)/1000,
                                        "angular_accel_radps2": math.floor(maximum*2/self.geometry.track*1000)/1000},
                "presets": {key: {"name": label, "linear_mps": speed.linear,
                                  "angular_radps": speed.angular} for key, (label, speed) in WEB_PRESETS.items()},
                "command_timeout_s": self.cfg["control"]["command_timeout_s"],
                "manual_sequence_supported": True,
                "manual_hold_recovery_supported": True,
                "max_timed_motion_s": MAX_TIMED_MOTION_S,
                "max_point_distance_m": self.point_cfg["max_point_distance_m"],
                "point_timeout_s": self.point_cfg["max_timeout_s"],
                "point_position_tolerance_m": self.point_cfg["position_tolerance_m"],
                "point_heading_tolerance_rad": self.point_cfg["heading_tolerance_rad"],
                "point_final_turn_max_radps": self.point_cfg["final_turn_max_radps"],
                "max_route_points": MAX_ROUTE_POINTS,"max_route_loops": MAX_ROUTE_LOOPS,
                "point_tracker": "fixed_line_pursuit_with_wheel_transition_guard",
                "point_reverse_when_heading_free": True,
                "point_supervision_timeout_s": self.point_cfg["supervision_timeout_s"],
                "point_supervision_timeout_min_s": MIN_SUPERVISION_TIMEOUT_S,
                "point_supervision_timeout_max_s": MAX_SUPERVISION_TIMEOUT_S,
                "map_kind": "wheel_odometry",
                "api_version": "1.0.0", "status_stream": "/api/v1/events"}

    def gateway_status(self):
        now=time.monotonic()
        with self.gateway_cache_lock:
            if self.gateway_cache_value is not None and now-self.gateway_cache_time<.3:
                return copy.deepcopy(self.gateway_cache_value)
            try:value={'available':True,**self.gateway.call('status')}
            except (GatewayUnavailable,GatewayError):
                value={'available':False,'readiness':{'can_send_goal':False,'reasons':['ROS 网关未连接']},'active_map':None}
            self.gateway_cache_value=value;self.gateway_cache_time=time.monotonic()
            return copy.deepcopy(value)

    def invalidate_gateway_status(self):
        with self.gateway_cache_lock:self.gateway_cache_time=0.0

    def check_manual_interlock(self):
        state=self.motion_interlock.read()
        if state.get('mode') in ('nav','pending','invalid'):
            raise ValueError('地图导航正在控制或互锁状态异常，请先停车')
        if state.get('mode')=='stopped':
            try:self.gateway.call('manual_control')
            except GatewayUnavailable:raise ValueError('导航互锁服务未连接，请先恢复网关') from None
            except GatewayError as error:raise ValueError(str(error)) from None

    def gateway_operation(self,identity,op,value):
        with self.control_lock:
            mapping_capture=None;capture_warning=None
            if op in ('goal','task') and self.lease:
                raise ValueError('网页手动控制尚未释放，请先停车')
            if op in ('heartbeat','continue_task') and self.gateway_sessions.get(value.get('job_id'))!=identity:
                raise ValueError('当前网页会话不持有该导航任务')
            if op in ('inputs_start','inputs_stop','modes_stop','mapping_start','mapping_stop','localization_start','navigation_start'):
                if self.lease:raise ValueError('网页手动控制尚未释放，请先停车')
                self.gateway.call('activity')
                self.motion_interlock.stop('开始模式切换')
            if op in ('mapping_stop','modes_stop','localization_start') or (op=='mapping_start' and value.get('reset')):
                state=self.gateway.call('status')
                if state.get('managed_processes',{}).get('mapping') and not state.get('operation_job'):
                    try:mapping_capture=self.map_api.capture_current()
                    except (ValueError,OSError,KeyError) as error:capture_warning=str(error)
            result=self.gateway.call(op,value)
            if mapping_capture:result={**result,'mapping_capture':mapping_capture}
            if capture_warning:result={**result,'capture_warning':capture_warning}
            if op in ('goal','task') and result.get('job_id') and result.get('state') not in ('REJECTED','FAILED'):
                self.gateway_sessions[result['job_id']]=identity
                while len(self.gateway_sessions)>200:self.gateway_sessions.pop(next(iter(self.gateway_sessions)))
            self.invalidate_gateway_status()
            return result

    def login(self, username, password, address):
        now = time.monotonic()
        with self.session_lock:
            attempts = self.attempts.setdefault(address, deque(maxlen=8))
            while attempts and now-attempts[0] > 60:
                attempts.popleft()
            if len(attempts) >= 8:
                raise ValueError("尝试次数过多，请一分钟后重试")
            attempts.append(now)
        if not verify_password(self.auth, username, password):
            raise ValueError("账号或密码错误")
        with self.session_lock:
            self.sessions = {key: value for key, value in self.sessions.items() if now-value["created"] < 14400}
            if len(self.sessions) >= 16:
                raise ValueError("网页会话数量已满")
            identity = secrets.token_urlsafe(32)
            self.sessions[identity] = {"csrf": secrets.token_urlsafe(24), "created": now}
            return identity, self.sessions[identity]["csrf"]

    def session(self, identity):
        with self.session_lock:
            value = self.sessions.get(identity)
            return dict(value) if value and time.monotonic()-value["created"] < 14400 else None

    def logout(self, identity):
        with self.control_lock:
            if self.lease and self.lease["session"] == identity:
                self._release()
            jobs={job for job,session in self.gateway_sessions.items() if session==identity}
            if jobs:
                try:active=self.gateway.call('activity').get('active_job')
                except (GatewayUnavailable,GatewayError):
                    active=next(iter(jobs)) if self.motion_interlock.read().get('mode') in ('nav','pending') else None
                if active in jobs:
                    try:self.operation(identity,'stop',{})
                    except (OSError,RuntimeError,ValueError):pass
                for job in jobs:self.gateway_sessions.pop(job,None)
        with self.session_lock:
            self.sessions.pop(identity, None)

    def read_status(self):
        with self.observer_lock:
            try:
                if self.observer is None:
                    self.observer = Client(self.cfg["socket"])
                return self.observer.call("status")
            except (OSError, RuntimeError, ValueError):
                if self.observer:
                    self.observer.__exit__(None, None, None)
                self.observer = None
                raise

    def remember_status(self, status):
        with self.data_lock:
            self.latest, self.updated = status, time.monotonic()

    def monitor(self):
        while not self.stopped.is_set():
            with self.control_lock:
                try:
                    status = self.read_status()
                    with self.data_lock:
                        if status["process_id"] != self.process_id:
                            self.trail.clear()
                            self.process_id = status["process_id"]
                        odom = status.get("odometry") or {}
                        if odom:
                            point = [self.sequence+1, odom["x_m"], odom["y_m"], odom["yaw_rad"]]
                            previous = self.trail[-1] if self.trail else None
                            if previous is None or math.hypot(point[1]-previous[1], point[2]-previous[2]) > 0.002 or abs(point[3]-previous[3]) > 0.005:
                                self.sequence += 1
                                self.trail.append(point)
                        self.latest, self.updated = status, time.monotonic()
                except Exception as error:
                    self.remember_status({"state": "OFFLINE", "reason": "底盘未连接："+str(error),
                                          "enabled": False, "owner": None, "feedback_age_s": None})
                if self.lease and (time.monotonic() >= self.lease["deadline"] or
                                   (self.lease["motion_deadline"] is not None and
                                    time.monotonic() >= self.lease["motion_deadline"])):
                    reason = (f"选点监督心跳超过{self.lease['supervision_timeout_s']:g}秒，已取消目标"
                              if self.lease["target"] is not None else None)
                    if self.lease["motion_deadline"] is not None and time.monotonic() >= self.lease["motion_deadline"]:
                        reason = "选点总运行超时，已取消目标" if self.lease["target"] is not None else None
                    self._release(reason)
                if self.lease and self.lease["target"] is not None and self.lease["started"]:
                    try:
                        self.tick_point(self.lease, self.latest, time.monotonic())
                    except Exception as error:
                        self._release(str(error))
            self.stopped.wait(0.1)

    def status(self, identity, since=0):
        with self.control_lock:
            with self.data_lock:
                result = copy.deepcopy(self.latest)
                result["web_age_s"] = max(0, time.monotonic()-self.updated)
                reset = bool(since > self.sequence or (self.trail and since and since < self.trail[0][0]-1))
                points = [list(point) for point in self.trail if reset or point[0] > since]
                sequence = self.sequence
            mine = self.lease is not None and self.lease["session"] == identity
            point = self.point_view(self.lease) if mine and self.lease["target"] is not None else self.last_point(identity)
        return {"status": result, "trail": points, "trail_reset": reset,
                "mine": mine, "metadata": self.metadata(), "point": point, "sequence": sequence,
                "server_time_ms":time.time()*1000}

    def point_view(self, lease):
        goal = lease.get("goal")
        return {"lease": lease["id"], "state": "running" if lease["started"] else "pending",
                "phase": goal.phase if goal else "waiting", "distance_m": goal.distance if goal else None,
                "travel_direction": ("reverse" if goal.drive_sign < 0 else "forward") if goal else None,
                "supervision_timeout_s": lease["supervision_timeout_s"],
                "heading_error_rad": goal.final_heading_error if goal else None,
                "target_yaw_rad": goal.target.get("yaw_rad") if goal else lease["target"].get("yaw_rad"),
                "target": dict(goal.target) if goal else dict(lease["target"]),
                "route": goal.route_progress if isinstance(goal,RouteGoal) else None,
                "cross_track_m": goal.cross_track_m if goal else None,
                "max_cross_track_m": goal.max_cross_track_m if goal else None,
                "path_start": goal.path_start if goal else None,
                "path_end": goal.path_end if goal else None,
                "transitioning": bool(lease.get("transition_guard") and lease["transition_guard"].active),
                "remaining_s": max(0, lease["motion_deadline"]-time.monotonic()) if lease["motion_deadline"] else None}

    def last_point(self, identity, lease_id=None):
        for result in reversed(self.point_results):
            if result["session"] == identity and (lease_id is None or result["lease"] == lease_id):
                return {k:v for k,v in result.items() if k not in ("session", "goal_token")}
        return None

    def _release(self, point_reason=None, completed=False):
        lease, self.lease = self.lease, None
        if not lease:
            return
        if lease["target"] is not None and lease["started"]:
            result = {**self.point_view(lease), "session":lease["session"], "goal_token":lease["goal_token"],
                      "state":"completed" if completed else "cancelled",
                      "reason":point_reason or "选点已取消，等待新的明确指令"}
            self.point_results.append(result)
            print(json.dumps({"event":"point_finished", "reason":result["reason"],
                              "state":result["state"], "distance_m":result["distance_m"],
                              "heading_error_rad":result["heading_error_rad"],
                              "max_cross_track_m":result["max_cross_track_m"],
                              "phase":result["phase"], "max_supervision_gap_s":lease.get("max_supervision_gap_s",0)},ensure_ascii=False),flush=True)
        client = lease["client"]
        try:
            status = client.call("status")
            if status.get("owner") == client.owner_id:
                self.remember_status(client.call("stop", manual_resumable=bool(
                    lease.get("manual_sequence") and lease["target"] is None and lease["duration_s"] is None)))
        except (OSError, RuntimeError, ValueError):
            pass
        finally:
            client.__exit__(None, None, None)

    def acquire(self, identity, duration_s=None, target=None, route=None, loops=1, supervision_timeout_s=None, manual_sequence=False, recovery_epoch=None, recover_lease=None):
        with self.control_lock:
            self.check_manual_interlock()
            supervised = target is not None or route is not None
            if recovery_epoch is not None and (not manual_sequence or supervised or duration_s is not None or
                isinstance(recovery_epoch, bool) or not isinstance(recovery_epoch, int) or recovery_epoch != self.manual_recovery_epoch):
                raise ValueError("已收到明确停车或复位，请松开后重新操作")
            if not isinstance(manual_sequence, bool) or (manual_sequence and supervised):
                raise ValueError("有序手动协议仅适用于手动或定时控制")
            if supervision_timeout_s is not None and not supervised:
                raise ValueError("监督超时仅适用于选点或多点任务")
            supervision = self.point_cfg["supervision_timeout_s"] if supervision_timeout_s is None else supervision_timeout_s
            if supervised:
                finite(supervision)
                if not MIN_SUPERVISION_TIMEOUT_S <= supervision <= MAX_SUPERVISION_TIMEOUT_S:
                    raise ValueError(f"选点监督超时需在{MIN_SUPERVISION_TIMEOUT_S:g}至{MAX_SUPERVISION_TIMEOUT_S:g}秒之间")
                supervision = float(supervision)
            if route is not None and (target is not None or duration_s is not None):
                raise ValueError("路线不能与单点目标或定时动作混用")
            if route is None and loops!=1:
                raise ValueError("循环次数仅适用于多点路线")
            if duration_s is not None:
                if isinstance(duration_s, bool) or not isinstance(duration_s, (int, float)):
                    raise ValueError("时长需为0.2至10秒的数字")
                finite(duration_s)
                if not 0.2 <= duration_s <= MAX_TIMED_MOTION_S:
                    raise ValueError("时长需在0.2至10秒之间")
            if target is not None:
                if duration_s is not None or not isinstance(target, dict) or set(target) not in ({"x_m", "y_m"},{"x_m", "y_m", "yaw_rad"}):
                    raise ValueError("选点目标格式无效")
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in target.values()):
                    raise ValueError("目标坐标需为有限数字")
                finite(*target.values())
                if "yaw_rad" in target and abs(target["yaw_rad"]) > math.pi+1e-9:
                    raise ValueError("到点朝向需在-180至180度之间")
            now = time.monotonic()
            if self.lease and now >= self.lease["deadline"]:
                self._release()
            if (self.lease and recovery_epoch is not None and self.lease['session']==identity and
                self.lease.get('manual_hold') and self.lease['id']==recover_lease):
                # Replace only the exact held lease under the control lock.
                # Delayed commands/release requests retain the old ID and fail.
                self._release()
            if self.lease:
                raise ValueError("已有网页正在控制，请先松开并停车")
            status = self.read_status()
            if not status["allow_motion"]:
                raise ValueError("底盘处于只读模式")
            if "motion_profile" not in status:
                raise ValueError("底盘服务版本较旧，请停稳后重新启动服务")
            if status["feedback_age_s"] is None or status["feedback_age_s"] > 0.3:
                raise ValueError("底盘反馈已经过期")
            manual_hold = manual_sequence and not supervised and duration_s is None
            rearm = manual_hold and status.get("manual_resume_allowed", False)
            if status["state"] == "STOPPING" and status["owner"] is None and not rearm:
                return {"waiting": True, "status": status}
            if (status["state"] != "DISABLED" and not (status["state"] == "STOPPING" and rearm)) or status["owner"] is not None:
                raise ValueError("底盘处于"+status["state"]+"或被其他来源控制，请先停车")
            if route is not None:
                route=validate_route(route,loops,status["odometry"],self.point_cfg["max_point_distance_m"],self.point_cfg["position_tolerance_m"])
                target=route[0]
            elif target is not None:
                distance = math.hypot(target["x_m"]-status["odometry"]["x_m"],
                                      target["y_m"]-status["odometry"]["y_m"])
                if distance > self.point_cfg["max_point_distance_m"]:
                    raise ValueError("选点距离不能超过"+str(self.point_cfg["max_point_distance_m"])+"米")
                if distance <= self.point_cfg["position_tolerance_m"]:
                    if "yaw_rad" not in target:
                        raise ValueError("当前位置已在目标位置容差内")
                    angle = target["yaw_rad"]-status["odometry"]["yaw_rad"]
                    if abs(math.atan2(math.sin(angle),math.cos(angle))) <= self.point_cfg["heading_tolerance_rad"]:
                        raise ValueError("当前位置与朝向已满足目标，无需移动")
            client = Client(self.cfg["socket"])
            self.lease = {"id": secrets.token_urlsafe(20), "token": secrets.token_urlsafe(20),
                          "deadline": now+(max(1.5,supervision) if target is not None else 1.5 if manual_sequence else 0.5), "session": identity, "client": client, "started": False,
                          "supervision_timeout_s": supervision if target is not None else None,
                          "duration_s": duration_s, "target": copy.deepcopy(target), "motion_deadline": None,
                          "route":copy.deepcopy(route),"loops":loops,
                          "goal_token":secrets.token_urlsafe(24), "goal":None, "base_started":False,
                          "sequence":-1, "manual_sequence":manual_sequence, "manual_hold":manual_hold,
                          "last_supervision":now, "max_supervision_gap_s":0}
            reply = {"lease": self.lease["id"], "token": self.lease["token"]}
            if manual_sequence:
                reply["manual_sequence"] = True
            if manual_hold:
                reply["recovery_epoch"] = self.manual_recovery_epoch
            if target is not None:
                reply["goal_token"] = self.lease["goal_token"]
                reply["supervision_timeout_s"] = supervision
            return reply

    def point_request(self, identity, request, start=False):
        with self.control_lock:
            lease = self.lease
            if not lease or lease["session"] != identity or lease["id"] != request.get("lease"):
                for result in reversed(self.point_results):
                    if (result["session"] == identity and result["lease"] == request.get("lease") and
                        hmac.compare_digest(result["goal_token"],str(request.get("goal_token","")))):
                        return {"point":self.last_point(identity,result["lease"])}
                raise ValueError("选点许可已失效，请重新选点")
            if lease["target"] is None or not hmac.compare_digest(lease["goal_token"],str(request.get("goal_token",""))):
                raise ValueError("选点监督凭证无效")
            now = time.monotonic()
            if now >= lease["deadline"]:
                self._release(f"选点监督心跳超过{lease['supervision_timeout_s']:g}秒，已取消目标")
                result = self.last_point(identity,lease["id"])
                if result is None:
                    raise ValueError("选点启动许可已过期，请重新选点")
                return {"point":result}
            sequence = request.get("sequence")
            if isinstance(sequence,bool) or not isinstance(sequence,int) or not 0 <= sequence <= 2**31:
                raise ValueError("选点监督序号无效")
            if start and not lease["started"]:
                speed = ManualSpeed(request["linear_mps"],request["angular_radps"]).checked(self.cfg)
                profile = {k:request[k] for k in ("linear_accel_mps2","angular_accel_radps2")}
                for key,maximum in self.metadata()["acceleration_limits"].items():
                    finite(profile[key])
                    if not 0 < profile[key] <= maximum:
                        raise ValueError("选点加速度超出允许范围")
                current = self.read_status()
                if current["state"] != "DISABLED" or current["owner"] is not None:
                    raise ValueError("底盘状态已改变，请停稳后重新选点")
                goal = (RouteGoal(current["odometry"],lease["route"],lease["loops"],speed,self.point_cfg,now,profile)
                        if lease["route"] is not None else PointGoal(current["odometry"],lease["target"],speed,self.point_cfg,now,profile))
                if (goal.phase == "turn" or goal.final_yaw is not None or lease["route"] is not None) and all(round(v)==0 for v in self.geometry.limited_rpm(0,speed.angular,self.cfg["limits"])):
                    raise ValueError("所设转向速度低于轮速分辨率，请提高转向速度后重新选点")
                lease.update(goal=goal,profile=profile,started=True,motion_deadline=now+goal.timeout_s if goal.timeout_s is not None else None,
                             transition_guard=WheelTransitionGuard(self.geometry,self.cfg["control"]["stop_timeout_s"]))
                print(json.dumps({"event":"point_started","distance_m":goal.distance,
                                  "timeout_s":goal.timeout_s,"supervision_timeout_s":lease["supervision_timeout_s"]}),flush=True)
            elif not lease["started"]:
                raise ValueError("选点尚未启动")
            if sequence > lease["sequence"]:
                lease["max_supervision_gap_s"] = max(lease["max_supervision_gap_s"],now-lease["last_supervision"])
                lease["last_supervision"],lease["sequence"] = now,sequence
                lease["deadline"] = now+lease["supervision_timeout_s"]
            with self.data_lock:
                status = copy.deepcopy(self.latest)
                status["web_age_s"] = max(0,time.monotonic()-self.updated)
            return {"point":self.point_view(lease),"status":status,"sequence":lease["sequence"]}

    def tick_point(self, lease, current, now):
        if current.get("feedback_age_s") is None or current["feedback_age_s"] > 0.3:
            raise ValueError("主控板里程计反馈已过期，已取消选点")
        if lease["base_started"]:
            if current["state"] != "RUNNING" or current["owner"] != lease["client"].owner_id:
                raise ValueError("底盘运动已停止或控制权改变，选点已取消")
        elif current["state"] != "DISABLED" or current["owner"] is not None:
            raise ValueError("底盘未就绪，选点已取消")
        v,w,completed = lease["goal"].step(current["odometry"],now)
        if completed:
            reason = ("路线已完成，正在确认停稳" if lease["route"] is not None else
                      "已达到目标位置和朝向容差，正在确认停稳" if lease["goal"].final_yaw is not None else "已进入目标位置容差范围，正在确认停稳")
            self._release(reason,completed=True)
            return
        v,w,guarding=lease["transition_guard"].filter(v,w,current,lease["goal"].phase,now)
        status = lease["client"].call("velocity",v=v,w=w,motion_profile=None if guarding else lease["profile"],
                                       continuation=lease["base_started"])
        lease["base_started"] = True
        self.remember_status(status)

    def command(self, identity, request):
        with self.control_lock:
            lease = self.lease
            if not lease or lease["session"] != identity or request.get("lease") != lease["id"]:
                raise ManualLeaseExpired("控制许可已失效，持续按住可重新接管")
            if lease["target"] is not None:
                self._release("网页脚本版本不一致，请强制刷新后重新选点")
                raise ValueError("选点协议已更新，请强制刷新网页后重新选点")
            if (time.monotonic() >= lease["deadline"] or
                (lease["motion_deadline"] is not None and time.monotonic() >= lease["motion_deadline"])):
                self._release()
                raise ManualLeaseExpired("控制消息已过期，旧指令不能恢复运动")
            if not hmac.compare_digest(str(request.get("token", "")), lease["token"]):
                self._release()
                raise ValueError("控制消息已过期或令牌无效，旧指令不能恢复运动")
            sequenced = lease.get("manual_sequence", False)
            sequence = request.get("sequence") if sequenced else None
            if sequenced:
                if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
                    self._release()
                    raise ValueError("手动指令序号必须是非负整数")
                if sequence <= lease["sequence"]:
                    return {"accepted":False, "sequence":sequence}
            else:
                # Legacy clients use a one-time challenge per command.
                lease["token"] = secrets.token_urlsafe(20)
            try:
                speed = ManualSpeed(request["linear_mps"], request["angular_radps"]).checked(self.cfg)
                action = request["action"]
                if action not in ("forward", "backward", "spin_left", "spin_right", "arc_left", "arc_right"):
                    raise ValueError("未知网页动作")
                planned = speed.action_request(action, self.cfg)
                v, w = action_velocity(action, planned["speed"], planned["turn_rate"])
                profile = {"linear_accel_mps2": request["linear_accel_mps2"],
                           "angular_accel_radps2": request["angular_accel_radps2"]}
                if not lease["started"]:
                    limit = self.cfg["control"]["goal_timeout_s"] if lease["target"] is not None else lease["duration_s"]
                    if limit is not None:
                        lease["motion_deadline"] = time.monotonic()+limit
                status = lease["client"].call("velocity", v=v, w=w, motion_profile=profile,
                                              continuation=lease["started"], manual_rearm=lease.get("manual_hold", False))
                self.remember_status(status)
                lease["started"] = True
                if sequenced:
                    lease["sequence"] = sequence
                lease["deadline"] = time.monotonic()+0.25
                reply = {"token": lease["token"], "status": status}
                if sequenced:
                    reply.update(accepted=True, sequence=sequence)
                return reply
            except Exception:
                self._release()
                raise

    def operation(self, identity, op, request):
        if op in ("point_start","point_heartbeat"):
            return self.point_request(identity,request,start=op=="point_start")
        if op == "acquire":
            return self.acquire(identity,request.get("duration_s"),request.get("target"),request.get("route"),
                                request.get("loops",1),request.get("supervision_timeout_s"),request.get("manual_sequence",False),request.get("recovery_epoch"),request.get('recover_lease'))
        if op == "command":
            return self.command(identity, request)
        with self.control_lock:
            if op == "release":
                if self.lease and self.lease["session"] == identity and request.get("lease") == self.lease["id"]:
                    self._release()
                return {}
            if op not in ("stop", "estop", "reset"):
                raise ValueError("未知操作")
            self.manual_recovery_epoch += 1
            if op in ('stop','estop') and self.motion_interlock.read().get('mode')!='legacy':
                try:self.motion_interlock.stop('网页停车请求' if op=='stop' else '网页软件急停')
                except (OSError,RuntimeError):pass
            self._release()
            with self.observer_lock:
                if self.observer is None:
                    self.observer = Client(self.cfg["socket"])
                status = self.observer.call(op)
                self.remember_status(status)
                reply={"status": status}
                if op in ('stop','estop') and self.motion_interlock.read().get('mode')!='legacy':
                    try:self.gateway.call('cancel');reply['navigation_cancel_requested']=True
                    except (GatewayUnavailable,GatewayError):reply['navigation_cancel_requested']=False
                    self.invalidate_gateway_status()
                return reply

    def close(self):
        self.stopped.set()
        self.network.close()
        self.thread.join(timeout=3)
        with self.control_lock:
            self._release()
        with self.observer_lock:
            if self.observer:
                self.observer.__exit__(None, None, None)


class Handler(BaseHTTPRequestHandler):
    server_version = "NorcoCar"
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(3)
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, fmt, *args):
        # Do not log login bodies, cookies or command tokens.
        pass

    @property
    def app(self):
        return self.server.app

    def identity(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            return cookie["car_session"].value if "car_session" in cookie else ""
        except Exception:
            return ""

    def send(self, status, value, content_type="application/json; charset=utf-8", cookie=None):
        body = json.dumps(value, ensure_ascii=False, allow_nan=False,separators=(',',':')).encode() if isinstance(value, dict) else value
        self.send_response(status)
        if status >= 400:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def network_open(self):
        manager = self.app.listener_manager
        if manager and hasattr(manager,'is_listening') and not manager.is_listening(self.server.server_address[0]):
            self.send(503, {'error':'此网络入口已关闭，请使用保留入口登录'})
            return False
        return True

    def stream_status(self, identity, since):
        # One stream per session and four across all listeners, leaving request
        # slots available for commands even when several clients are watching.
        with self.app.stream_lock:
            if identity in self.app.stream_sessions or len(self.app.stream_sessions)>=4:
                return self.send(429, {'error':'状态推送连接已满，请使用状态查询接口'})
            self.app.stream_sessions.add(identity)
        self.close_connection = True
        try:
            self.connection.settimeout(1.5)
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('X-Accel-Buffering','no')
            self.send_header('Connection','close')
            self.end_headers()
            self.wfile.write(b'retry: 2000\n\n');self.wfile.flush()
            while not self.app.stopped.is_set() and self.app.session(identity):
                manager=self.app.listener_manager
                if manager and hasattr(manager,'is_listening') and not manager.is_listening(self.server.server_address[0]):break
                value=self.app.status(identity,since)
                since=value['sequence']
                value.pop('metadata',None)
                value['sent_at_ms']=time.time()*1000
                payload=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
                self.wfile.write(b'event: status\ndata: '+payload+b'\n\n');self.wfile.flush()
                self.app.stopped.wait(.1)
        except (OSError,ValueError):
            pass
        finally:
            with self.app.stream_lock:self.app.stream_sessions.discard(identity)

    def do_GET(self):
        try:
            if not self.network_open():return
            path = urlsplit(self.path)
            route = canonical_path(path.path)
            files = {"/": ("index.html", "text/html; charset=utf-8"),
                     "/login_field.js": ("login_field.js", "text/javascript; charset=utf-8"),
                     "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                     "/telemetry.js": ("telemetry.js", "text/javascript; charset=utf-8"),
                     "/console.js": ("console.js", "text/javascript; charset=utf-8"),
                     "/api_guide.js": ("api_guide.js", "text/javascript; charset=utf-8"),
                     "/diagnostics.js": ("diagnostics.js", "text/javascript; charset=utf-8"),
                     "/ultrasonic.js": ("ultrasonic.js", "text/javascript; charset=utf-8"),
                     "/navigation.js": ("navigation.js", "text/javascript; charset=utf-8"),
                     "/map_manager.js": ("map_manager.js", "text/javascript; charset=utf-8"),
                     "/h7_gateway_ui.js": ("h7_gateway_ui.js", "text/javascript; charset=utf-8"),
                     "/task_log.js": ("task_log.js", "text/javascript; charset=utf-8"),
                     "/style.css": ("style.css", "text/css; charset=utf-8")}
            if path.path in files:
                name, mime = files[path.path]
                return self.send(200, (STATIC/name).read_bytes(), mime)
            identity = self.identity()
            session = self.app.session(identity)
            if not session:
                return self.send(401, {"error": "请先登录"})
            if route == "/api/session":
                return self.send(200, {"csrf": session["csrf"], "metadata": self.app.metadata(), "server_time_ms":time.time()*1000})
            if route == '/api/v1/capabilities':
                return self.send(200, capabilities(self.app.metadata(),self.app.gateway_status().get('available',False)))
            if route == '/api/v1/health':
                value=health(self.app.status(identity,self.app.sequence))
                value['navigation']['live']=self.app.navigation.snapshot(self.app.cfg['geometry'].get('geometry_ground_calibrated'))
                return self.send(200,value)
            if route == '/api/v1/ultrasonic':
                return self.send(200,read_ultrasonic_snapshot())
            if route == '/api/v1/diagnostics/status':
                gateway = self.app.gateway_status()
                job = None
                if gateway.get('active_job'):
                    try:
                        job = self.app.gateway.call('job', {'job_id': gateway['active_job']})
                    except (GatewayUnavailable, GatewayError):
                        job = None
                return self.send(200, diagnostic_snapshot(
                    self.app.navigation.folder, self.app.status(identity, self.app.sequence), gateway, job))
            if route == '/api/v1/network/router-wifi':
                return self.send(200, router_wifi_snapshot())
            if route=='/api/v1/navigation/readiness':
                return self.send(200,self.app.gateway_status())
            if route=='/api/v1/mapping/status':
                nav=self.app.navigation.snapshot();gateway=self.app.gateway_status()
                return self.send(200,{'running':bool(nav.get('mapping',{}).get('running')),'data_ready':nav['data_ready'],
                                      'reasons':nav['reasons'],'managed_start':bool(gateway.get('available')),
                                      'managed':bool(gateway.get('managed_processes',{}).get('mapping'))})
            if route=='/api/v1/maps/importable':
                return self.send(200,{'maps':list_ros_maps(self.app.maps.export_directory)})
            run_match=re.fullmatch(r'/api/v1/navigation/runs/(job-[a-f0-9]{32})',route)
            if route in ('/api/v1/navigation/runs','/api/v1/navigation/log') or run_match:
                try:
                    if run_match:return self.send(200,read_navigation_record(self.app.gateway,'run_detail',{'job_id':run_match.group(1)}))
                    if route.endswith('/log'):return self.send(200,read_navigation_record(self.app.gateway,'navigation_log',{}))
                    query=parse_qs(path.query);raw=query.get('limit',['20'])[0]
                    if not raw.isdigit():raise ValueError('记录条数无效')
                    return self.send(200,read_navigation_record(self.app.gateway,'run_history',{'limit':int(raw),'cursor':query.get('cursor',[None])[0],'map_id':query.get('map_id',[None])[0]}))
                except GatewayUnavailable as error:return self.send(503,{'error':str(error)})
                except (GatewayError,ValueError) as error:return self.send(400,{'error':str(error)})
            job_match=re.fullmatch(r'/api/v1/(?:jobs|navigation/goals)/(job-[a-f0-9]{32})',route)
            if job_match:
                try:return self.send(200,self.app.gateway.call('job',{'job_id':job_match.group(1)}))
                except GatewayUnavailable:return self.send(503,{'error':'ROS 网关未连接'})
                except GatewayError as error:return self.send(400,{'error':str(error)})
            if route in ('/api/v1/navigation/status','/api/v1/navigation/pose','/api/v1/maps/current','/api/v1/maps/current/image'):
                include_points=parse_qs(path.query).get('scan_points')!=['0']
                value=self.app.navigation.snapshot(self.app.cfg['geometry'].get('geometry_ground_calibrated'),include_scan_points=include_points)
                if route=='/api/v1/navigation/status':
                    gateway=self.app.gateway_status();ready=gateway.get('readiness',{})
                    value['gateway']=gateway
                    value['navigation_ready']=bool(ready.get('can_send_goal'))
                    value['execution_enabled']=bool(gateway.get('available'))
                    value['reasons']=[reason for reason in value['reasons'] if reason!='本版仅开放真实地图只读查看；导航执行尚未接入']+ready.get('reasons',[])
                    for row in value['checks']:
                        if row.get('id')=='execution':
                            row.update(ok=value['navigation_ready'],reason='；'.join(ready.get('reasons',[])))
                    return self.send(200,value)
                if route=='/api/v1/navigation/pose':
                    return self.send(200,{'pose':value['pose'],'frame_id':'map','available':value['pose'] is not None,'reasons':value['reasons']})
                if route=='/api/v1/maps/current':
                    return self.send(200,{'map':value['map'],'available':value['map'] is not None,'bridge_fresh':value['available']})
                version=parse_qs(path.query).get('version',[None])[0]
                if not version and value['map']:version=value['map']['version']
                if not version:return self.send(503,{'error':'尚未收到真实地图'})
                try:return self.send(200,self.app.navigation.image(version),'image/png')
                except FileNotFoundError:return self.send(404,{'error':'地图版本已更新，请重新读取地图信息'})
            if route == '/api/v1/openapi.json':
                return self.send(200, openapi_document())
            workspace=self.app.map_api.read(route,parse_qs(path.query))
            if workspace:return self.send(*workspace)
            if route == '/api/v1/events':
                since=max(0,int(parse_qs(path.query).get('since',['0'])[0]))
                return self.stream_status(identity,since)
            if route == "/api/network":
                if parse_qs(path.query).get("refresh") == ["1"]:
                    self.app.network.wake.set()
                value = self.app.network.snapshot(self.client_address[0])
                manager = self.app.listener_manager
                value['access'] = manager.snapshot() if manager else {
                    'configurable':False,'required_addresses':[self.server.server_address[0]],
                    'listening_addresses':[self.server.server_address[0]],'port':self.server.server_address[1]}
                value['access']['enabled_interface_macs'] = self.app.network.config().get('enabled_interface_macs',[])
                value['access']['enabled_addresses'] = self.app.network.config().get('enabled_addresses',[])
                value['access']['current_address'] = self.server.server_address[0]
                return self.send(200, value)
            if route == "/api/status":
                since = int(parse_qs(path.query).get("since", ["0"])[0])
                return self.send(200, self.app.status(identity, max(0, since)))
            return self.send(404, {"error": "地址不存在"})
        except (ValueError, KeyError, TypeError):
            self.send(400, {"error": "请求格式错误"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.send(503, {"error": "状态服务暂时不可用"})

    def do_POST(self):
        try:
            if not self.network_open():return
            origin = self.headers.get("Origin")
            if origin and origin != "http://"+self.headers.get("Host", ""):
                return self.send(403, {"error": "拒绝跨站请求"})
            if self.headers.get_content_type() != "application/json":
                return self.send(415, {"error": "需要JSON请求"})
            path = canonical_path(urlsplit(self.path).path)
            size = int(self.headers.get("Content-Length", "0"))
            limit = 32768 if re.fullmatch(r'/api/v1/maps/[a-f0-9]{32}/edits', path) else 8192
            if not 0 < size <= limit:
                return self.send(400, {"error": "请求长度无效"})
            value = json.loads(self.rfile.read(size))
            if not isinstance(value, dict):
                raise ValueError("需要JSON对象")
            identity = self.identity()
            if path == "/api/login":
                fresh, csrf = self.app.login(value.get("username"), value.get("password"), self.client_address[0])
                if identity:
                    self.app.logout(identity)
                return self.send(200, {"csrf": csrf, "metadata": self.app.metadata(), "server_time_ms":time.time()*1000},
                                 cookie="car_session="+fresh+"; HttpOnly; SameSite=Strict; Path=/; Max-Age=14400")
            session = self.app.session(identity)
            if not session:
                return self.send(401, {"error": "请重新登录"})
            if not hmac.compare_digest(str(value.pop("csrf", "")), session["csrf"]):
                return self.send(403, {"error": "请求令牌无效"})
            if path == "/api/logout":
                self.app.logout(identity)
                return self.send(200, {}, cookie="car_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
            gateway_routes={
                '/api/v1/inputs/start':'inputs_start','/api/v1/inputs/stop':'inputs_stop','/api/v1/platform/idle':'modes_stop',
                '/api/v1/mapping/start':'mapping_start','/api/v1/mapping/stop':'mapping_stop',
                '/api/v1/localization/start':'localization_start','/api/v1/localization/initial-pose':'initial_pose',
                '/api/v1/localization/global':'global_localization','/api/v1/localization/nomotion-update':'nomotion_update',
                '/api/v1/localization/confirm':'confirm_localization','/api/v1/navigation/start':'navigation_start',
                '/api/v1/navigation/preview':'preview','/api/v1/navigation/goals':'goal',
                '/api/v1/navigation/tasks':'task'}
            continue_match=re.fullmatch(r'/api/v1/navigation/tasks/(job-[a-f0-9]{32})/continue',path)
            if continue_match:
                try:return self.send(200,self.app.gateway_operation(identity,'continue_task',{'job_id':continue_match.group(1),'wait_token':value.get('wait_token')}))
                except GatewayUnavailable:return self.send(503,{'error':'ROS 网关未连接'})
                except (GatewayError,ValueError) as error:return self.send(409,{'error':str(error)})
            match=re.fullmatch(r'/api/v1/navigation/goals/(job-[a-f0-9]{32})/(cancel|heartbeat)',path)
            if match:
                if match.group(2)=='cancel':
                    return self.send(200,self.app.operation(identity,'stop',{}))
                try:return self.send(200,self.app.gateway_operation(identity,'heartbeat',{'job_id':match.group(1)}))
                except GatewayUnavailable:return self.send(503,{'error':'ROS 网关未连接'})
            if path in gateway_routes:
                try:
                    result=self.app.gateway_operation(identity,gateway_routes[path],value)
                    return self.send(202 if result.get('job_id') and result.get('state') not in ('REJECTED','FAILED') else 200,result)
                except GatewayUnavailable:return self.send(503,{'error':'ROS 网关未连接，请检查网关服务'})
                except GatewayError as error:return self.send(409 if error.code=='CONFLICT' else 400,{'error':str(error)})
            if path=='/api/v1/maps/import':
                try:return self.send(200,{'map':import_ros_map(self.app.maps,value.get('filename'),value.get('name'),value.get('request_id'))})
                except (OSError,UnicodeError):return self.send(400,{'error':'ROS 地图文件不可读取或格式无效'})
            if path=='/api/v1/mapping/capture' or path=='/api/v1/maps' or path.startswith('/api/v1/maps/') or path in ('/api/v1/waypoints','/api/v1/tasks') or path.startswith(('/api/v1/waypoints/','/api/v1/tasks/')):
                try:
                    archive=re.fullmatch(r'/api/v1/(maps|tasks)/([a-f0-9]{32})/(archive|restore)',path)
                    if archive:
                        with self.app.control_lock:
                            try:state=self.app.gateway.call('status')
                            except (GatewayUnavailable,GatewayError):raise ValueError('无法确认导航是否空闲，请恢复网关连接后再管理回收站') from None
                            if self.app.lease or state.get('active_job') or state.get('operation_job'):raise ValueError('请先结束运动或模式切换，再管理回收站')
                            if archive[1]=='maps' and archive[3]=='archive' and (state.get('active_map') or {}).get('map_id')==archive[2]:
                                raise ValueError('当前定位正在使用此地图，请先切换定位地图再删除')
                    return self.send(*self.app.map_api.write(path,value))
                except MapConflict as error:return self.send(409,{'error':str(error)})
                except OSError:return self.send(503,{'error':'地图存储暂不可用，请检查磁盘与目录权限'})
            if path == "/api/network/settings":
                try:
                    saved = self.app.network.save(value)
                except OSError:
                    return self.send(503, {"error": "网络记录保存失败"})
                return self.send(200, {"settings": saved})
            if path == "/api/network/access":
                manager = self.app.listener_manager
                if not manager or not manager.configurable:
                    return self.send(403, {"error":"此实例未启用网页访问网络设置"})
                selected = self.app.network.save_access(value,self.server.server_address[0],manager.required)
                return self.send(200, {'interface_macs':selected,'pending':True})
            if path.startswith("/api/control/"):
                result = self.app.operation(identity, path.rsplit("/", 1)[-1], value)
                return self.send(200, result)
            return self.send(404, {"error": "地址不存在"})
        except (ValueError, KeyError, TypeError) as error:
            self.send(400, {"error": str(error), **({"code":"manual_lease_expired"} if isinstance(error, ManualLeaseExpired) else {})})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, RuntimeError):
            self.send(503, {"error": "底盘通信异常，已停止发送控制指令"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address, app):
        self.app = app
        self.slots = threading.BoundedSemaphore(24)
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class ListenerManager:
    """Keep fixed entrances, selected local addresses and enabled interfaces."""
    def __init__(self, hosts, port, app, configurable=False, server_factory=Server):
        self.required=list(dict.fromkeys(hosts))
        self.port,self.app,self.configurable=port,app,configurable
        self.server_factory=server_factory
        self.lock=threading.Lock()
        self.servers={}
        self.waiting=[]

    def snapshot(self):
        with self.lock:
            return {'configurable':self.configurable,'required_addresses':list(self.required),
                    'listening_addresses':sorted(self.servers),'waiting_addresses':list(self.waiting),
                    'port':self.port}

    def is_listening(self, host):
        with self.lock:return host in self.servers

    def sync(self):
        targets=list(self.required)
        if self.configurable:
            state=self.app.network.snapshot()
            if state.get('available'):
                config=self.app.network.config()
                selected=config.get('enabled_interface_macs',[])
                explicit=config.get('enabled_addresses',[])
                targets.extend(ip for interface in state['interfaces']
                    if interface['role']!='sensor'
                    for ip in interface['addresses'] if lan_address(ip)
                    and (interface.get('mac') in selected or ip in explicit))
            else:
                # A transient collection error must not close an active listener.
                with self.lock:targets.extend(self.servers)
        targets=list(dict.fromkeys(targets))
        for host in targets:
            with self.lock:present=host in self.servers
            if present:continue
            try:server=self.server_factory((host,self.port),self.app)
            except OSError:continue
            if not self.port:self.port=server.server_address[1]
            worker=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.1},daemon=True)
            with self.lock:self.servers[host]=(server,worker)
            worker.start()
            print(json.dumps({'event':'listener_ready','host':host}),flush=True)
        with self.lock:
            removed=[self.servers.pop(host) for host in list(self.servers) if host not in targets]
            self.waiting=[host for host in targets if host not in self.servers]
        for server,worker in removed:
            server.shutdown();server.server_close();worker.join(timeout=1)

    def close(self):
        with self.lock:servers=list(self.servers.values());self.servers.clear()
        for server,worker in servers:
            server.shutdown();server.server_close();worker.join(timeout=1)


def main():
    parser = argparse.ArgumentParser(description="小车局域网页控制台")
    parser.add_argument("--config", default=str(ROOT/"config/base_controller.json"))
    parser.add_argument("--auth", default=str(DEFAULT_AUTH))
    parser.add_argument("--network-config", default=str(DEFAULT_NETWORK_CONFIG))
    parser.add_argument("--navigation-cache", default=str(DEFAULT_NAVIGATION_CACHE))
    parser.add_argument("--map-store", default=str(DEFAULT_STORE))
    parser.add_argument("--map-export-dir", help="ROS地图文件保存目录；缺省读取config/web_maps.json")
    parser.add_argument("--allow-network-access", action="store_true",
                        help="允许登录用户选择额外开放的局域网接口；固定入口始终保留")
    parser.add_argument("--host", action="append", help="可重复指定监听地址")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--ensure-base", action="store_true")
    args = parser.parse_args()
    cfg = load_config(args.config)
    auth = json.loads(Path(args.auth).read_text())
    if args.ensure_base:
        result = subprocess.run(["sudo", "-n", "/usr/bin/python3", "-B",
                                 str(ROOT/"scripts/ensure_base_service.py"), "--config", args.config],
                                capture_output=True, text=True, timeout=45)
        if result.returncode:
            print("底盘启动检查未通过，网页保留诊断功能："+result.stderr, flush=True)
    export_dir=args.map_export_dir
    map_config=ROOT/'config/web_maps.json'
    if export_dir is None and map_config.exists():export_dir=json.loads(map_config.read_text()).get('export_directory')
    if export_dir is not None and (not isinstance(export_dir,str) or not Path(export_dir).is_absolute()):raise ValueError('地图文件保存目录必须为绝对路径')
    app = WebApp(cfg, auth, network_config=args.network_config,navigation_cache=args.navigation_cache,map_store=args.map_store,map_export_dir=export_dir)
    hosts = list(dict.fromkeys(args.host or ["192.168.66.1"]))
    listeners = ListenerManager(hosts,args.port,app,args.allow_network_access)
    app.listener_manager = listeners
    listeners.sync()
    if not listeners.snapshot()['listening_addresses']:
        raise RuntimeError("指定网页地址均未就绪，等待服务重试")
    stopping = threading.Event()
    def interrupted(*_):
        stopping.set()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupted)
    app.start()
    print(json.dumps({"event": "web_ready", "host": listeners.snapshot()['listening_addresses'][0],
                      "hosts": hosts,"port": listeners.port}, ensure_ascii=False), flush=True)
    try:
        while not stopping.wait(2):
            try:listeners.sync()
            except (OSError,ValueError,KeyError):
                print(json.dumps({'event':'listener_config_waiting'}),flush=True)
    finally:
        stopping.set()
        listeners.close()
        app.close()
