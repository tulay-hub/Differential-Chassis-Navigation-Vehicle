"""Connect the operator computer to the car AP without storing secrets in code."""
import json
from pathlib import Path
import shutil
import subprocess

SSID = "NORCO-CAR"
PROFILE = "norco-car-hotspot-client"
ADDRESS = "192.168.66.1"


def _run(*args, timeout=10):
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)


def _profiles(active=False):
    args = ["-t", "-f", "UUID,TYPE", "connection", "show"]
    if active:
        args.append("--active")
    result = _run(*args)
    if result.returncode:
        raise RuntimeError("无法读取网络连接："+result.stderr.strip())
    return [parts[0] for line in result.stdout.splitlines()
            if len(parts := line.split(":", 1)) == 2 and parts[1] in ("wifi", "802-11-wireless")]


def _ssid(identity):
    result = _run("-g", "802-11-wireless.ssid", "connection", "show", identity)
    return result.stdout.strip() if result.returncode == 0 else None


def ensure_hotspot_wifi(target, credentials=None):
    if target.rsplit("@", 1)[-1] != ADDRESS:
        return {"changed": False, "reason": "explicit_other_address"}
    if not shutil.which("nmcli"):
        raise RuntimeError("自动连接Wi-Fi需要NetworkManager；请手动连接NORCO-CAR后加 --no-auto-wifi")
    previous = _profiles(active=True)
    if any(_ssid(identity) == SSID for identity in previous):
        print("已连接小车 Wi-Fi NORCO-CAR。", flush=True)
        return {"changed": False, "reason": "already_connected"}
    saved = next((identity for identity in _profiles() if _ssid(identity) == SSID), None)
    credential_path = Path(credentials) if credentials else Path.home()/".config/norco_car/hotspot_credentials.json"
    password = None
    if saved is None:
        try:
            settings = json.loads(credential_path.read_text())
            password = settings["password"]
            if settings.get("ssid") != SSID or not isinstance(password, str) or not 8 <= len(password) <= 63:
                raise ValueError("无效的热点凭据")
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise RuntimeError("尚未保存小车Wi-Fi密码，请先在系统Wi-Fi中连接NORCO-CAR并保存密码") from error
    print("正在自动连接小车 Wi-Fi NORCO-CAR……", flush=True)
    try:
        if saved:
            result = _run("--wait", "25", "connection", "up", "uuid", saved, timeout=30)
        else:
            # Password only enters NetworkManager's protected profile, never project source/logs.
            result = _run("--wait", "25", "device", "wifi", "connect", SSID,
                          "password", password, "name", PROFILE, timeout=30)
        if result.returncode:
            raise RuntimeError("小车Wi-Fi连接失败："+result.stderr.strip())
        if not any(_ssid(identity) == SSID for identity in _profiles(active=True)):
            raise RuntimeError("网络未切换到小车Wi-Fi")
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        for identity in previous:
            try:
                restored = _run("--wait", "15", "connection", "up", "uuid", identity, timeout=20)
            except (OSError, subprocess.SubprocessError):
                continue
            if restored.returncode == 0:
                break
        if isinstance(error, subprocess.SubprocessError):
            raise RuntimeError("自动连接Wi-Fi超时或执行失败，已尝试恢复原网络") from None
        raise
    print("小车 Wi-Fi 已连接，正在连接主控板 192.168.66.1。", flush=True)
    return {"changed": True, "reason": "connected"}
