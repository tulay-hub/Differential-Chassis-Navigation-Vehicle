"""Local Unix-socket RPC. One server owns the serial port; each client owns its connection."""
import json
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import selectors
import signal
import socket
import stat
import time
import uuid
from .controller import BaseController
from .model import action_velocity, finite


def restore_maintenance_odometry(controller, cfg):
    """One-use parked pose handoff; never restores enable, ownership or motion."""
    path=Path(cfg['socket']+'.maintenance-odom.json')
    if not path.exists():return False
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or
        stat.S_IMODE(info.st_mode)!=0o600 or info.st_size>32768 or not 0<=time.time()-info.st_mtime<=45):
        raise ValueError('维护里程计快照权限或时间无效')
    saved=json.loads(path.read_text())
    expected=hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest()
    if saved.get('config_sha256')!=expected:raise ValueError('维护快照配置不一致')
    state=saved['status'];o=state['odometry']
    fields=('x_m','y_m','yaw_rad','unwrapped_yaw_rad','distance_total_m')
    values=[o[k] for k in fields]+list(o['wheel_positions_rad'])
    if len(o['wheel_positions_rad'])!=2 or any(type(v) not in (int,float) for v in values):
        raise ValueError('维护快照里程计格式无效')
    finite(*values)
    if (state['state']!='DISABLED' or state['owner'] is not None or state['enabled'] or
        o['distance_total_m']<0 or any(abs(v)>.01 for v in state['physical_target_rpm']) or
        any(abs(v)>.2 for v in state['physical_feedback_rpm'])):
        raise ValueError('维护快照并非停稳状态')
    controller.tick(time.monotonic())
    feedback=controller.feedback or {}
    if controller.state!='DISABLED' or any(feedback.get(k)!=state['feedback'][k] for k in ('encoder_left_counts','encoder_right_counts')):
        raise ValueError('维护期间编码器已变化，禁止恢复旧位姿')
    odom=controller.odom
    odom.x,odom.y,odom.yaw,odom.unwrapped_yaw,odom.distance_total=[o[k] for k in fields]
    odom.wheel_positions=list(o['wheel_positions_rad'])
    odom.v=odom.w=0.0
    path.unlink()
    return True


class Client:
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(2)
        self.socket.connect(path)
        self.file = self.socket.makefile("rb")
        self.owner_id = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.file.close()
        self.socket.close()

    def call(self, op, **args):
        self.socket.sendall((json.dumps({"op": op, **args}, allow_nan=False)+"\n").encode())
        line = self.file.readline(65537)
        if not line or len(line) > 65536:
            raise RuntimeError("底盘控制进程断开或响应超长")
        reply = json.loads(line)
        self.owner_id = reply.get("source_id", self.owner_id)
        if not reply["ok"]:
            raise ValueError(reply["error"])
        return reply["status"]


