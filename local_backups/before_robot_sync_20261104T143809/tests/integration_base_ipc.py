"""Real subprocess/socket integration in ideal encoder simulation, no hardware access."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.ipc import Client


def wait_idle(client, timeout=5):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        s = client.call("status")
        assert s["state"] not in ("FAULT", "ESTOP"), s
        if s["state"] == "DISABLED":
            assert not s["enabled"]
            assert s["physical_target_rpm"] == [0, 0]
            return s
        time.sleep(0.06)
    raise AssertionError("Stop verification timed out")


def run():
    events = []
    with tempfile.TemporaryDirectory(prefix="car_ipc_") as folder:
        tmp = Path(folder)
        cfg = json.loads((ROOT/"config/base_controller.json").read_text())
        cfg["socket"] = str(tmp/"controller.sock")
        conf = tmp/"config.json"
        conf.write_text(json.dumps(cfg))
        with (tmp/"output.txt").open("w+") as output:
            proc = subprocess.Popen([sys.executable, "-B", str(ROOT/"scripts/car_base_controller.py"),
                                     "--config", str(conf), "daemon", "--simulate", "--allow-motion",
                                     "--run-seconds", "60", "--log", str(tmp/"events.jsonl")],
                                    stdout=output, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic()+5
                while not Path(cfg["socket"]).exists() and time.monotonic() < deadline:
                    assert proc.poll() is None, "Daemon startup failed"
                    time.sleep(0.03)
                with Client(cfg["socket"]) as a, Client(cfg["socket"]) as b:
                    initial = a.call("status")
                    assert initial["state"] == "DISABLED"
                    for action in ["forward", "backward", "spin_left", "spin_right", "arc_left", "arc_right"]:
                        a.call("action", name=action)
                        try:
                            b.call("velocity", v=0.02, w=0)
                        except ValueError:
                            pass
                        else:
                            raise AssertionError("Second owner was allowed to take over")
                        end = time.monotonic()+0.45
                        while time.monotonic() < end:
                            a.call("action", name=action)
                            time.sleep(0.08)
                        a.call("stop")
                        stopped = wait_idle(a)
                        events.append({"action": action, "stopped": stopped["state"]})
                    for kind, value, speed in [("distance", 0.04, 0.03), ("angle", math.radians(15), 0.15)]:
                        a.call("goal", kind=kind, value=value, speed=speed)
                        deadline = time.monotonic()+12
                        while time.monotonic() < deadline:
                            s = a.call("status")
                            assert s["state"] != "FAULT", s
                            if s["state"] == "DISABLED" and s["goal_result"]:
                                assert s["goal_result"]["completed"], s
                                events.append({"goal": kind, **s["goal_result"]})
                                break
                            if s["state"] == "RUNNING":
                                a.call("heartbeat")
                            time.sleep(0.08)
                        else:
                            raise AssertionError("Goal timed out")
                    a.call("action", name="forward")
                    time.sleep(1.2)
                    wait_idle(a)
                    events.append({"deadman_timeout": "PASS"})
                    with Client(cfg["socket"]) as c:
                        c.call("action", name="forward")
                        time.sleep(0.2)
                    wait_idle(a)
                    events.append({"disconnect_stop": "PASS"})
                    a.call("action", name="forward")
                    time.sleep(0.2)
                    assert b.call("estop")["state"] == "ESTOP"
                    time.sleep(0.2)
                    try:
                        a.call("action", name="forward")
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("ESTOP did not latch")
                    assert b.call("reset")["state"] == "DISABLED"
                    events.append({"estop_reset": "PASS"})
                    menu = subprocess.run([sys.executable, "-B", str(ROOT/"scripts/car_base_controller.py"),
                                           "--config", str(conf), "--no-save", "menu"],
                                          input="v\n0.05\n0.1\n1\n0.5\n9\n", text=True,
                                          capture_output=True, timeout=8,
                                          env={k: v for k, v in os.environ.items() if k != "SSH_CONNECTION"})
                    assert menu.returncode == 0, menu.stdout+menu.stderr
                    assert "0.05 m/s" in menu.stdout and "已收到停车确认" in menu.stdout
                    wait_idle(a)
                    events.append({"adjustable_menu_speed": "PASS", "configured_linear_mps": 0.05})
            except BaseException:
                output.seek(0)
                print(output.read()[-5000:])
                raise
            finally:
                proc.terminate()
                proc.wait(timeout=6)
    print(json.dumps({"integration": "PASS", "simulation_only": True, "events": events}, ensure_ascii=False))


if __name__ == "__main__":
    run()
