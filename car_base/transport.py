"""Authenticated SSH stdio RPC. The board never renews operator motion itself."""
import json
import os
from pathlib import Path
import select
import shlex
import subprocess
import sys
import time
import uuid
from .ipc import Client


class SSHClient:
    def __init__(self, target, remote_root="/home/norco/car_controller", remote_config=None, control_path=None):
        if target.startswith("-") or any(c.isspace() for c in target):
            raise ValueError("SSH目标应为 user@host")
        command = ["/usr/bin/python3", "-B", str(Path(remote_root)/"scripts/car_base_controller.py")]
        if remote_config:
            command += ["--config", remote_config]
        command += ["rpc-stdio"]
        args = ["ssh", "-T", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=1",
                "-o", "ServerAliveCountMax=2"]
        if control_path:
            args += ["-S", control_path]
        args += [target, shlex.join(command)]
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        self.buffer = b""
        self.owner_id = None
        try:
            hello = self._read(90)  # permits interactive SSH authentication via /dev/tty
            if not hello.get("ready"):
                raise RuntimeError("主控板SSH转发端未就绪")
            self.token = hello["token"]
        except BaseException:
            self.close()
            raise

    def _read(self, timeout):
        deadline = time.monotonic()+timeout
        while b"\n" not in self.buffer:
            left = deadline-time.monotonic()
            if left <= 0 or not select.select([self.process.stdout], [], [], max(0, left))[0]:
                raise ConnectionError("操作端到主控板响应超时，停止续发指令")
            chunk = os.read(self.process.stdout.fileno(), 4096)
            if not chunk:
                raise ConnectionError("SSH控制连接已断开，主控板将按心跳超时停车")
            self.buffer += chunk
            if len(self.buffer) > 65536:
                raise ConnectionError("SSH响应超长")
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def call(self, op, **args):
        data = json.dumps({"token": self.token, "op": op, **args}, allow_nan=False)+"\n"
        self.process.stdin.write(data.encode())
        self.process.stdin.flush()
        reply = self._read(1.0)
        self.token = reply["token"]
        self.owner_id = reply.get("source_id", self.owner_id)
        if not reply["ok"]:
            raise ValueError(reply["error"])
        return reply["status"]

    def close(self):
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def relay(cfg):
    """One request/response in flight; expired sessions must be opened anew.

    A fresh, one-use challenge prevents queued old requests renewing motion after
    transport recovery. Idle observation does not renew the controller's expiry.
    """
    timeout = min(0.25, cfg["control"]["command_timeout_s"])
    active, buffer = False, b""
    token, issued = uuid.uuid4().hex, time.monotonic()
    with Client(cfg["socket"]) as client:
        print(json.dumps({"ready": True, "token": token}), flush=True)
        while True:
            remaining = timeout-(time.monotonic()-issued) if active else None
            if active and remaining <= 0:
                return
            if not select.select([sys.stdin.buffer], [], [], remaining)[0]:
                return
            chunk = os.read(sys.stdin.fileno(), 4096)
            if not chunk:
                return
            buffer += chunk
            if len(buffer) > 8192:
                return
            if b"\n" not in buffer:
                continue
            line, buffer = buffer.split(b"\n", 1)
            # Synchronous protocol forbids a queued second request.
            if buffer or (active and time.monotonic()-issued >= timeout):
                return
            request = json.loads(line)
            if not isinstance(request, dict) or request.pop("token", None) != token:
                return
            try:
                op = request.pop("op")
                if op == "shutdown":
                    raise ValueError("操作端转发不开放关闭底盘服务接口")
                status = client.call(op, **request)
                active = status["owner"] == client.owner_id and status["state"] == "RUNNING"
                reply = {"ok": True, "status": status, "source_id": client.owner_id}
            except (ValueError, KeyError, TypeError) as error:
                reply = {"ok": False, "error": str(error)}
            token, issued = uuid.uuid4().hex, time.monotonic()
            print(json.dumps({**reply, "token": token}, ensure_ascii=False, allow_nan=False), flush=True)
