"""Bounded stand test; --motion requires explicit acknowledgement of supported wheels.

Does not claim measured floor displacement or navigation accuracy.
"""
import argparse
import datetime
import json
import math
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.ipc import Client
from car_base.model import Geometry, load_config


def run(motion=False):
    cfg = load_config(ROOT/"config/base_controller.json")
    geom = Geometry.from_config(cfg)
    logs = ROOT/"logs"
    logs.mkdir(exist_ok=True)
    name = "stand_acceptance" if motion else "read_only_acceptance"
    results = {"time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "stand_test_only": motion, "events": []}
    command = ["sudo", "-n", "/usr/bin/python3", "-B", "-u", str(ROOT/"scripts/car_base_controller.py"),
               "daemon", "--run-seconds", "90", "--log", str(logs/(name+"_controller.jsonl"))]
    if motion:
        command += ["--allow-motion", "--safety-ready"]
    output = (logs/(name+"_process.log")).open("w")
    proc = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
    worker_pid = None

    def record(event):
        results["events"].append(event)
        print(json.dumps(event, ensure_ascii=False), flush=True)
        (logs/(name+"_result.json")).write_text(json.dumps(results, ensure_ascii=False, indent=2))

    def stopped(client, expected="DISABLED", timeout=5):
        end = time.monotonic()+timeout
        still = 0
        while time.monotonic() < end:
            s = client.call("status")
            if s["state"] == "FAULT":
                raise RuntimeError(s["reason"])
            f = s["feedback"]
            okay = (s["state"] == expected and not s["enabled"] and
                    s["physical_target_rpm"] == [0, 0] and
                    max(abs(f["speed_left_rpm"]), abs(f["speed_right_rpm"])) <= 0.2 and
                    int(f["status_hex"], 16) & 0xC1C1 == 0)
            still = still+1 if okay else 0
            if still >= 3:
                return s
            time.sleep(0.11)
        raise RuntimeError("没有收到连续停车确认，请立即检查现场")

    try:
        end = time.monotonic()+5
        while worker_pid is None:
            if proc.poll() is not None or time.monotonic() >= end:
                raise RuntimeError("底盘进程没有就绪")
            text = (logs/(name+"_process.log")).read_text()
            for line in text.splitlines():
                try:
                    event = json.loads(line)
                    if event.get("event") == "ready":
                        worker_pid = event["pid"]
                except (ValueError, KeyError):
                    pass
            time.sleep(0.05)
        with Client(cfg["socket"]) as c:
            first = c.call("status")
            assert first["process_id"] == worker_pid, "验收连接到了另一个控制进程"
            if not motion:
                try:
                    c.call("velocity", v=0.02, w=0)
                except ValueError as error:
                    record({"read_only_rejection": str(error)})
                else:
                    raise RuntimeError("只读模式错误地接受了运动")
                time.sleep(2)
                final = c.call("status")
                assert final["state"] == "DISABLED" and not final["enabled"]
                record({"observe_feedback": final["feedback"], "odometry": final["odometry"]})
            else:
                for action in ["forward", "backward", "spin_left", "spin_right", "arc_left", "arc_right"]:
                    initial = c.call("status")["odometry"]
                    end = time.monotonic()+1.5
                    samples = []
                    while time.monotonic() < end:
                        s = c.call("action", name=action)
                        if s["state"] in ("FAULT", "ESTOP"):
                            raise RuntimeError(s["reason"])
                        f = s["feedback"]
                        raw = [f["speed_left_rpm"], f["speed_right_rpm"]]
                        samples.append(geom.body_velocity(*geom.to_physical(raw)))
                        time.sleep(0.1)
                    c.call("stop")
                    s = stopped(c)
                    stable = samples[len(samples)//2:]
                    mean_v = sum(x[0] for x in stable)/len(stable)
                    mean_w = sum(x[1] for x in stable)/len(stable)
                    if action == "forward": assert mean_v > 0.005
                    elif action == "backward": assert mean_v < -0.005
                    elif action.endswith("left"): assert mean_w > 0.02
                    elif action.endswith("right"): assert mean_w < -0.02
                    if action.startswith("arc"): assert mean_v > 0.005
                    record({"action": action, "pass": True, "mean_v_mps": mean_v, "mean_w_radps": mean_w,
                            "odometry_start": initial, "odometry_end": s["odometry"], "final_feedback": s["feedback"]})
                for kind, value, speed in [("distance", 0.03, 0.02), ("angle", math.radians(15), 0.1)]:
                    c.call("goal", kind=kind, value=value, speed=speed)
                    end = time.monotonic()+15
                    while time.monotonic() < end:
                        s = c.call("status")
                        if s["state"] == "FAULT": raise RuntimeError(s["reason"])
                        if s["state"] == "DISABLED" and s["goal_result"]:
                            assert s["goal_result"]["completed"], s
                            stopped(c)
                            record({"goal": kind, "pass": True, "goal_result": s["goal_result"], "odometry": s["odometry"]})
                            break
                        if s["state"] == "RUNNING":
                            try: c.call("heartbeat")
                            except ValueError:
                                if c.call("status")["state"] not in ("STOPPING", "DISABLED"): raise
                        time.sleep(0.1)
                    else: raise RuntimeError("闭环目标未在15秒内完成")
                c.call("action", name="forward")
                time.sleep(1.3)
                s = stopped(c)
                record({"deadman_timeout": "PASS", "reason": s["reason"]})
                c.call("action", name="forward")
                time.sleep(0.2)
                c.call("estop")
                stopped(c, "ESTOP")
                try: c.call("action", name="forward")
                except ValueError: pass
                else: raise RuntimeError("急停锁定失败")
                c.call("reset")
                record({"software_estop_reset": "PASS"})
            record({"final_status": c.call("status")})
    except BaseException as error:
        results["pass"], results["error"] = False, str(error)
        (logs/(name+"_result.json")).write_text(json.dumps(results, ensure_ascii=False, indent=2))
        raise
    finally:
        if worker_pid is not None and proc.poll() is None:
            with Client(cfg["socket"]) as c:
                assert c.call("status")["process_id"] == worker_pid
                c.call("shutdown")
        elif proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=6)
        output.close()
    results["pass"] = True
    (logs/(name+"_result.json")).write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print("HARDWARE_ACCEPTANCE_PASS", name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--motion", action="store_true")
    parser.add_argument("--wheels-supported", action="store_true")
    args = parser.parse_args()
    if args.motion and not args.wheels_supported:
        parser.error("实际架空测试需要 --wheels-supported")
    run(args.motion)
