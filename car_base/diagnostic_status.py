"""Read-only presentation of existing navigation and chassis state."""

import json
import math
import time
from pathlib import Path


WEB_VERSION = "1.0.2"
WEB_BUILD = "20261123.1"
ROUTER_WIFI_SNAPSHOT = Path("/run/car-router-wifi/status.json")


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def read_document(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("snapshot too large")
    value = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid number")))
    if not isinstance(value, dict):
        raise ValueError("invalid snapshot")
    return value


STOP_REASONS = {
    "obstacle_in_braking_trajectory", "trajectory_result_stale", "trajectory_processing_deadline",
    "trajectory_geometry_invalid", "current_base_tf_stale", "obstacle_motion_tf_unavailable",
    "velocity_outside_braking_model", "stop", "stopped",
}
INPUT_FAULTS = {"front_stale_or_invalid", "rear_stale_or_invalid", "camera_stale_or_invalid",
                "odom_stale_or_invalid", "recovering_inputs", "inputs_unready"}
IDLE_REASONS = {"controller_command_idle_or_stale", "command_idle_or_stale"}


def protection_state(safety, fresh):
    if not fresh:
        return "unavailable"
    reason = safety.get("reason")
    limiting = safety.get("velocity_limiting")
    if limiting is not None and not isinstance(limiting, dict):
        limiting = {"invalid": True}
    if safety.get("trajectory_blocked") is True or (limiting and limiting.get("hard_stop") is True):
        return "stopped"
    if not isinstance(reason, str):
        return "blocked" if safety.get("inputs_ready") is False else "unknown"
    if reason in STOP_REASONS:
        return "stopped"
    if safety.get("inputs_ready") is False or reason in INPUT_FAULTS:
        return "blocked"
    if reason in IDLE_REASONS:
        return "idle"
    if reason not in ("", "clear", "slowdown", "slow_zone"):
        return "unknown"
    if safety.get("command_fresh") is False:
        return "idle"
    output = safety.get("output")
    if (safety.get("inputs_ready") is not True or safety.get("command_fresh") is not True or
            safety.get("trajectory_blocked") is not False or not isinstance(output, list) or
            len(output) != 3 or not all(finite(v) for v in output)):
        return "unknown"
    if limiting is not None and type(limiting.get("speed_limited")) is not bool:
        return "unknown"
    reduced = reason in ("slowdown", "slow_zone") or bool(limiting and limiting["speed_limited"])
    if not any(abs(v) > 1e-8 for v in output):
        return "stopped" if reduced else "idle"
    return "slowdown" if reduced else "passing"


def diagnostic_snapshot(folder, base, gateway, job=None, now=None):
    now = time.monotonic() if now is None else now
    try:
        data = read_document(Path(folder) / "status.json")
        stamp = data["generated_mono_s"]
        elapsed = now - stamp if finite(stamp) else None
        available = finite(elapsed) and 0 <= elapsed <= 1.5
    except (OSError, ValueError, KeyError, TypeError):
        data, elapsed, available = {}, None, False
    checks = {row.get("id"): row for row in data.get("checks", []) if isinstance(row, dict)}
    localization = checks.get("localization", {})
    pose = data.get("pose") or {}
    pose_age = pose.get("age_s", localization.get("age_s"))
    pose_age = pose_age + elapsed if available and finite(pose_age) else None
    safety = data.get("safety") or {}
    safety_age = safety.get("age_s")
    safety_age = safety_age + elapsed if available and finite(safety_age) else None
    safety_fresh = finite(safety_age) and 0 <= safety_age <= 1.5
    perception = []
    for key, label in (("front", "前方"), ("rear", "后方"), ("camera", "相机")):
        age = safety.get("source_ages_s", {}).get(key)
        age = age + elapsed + (safety.get("age_s") or 0) if available and finite(age) else None
        perception.append({"id": key, "label": label, "age_s": age,
                           "state": "fresh" if safety_fresh and finite(age) and 0 <= age <= .7 else "stale"})
    reason = str(safety.get("reason") or "")[:180]
    speed_state = protection_state(safety, safety_fresh)
    state = base.get("status", base)
    owner = state.get("owner")
    active = gateway.get("active_job")
    control = "navigation" if active else "manual" if owner and base.get("mine") else "other" if owner else "idle"
    readiness = gateway.get("readiness") or {}
    task = (job or {}).get("job", job or {})
    return {
        "version": WEB_VERSION, "build": WEB_BUILD, "available": available,
        "localization": {"available": available and bool(localization.get("ok")) and finite(pose_age) and -.5 <= pose_age <= .5,
                         "age_s": pose_age, "confirmed": bool(gateway.get("localization", {}).get("operator_confirmed")),
                         "odom_source": data.get("odom_source")},
        "perception": perception,
        "speed_protection": {"state": speed_state, "reason": reason, "age_s": safety_age,
                             "output": safety.get("output") if safety_fresh else None},
        "control": {"mode": control, "owner": owner, "base_state": state.get("state")},
        "navigation": {"active_job": active, "state": task.get("state"), "target_name": task.get("target_name"),
                       "point_index": task.get("point_index"), "point_count": task.get("point_count"),
                       "ready": bool(gateway.get("available") and readiness.get("can_send_goal")),
                       "reasons": readiness.get("reasons") or ([] if gateway.get("available") else ["导航后台未连接"])},
    }


def router_wifi_snapshot(path=None, now=None):
    now = time.monotonic() if now is None else now
    offline = {"available": False, "message": "路由器 Wi-Fi 信息暂不可读取", "radios": []}
    try:
        data = read_document(path or ROUTER_WIFI_SNAPSHOT)
        stamp = data.get("observed_monotonic")
        age = now - stamp if finite(stamp) else None
        if not finite(age) or not 0 <= age <= 120 or data.get("state") != "online":
            return offline
        radios = data.get("radios")
        if not isinstance(radios, list) or len(radios) != 2:
            return offline
        clean = []
        for radio in radios:
            if radio.get("band") not in ("2.4GHz", "5GHz"):
                return offline
            if not all(isinstance(radio.get(key), str) and len(radio[key]) <= 128 for key in ("ssid", "password")):
                return offline
            clean.append({key: radio[key] for key in ("band", "ssid", "password")})
        return {"available": True, "age_s": round(age, 1), "radios": clean}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return offline
