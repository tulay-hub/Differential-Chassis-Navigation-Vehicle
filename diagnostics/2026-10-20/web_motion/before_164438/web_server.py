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
import secrets
import signal
import subprocess
import threading
import time
from urllib.parse import urlsplit, parse_qs
from .ipc import Client
from .model import Geometry, action_velocity, finite, load_config
from .operator import PRESETS, ManualSpeed

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT/"web"
DEFAULT_AUTH = Path.home()/".config/norco_car/web_auth.json"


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
    def __init__(self, cfg, auth):
        self.cfg, self.auth = cfg, auth
        self.geometry = Geometry.from_config(cfg)
        self.session_lock = threading.RLock()
        self.control_lock = threading.RLock()
        self.observer_lock = threading.Lock()
        self.data_lock = threading.Lock()
        self.sessions, self.attempts = {}, {}
        self.lease = None
        self.observer = None
        self.latest = {"state": "OFFLINE", "reason": "正在连接底盘", "enabled": False,
                       "feedback_age_s": None, "owner": None}
        self.updated = 0
        self.trail, self.sequence, self.process_id = deque(maxlen=3000), 0, None
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.monitor, daemon=True)

    def start(self):
        self.thread.start()

    def metadata(self):
        maximum = min(self.geometry.left_radius, self.geometry.right_radius)*2*math.pi/60*self.cfg["limits"]["wheel_accel_rpmps"]
        return {"limits": self.cfg["limits"], "geometry": self.cfg["geometry"],
                "acceleration_limits": {"linear_accel_mps2": math.floor(maximum*1000)/1000,
                                        "angular_accel_radps2": math.floor(maximum*2/self.geometry.track*1000)/1000},
                "presets": {key: {"name": label, "linear_mps": speed.linear,
                                  "angular_radps": speed.angular} for key, (label, speed) in PRESETS.items()},
                "command_timeout_s": self.cfg["control"]["command_timeout_s"],
                "map_kind": "wheel_odometry"}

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

    def monitor(self):
        while not self.stopped.is_set():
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
                with self.data_lock:
                    self.latest = {"state": "OFFLINE", "reason": "底盘未连接："+str(error),
                                   "enabled": False, "owner": None, "feedback_age_s": None}
                    self.updated = time.monotonic()
            with self.control_lock:
                if self.lease and time.monotonic() >= self.lease["deadline"]:
                    self._release()
            self.stopped.wait(0.1)

    def status(self, identity, since=0):
        with self.data_lock:
            result = copy.deepcopy(self.latest)
            result["web_age_s"] = max(0, time.monotonic()-self.updated)
            reset = bool(since > self.sequence or (self.trail and since and since < self.trail[0][0]-1))
            points = [list(point) for point in self.trail if reset or point[0] > since]
        with self.control_lock:
            mine = self.lease is not None and self.lease["session"] == identity
        return {"status": result, "trail": points, "trail_reset": reset,
                "mine": mine, "metadata": self.metadata()}

    def _release(self):
        lease, self.lease = self.lease, None
        if not lease:
            return
        client = lease["client"]
        try:
            status = client.call("status")
            if status.get("owner") == client.owner_id:
                client.call("stop")
        except (OSError, RuntimeError, ValueError):
            pass
        finally:
            client.__exit__(None, None, None)

    def acquire(self, identity):
        with self.control_lock:
            now = time.monotonic()
            if self.lease and now >= self.lease["deadline"]:
                self._release()
            if self.lease:
                raise ValueError("已有网页正在控制，请先松开并停车")
            status = self.read_status()
            if status["state"] != "DISABLED" or status["owner"] is not None:
                raise ValueError("底盘未停稳或被其他来源控制，请先停车")
            if not status["allow_motion"]:
                raise ValueError("底盘处于只读模式")
            if "motion_profile" not in status:
                raise ValueError("底盘服务版本较旧，请停稳后重新启动服务")
            if status["feedback_age_s"] is None or status["feedback_age_s"] > 0.3:
                raise ValueError("底盘反馈已经过期")
            client = Client(self.cfg["socket"])
            self.lease = {"id": secrets.token_urlsafe(20), "token": secrets.token_urlsafe(20),
                          "deadline": now+0.5, "session": identity, "client": client, "started": False}
            return {"lease": self.lease["id"], "token": self.lease["token"]}

    def command(self, identity, request):
        with self.control_lock:
            lease = self.lease
            if not lease or lease["session"] != identity or request.get("lease") != lease["id"]:
                raise ValueError("控制许可已失效，请松开后重新操作")
            if time.monotonic() >= lease["deadline"] or not hmac.compare_digest(str(request.get("token", "")), lease["token"]):
                self._release()
                raise ValueError("控制消息已过期，旧指令不能恢复运动")
            # Consume the challenge before any operation, including rejected commands.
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
                status = lease["client"].call("velocity", v=v, w=w, motion_profile=profile,
                                              continuation=lease["started"])
                lease["started"] = True
                lease["deadline"] = time.monotonic()+0.25
                return {"token": lease["token"], "status": status}
            except Exception:
                self._release()
                raise

    def operation(self, identity, op, request):
        if op == "acquire":
            return self.acquire(identity)
        if op == "command":
            return self.command(identity, request)
        with self.control_lock:
            if op == "release":
                if self.lease and self.lease["session"] == identity and request.get("lease") == self.lease["id"]:
                    self._release()
                return {}
            if op not in ("stop", "estop", "reset"):
                raise ValueError("未知操作")
            self._release()
            with self.observer_lock:
                if self.observer is None:
                    self.observer = Client(self.cfg["socket"])
                return {"status": self.observer.call(op)}

    def close(self):
        self.stopped.set()
        self.thread.join(timeout=3)
        with self.control_lock:
            self._release()
        with self.observer_lock:
            if self.observer:
                self.observer.__exit__(None, None, None)


