"""One-command operator startup using a dedicated SSH identity."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from .wifi import ensure_hotspot_wifi

ROOT = Path(__file__).resolve().parents[1]
MOTION_COMMANDS = {"menu", "drive", "action", "twist", "distance", "rotate"}
COMMANDS = MOTION_COMMANDS | {"watch", "status", "stop", "estop", "reset"}


def main():
    parser = argparse.ArgumentParser(description="免密连接、自动启动底盘服务，然后打开操作界面")
    parser.add_argument("--target", default=os.environ.get("CAR_SSH_TARGET", "norco@192.168.66.1"))
    parser.add_argument("--key", default=str(Path.home()/".ssh/id_ed25519_car_norco"))
    parser.add_argument("--remote-root", default="/home/norco/car_controller")
    parser.add_argument("--remote-config")
    parser.add_argument("--no-auto-start", action="store_true")
    parser.add_argument("--no-auto-wifi", action="store_true", help="不自动切换电脑Wi-Fi")
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--settings")
    parser.add_argument("operator_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    operation = args.operator_args or ["menu"]
    if operation[0] not in COMMANDS:
        parser.error("请选择menu/drive/watch/status/stop/estop/reset/action/twist/distance/rotate")
    if args.target.startswith("-") or any(c.isspace() for c in args.target):
        parser.error("SSH目标应为user@host")
    if not args.no_auto_wifi:
        ensure_hotspot_wifi(args.target)
    cache = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home()/".cache")))/"norco_car"
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    cache.chmod(0o700)
    control = os.environ.get("CAR_SSH_CONTROL_PATH") or str(cache/("ssh-"+hashlib.sha256(args.target.encode()).hexdigest()[:12]))
    ssh = ["ssh", "-S", control, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
    checked = subprocess.run(ssh+["-O", "check", args.target], capture_output=True)
    if checked.returncode:
        if not Path(args.key).is_file():
            raise RuntimeError("缺少专用SSH密钥："+args.key+"；请先完成该电脑的免密登录配置")
        print("正在免密连接小车主控板……", flush=True)
        subprocess.run(ssh+["-i", args.key, "-o", "IdentitiesOnly=yes",
                            "-o", "ControlMaster=auto", "-o", "ControlPersist=600",
                            "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=3",
                            "-f", "-N", args.target], check=True, timeout=15)
    if not args.no_auto_start:
        command = ["sudo", "-n", "/usr/bin/python3", "-B",
                   str(Path(args.remote_root)/"scripts/ensure_base_service.py")]
        if args.remote_config:
            command += ["--config", args.remote_config]
        if operation[0] not in MOTION_COMMANDS:
            command.append("--observe")
        print("正在检查并自动启动底盘服务……", flush=True)
        result = subprocess.run(ssh+[args.target, shlex.join(command)],
                                capture_output=True, text=True, timeout=45)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "底盘服务启动失败")
        ready = json.loads(result.stdout)
        status = ready["status"]
        print(f"底盘服务已就绪（{ready['action']}），状态 {status['state']}，"
              f"{'允许运动' if status['allow_motion'] else '只读观察'}；"
              f"{'当前已使能' if status['enabled'] else '当前未使能'}。", flush=True)
    command = [sys.executable, "-B", str(ROOT/"scripts/car_base_controller.py"),
               "--ssh", args.target, "--ssh-control-path", control,
               "--remote-root", args.remote_root]
    if args.remote_config:
        command += ["--remote-config", args.remote_config]
    if args.no_save:
        command += ["--no-save"]
    if args.settings:
        command += ["--settings", args.settings]
    os.execv(sys.executable, command+operation)
