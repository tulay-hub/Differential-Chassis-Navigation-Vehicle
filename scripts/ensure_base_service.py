#!/usr/bin/env python3
"""Start/reuse a transient base service. No motor-enable or movement RPC."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.ipc import Client
from car_base.model import load_config


def decision(status, motion, managed_pid):
    if status is None:
        return "start"
    if status["state"] in ("FAULT", "ESTOP", "OFFLINE"):
        raise RuntimeError("底盘处于故障/急停锁定："+status["reason"]+"；请排查后明确复位")
    if motion and not status["allow_motion"]:
        if status["state"] != "DISABLED" or status["owner"] is not None:
            raise RuntimeError("现有观察服务尚未停稳，不能切换运动模式")
        if status["process_id"] != managed_pid:
            raise RuntimeError("现有观察服务由其他终端启动，请先退出该观察服务")
        return "upgrade"
    return "reuse"


def read_status(path):
    try:
        with Client(path) as client:
            return client.call("status")
    except (FileNotFoundError, ConnectionRefusedError):
        return None


def ensure(config, motion, unit="car-base-controller", simulate=False):
    cfg = load_config(config)
    if not re.fullmatch(r"[A-Za-z0-9_.@-]+", unit):
        raise ValueError("无效的服务名称")
    unit = unit.removesuffix(".service")+".service"
    probe = subprocess.run(["systemctl", "show", unit, "-p", "MainPID", "--value"],
                           text=True, capture_output=True)
    managed_pid = int(probe.stdout.strip() or "0")
    status = read_status(cfg["socket"])
    if status is None and managed_pid:
        deadline = time.monotonic()+8
        while status is None and time.monotonic()<deadline:
            time.sleep(0.1)
            status = read_status(cfg["socket"])
        if status is None:
            raise RuntimeError("已有底盘服务未就绪，请查看 journalctl -u "+unit)
    action = decision(status, motion, managed_pid)
    if action == "reuse":
        return {"action": action, "unit": unit, "status": status}
    if action == "upgrade":
        # This is our own inactive read-only service, never an external or moving process.
        subprocess.run(["systemctl", "stop", unit], check=True, timeout=12)
    # A failed prior transient unit may remain until its result is collected.
    subprocess.run(["systemctl", "reset-failed", unit], capture_output=True)
    command = ["systemd-run", "--quiet", "--collect", "--unit", unit,
               "--property=Type=exec", "--property=Restart=no",
               "--property=TimeoutStopSec=8", "--property=WorkingDirectory="+str(ROOT)]
    for name in ("SUDO_UID", "SUDO_GID"):
        value = os.environ.get(name)
        if value and value.isdecimal():
            command.append("--setenv="+name+"="+value)
    command += ["/usr/bin/python3", "-B", str(ROOT/"scripts/car_base_controller.py"),
                "--config", str(Path(config).resolve()), "daemon"]
    if simulate:
        command += ["--simulate", "--log", str(Path(config).with_suffix(".controller.jsonl"))]
    if motion:
        command += ["--allow-motion", "--safety-ready"]
    subprocess.run(command, check=True, timeout=12)
    deadline = time.monotonic()+10
    while time.monotonic()<deadline:
        status = read_status(cfg["socket"])
        if status is not None:
            decision(status, motion, status["process_id"])
            return {"action": action, "unit": unit, "status": status}
        time.sleep(0.1)
    logs = subprocess.run(["journalctl", "-u", unit, "-n", "15", "--no-pager"],
                          capture_output=True, text=True)
    raise RuntimeError("底盘服务启动未就绪：\n"+logs.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(ROOT/"config/base_controller.json"))
    parser.add_argument("--observe", action="store_true")
    parser.add_argument("--unit", default="car-base-controller")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    if os.geteuid()!=0:
        parser.error("需要sudo运行以启动串口服务")
    print(json.dumps(ensure(args.config, not args.observe, args.unit, args.simulate),
                     ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("底盘服务启动失败："+str(error), file=sys.stderr)
        raise SystemExit(1)