class Handler(BaseHTTPRequestHandler):
    server_version = "NorcoCar"

    def setup(self):
        super().setup()
        self.connection.settimeout(3)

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
        body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode() if isinstance(value, dict) else value
        self.send_response(status)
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

    def do_GET(self):
        try:
            path = urlsplit(self.path)
            files = {"/": ("index.html", "text/html; charset=utf-8"),
                     "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                     "/style.css": ("style.css", "text/css; charset=utf-8")}
            if path.path in files:
                name, mime = files[path.path]
                return self.send(200, (STATIC/name).read_bytes(), mime)
            identity = self.identity()
            session = self.app.session(identity)
            if not session:
                return self.send(401, {"error": "请先登录"})
            if path.path == "/api/session":
                return self.send(200, {"csrf": session["csrf"], "metadata": self.app.metadata()})
            if path.path == "/api/status":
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
            origin = self.headers.get("Origin")
            if origin and origin != "http://"+self.headers.get("Host", ""):
                return self.send(403, {"error": "拒绝跨站请求"})
            if self.headers.get_content_type() != "application/json":
                return self.send(415, {"error": "需要JSON请求"})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                return self.send(400, {"error": "请求长度无效"})
            value = json.loads(self.rfile.read(size))
            if not isinstance(value, dict):
                raise ValueError("需要JSON对象")
            path = urlsplit(self.path).path
            identity = self.identity()
            if path == "/api/login":
                fresh, csrf = self.app.login(value.get("username"), value.get("password"), self.client_address[0])
                if identity:
                    self.app.logout(identity)
                return self.send(200, {"csrf": csrf, "metadata": self.app.metadata()},
                                 cookie="car_session="+fresh+"; HttpOnly; SameSite=Strict; Path=/; Max-Age=14400")
            session = self.app.session(identity)
            if not session:
                return self.send(401, {"error": "请重新登录"})
            if not hmac.compare_digest(str(value.pop("csrf", "")), session["csrf"]):
                return self.send(403, {"error": "请求令牌无效"})
            if path == "/api/logout":
                self.app.logout(identity)
                return self.send(200, {}, cookie="car_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
            if path.startswith("/api/control/"):
                result = self.app.operation(identity, path.rsplit("/", 1)[-1], value)
                return self.send(200, result)
            return self.send(404, {"error": "地址不存在"})
        except (ValueError, KeyError, TypeError) as error:
            self.send(400, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, RuntimeError):
            self.send(503, {"error": "底盘通信异常，已停止发送控制指令"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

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


def main():
    parser = argparse.ArgumentParser(description="小车局域网页控制台")
    parser.add_argument("--config", default=str(ROOT/"config/base_controller.json"))
    parser.add_argument("--auth", default=str(DEFAULT_AUTH))
    parser.add_argument("--host", default="192.168.66.1")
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
    app = WebApp(cfg, auth)
    server = Server((args.host, args.port), app)
    def interrupted(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupted)
    app.start()
    print(json.dumps({"event": "web_ready", "host": args.host, "port": server.server_address[1]}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever(poll_interval=0.1)
    finally:
        server.server_close()
        app.close()