class Server:
    def __init__(self, cfg, hardware, allow_motion=False, log_path=None):
        self.cfg = cfg
        self.controller = BaseController(cfg, hardware, allow_motion)
        restore_maintenance_odometry(self.controller,cfg)
        self.selector = selectors.DefaultSelector()
        self.clients = {}
        self.listener = None
        self.running = True
        self.log = logging.getLogger("car_base")
        self.log.setLevel(logging.INFO)
        if log_path:
            parent = Path(log_path).parent
            new_parent, new_file = not parent.exists(), not Path(log_path).exists()
            parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(log_path, maxBytes=10*1024*1024, backupCount=3)
            if os.geteuid() == 0 and "SUDO_UID" in os.environ:
                uid, gid = int(os.environ["SUDO_UID"]), int(os.environ.get("SUDO_GID", os.environ["SUDO_UID"]))
                if new_parent:
                    os.chown(parent, uid, gid)
                if new_file:
                    os.chown(log_path, uid, gid)
            handler.setFormatter(logging.Formatter("%(message)s"))
            self.log.addHandler(handler)

    def dispatch(self, request, owner, now):
        op = request["op"]
        c = self.controller
        if op == "velocity":
            c.velocity(request["v"], request["w"], owner, now, request.get("ttl"),
                       request.get("continuation", False), request.get("motion_profile"), request.get("manual_rearm", False))
        elif op == "action":
            v, w = action_velocity(request["name"], request.get("speed", 0.03), request.get("turn_rate", 0.1))
            if request["name"].startswith("arc") and abs(w)*c.g.track/2 > v:
                raise ValueError("差速前进转弯要求两轮向前：应增大线速度或降低转向速度")
            c.velocity(v, w, owner, now, continuation=request.get("continuation", False))
        elif op == "goal":
            c.start_goal(request["kind"], request["value"], request["speed"], owner, now)
        elif op == "heartbeat":
            c.heartbeat(owner, now)
        elif op == "goal_speed":
            c.goal_speed(request["speed"], owner, now)
        elif op == "stop":
            c.request_stop(now, manual_resumable=request.get("manual_resumable", False))
        elif op == "estop":
            c.estop()
        elif op == "reset":
            c.reset(now)
        elif op == "shutdown":
            c.request_stop(now, "控制进程关闭请求")
            self.running = False
        elif op != "status":
            raise ValueError("未知控制命令")
        return c.snapshot(now)

    def _open(self):
        path = Path(self.cfg["socket"])
        if path.exists():
            if not stat.S_ISSOCK(path.stat().st_mode):
                raise ValueError("socket路径已被非socket文件占用，拒绝覆盖")
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.connect(str(path))
            except ConnectionRefusedError:
                path.unlink()
            else:
                raise ValueError("底盘控制进程已经运行")
            finally:
                probe.close()
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path))
        os.chmod(path, 0o660)
        if os.geteuid() == 0 and "SUDO_UID" in os.environ:
            os.chown(path, int(os.environ["SUDO_UID"]), int(os.environ.get("SUDO_GID", os.environ["SUDO_UID"])))
        self.listener.listen(8)
        self.listener.setblocking(False)
        self.selector.register(self.listener, selectors.EVENT_READ, None)

    def _close_client(self, sock):
        data = self.clients.pop(sock, None)
        if data:
            self.controller.disconnected(data["owner"], time.monotonic())
        try:
            self.selector.unregister(sock)
        except KeyError:
            pass
        sock.close()

    def _serve_client(self, sock):
        data = self.clients[sock]
        chunk = sock.recv(4096)
        if not chunk:
            self._close_client(sock)
            return
        data["buffer"] += chunk
        if len(data["buffer"]) > 8192:
            self._close_client(sock)
            return
        # Bounded work per tick; oversized/pipelined clients cannot stall the serial loop.
        for _ in range(8):
            if b"\n" not in data["buffer"]:
                break
            line, data["buffer"] = data["buffer"].split(b"\n", 1)
            try:
                request = json.loads(line)
                if not isinstance(request, dict):
                    raise ValueError("命令必须是JSON对象")
                status = self.dispatch(request, data["owner"], time.monotonic())
                reply = {"ok": True, "status": status, "source_id": data["owner"]}
                if request["op"] != "status":
                    self.log.info(json.dumps({"event": "command", "owner": data["owner"], "request": request}, ensure_ascii=False))
            except (ValueError, KeyError, TypeError) as error:
                reply = {"ok": False, "error": str(error)}
            payload = (json.dumps(reply, ensure_ascii=False, allow_nan=False)+"\n").encode()
            # Nonblocking sends: a client that does not consume replies is disconnected.
            try:
                if sock.send(payload) != len(payload):
                    self._close_client(sock)
                    return
            except (BlockingIOError, BrokenPipeError, ConnectionResetError):
                self._close_client(sock)
                return

    def run(self, run_seconds=None):
        def interrupted(signum, frame):
            self.running = False
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, interrupted)
        try:
            self.controller.tick(time.monotonic())
            self._open()
            next_tick, next_log = time.monotonic(), 0
            print(json.dumps({"event": "ready", "pid": os.getpid(), "socket": self.cfg["socket"],
                              "allow_motion": self.controller.allow_motion}, ensure_ascii=False), flush=True)
            end_time = None if run_seconds is None else time.monotonic()+run_seconds
            while self.running and (end_time is None or time.monotonic() < end_time):
                now = time.monotonic()
                if now >= next_tick:
                    self.controller.tick(now)
                    next_tick = max(next_tick+1/self.cfg["control"]["hz"], time.monotonic())
                    if now >= next_log:
                        self.log.info(json.dumps({"event": "status", **self.controller.snapshot(now)}, ensure_ascii=False))
                        next_log = now+0.5
                for key, _ in self.selector.select(max(0, min(0.05, next_tick-time.monotonic()))):
                    if key.fileobj is self.listener:
                        sock, _ = self.listener.accept()
                        if len(self.clients) >= 8:
                            sock.close()
                            continue
                        sock.setblocking(False)
                        data = {"owner": uuid.uuid4().hex[:12], "buffer": b""}
                        self.clients[sock] = data
                        self.selector.register(sock, selectors.EVENT_READ, data)
                    else:
                        try:
                            self._serve_client(key.fileobj)
                        except (ConnectionResetError, OSError):
                            self._close_client(key.fileobj)
        finally:
            # Observation-only processes never enable or write on a normal exit.
            c = self.controller
            if c.enabled or c.state == "STOPPING":
                c.request_stop(time.monotonic(), "控制进程退出")
                deadline = time.monotonic()+self.cfg["control"]["stop_timeout_s"]
                while time.monotonic() < deadline and c.state == "STOPPING":
                    c.tick(time.monotonic())
                    time.sleep(1/self.cfg["control"]["hz"])
                if c.state != "DISABLED":
                    c._latch("FAULT", "退出时未能完成停车确认")
            for sock in list(self.clients):
                self._close_client(sock)
            if self.listener is not None:
                self.selector.close()
                self.listener.close()
                Path(self.cfg["socket"]).unlink(missing_ok=True)
