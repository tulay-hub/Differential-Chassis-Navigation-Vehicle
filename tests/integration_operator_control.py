"""Real PTY / stdio relay / daemon integration, simulated wheels only."""
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.ipc import Client
from car_base.model import Geometry
from car_base.operator import PRESETS
from integration_base_ipc import wait_idle


def until(predicate, timeout=4):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.025)
    raise AssertionError("Condition timed out")


class Terminal:
    def __init__(self, command):
        self.master, slave = pty.openpty()
        self.process = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave,
                                        start_new_session=True)
        os.close(slave)
        self.output = b""

    def text(self):
        while select.select([self.master], [], [], 0)[0]:
            try:
                chunk = os.read(self.master, 8192)
            except OSError:
                break
            if not chunk:
                break
            self.output += chunk
        return self.output.decode(errors="replace")

    def send(self, key):
        os.write(self.master, key.encode())

    def done(self):
        self.process.wait(timeout=5)
        text = self.text()
        assert self.process.returncode == 0, text
        os.close(self.master)
        return text

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=3)
        try:
            os.close(self.master)
        except OSError:
            pass


def run():
    events = []
    with tempfile.TemporaryDirectory(prefix="car_operator_") as folder:
        tmp = Path(folder)
        cfg = json.loads((ROOT/"config/base_controller.json").read_text())
        cfg["socket"] = str(tmp/"controller.sock")
        conf = tmp/"config.json"
        conf.write_text(json.dumps(cfg))
        base = [sys.executable, "-u", "-B", str(ROOT/"scripts/car_base_controller.py"),
                "--config", str(conf), "--no-save"]
        os.environ.pop("SSH_CONNECTION", None)
        daemon = subprocess.Popen(base+["daemon", "--simulate", "--allow-motion",
                                       "--log", str(tmp/"events.jsonl")],
                                  stdout=subprocess.DEVNULL)
        children = []
        try:
            until(lambda: Path(cfg["socket"]).exists())
            with Client(cfg["socket"]) as observer:
                child = Terminal(base+["action", "forward", "--seconds", "8"])
                children.append(child)
                until(lambda: "运行中" in child.text())
                until(lambda: observer.call("status")["enabled"])
                child.send("h")
                expected = round(Geometry.from_config(cfg).wheel_rpm(PRESETS["h"][1].linear, 0)[0])
                until(lambda: max(observer.call("status")["physical_target_rpm"]) >= expected)
                child.send(" ")
                output = child.done()
                assert "已收到停车确认" in output
                wait_idle(observer)
                events.append({"pty_live_speed_and_space_stop": "PASS"})

                child = Terminal(base+["action", "forward", "--seconds", "8"])
                children.append(child)
                until(lambda: observer.call("status")["enabled"])
                child.send("e")
                child.done()
                assert observer.call("status")["state"] == "ESTOP"
                time.sleep(0.2)
                observer.call("reset")
                events.append({"pty_emergency_stop_latched": "PASS"})

                child = Terminal(base+["distance", "0.5"])
                children.append(child)
                before = until(lambda: observer.call("status").get("goal"))
                child.send("h")
                until(lambda: (observer.call("status").get("goal") or {}).get("speed") == PRESETS["h"][1].linear)
                after = observer.call("status")["goal"]
                assert before["x"] == after["x"] and before["start_time"] == after["start_time"]
                child.send(" ")
                child.done()
                wait_idle(observer)
                events.append({"pty_goal_speed_without_restart": "PASS"})

                child = Terminal(base+["action", "forward", "--seconds", "8"])
                children.append(child)
                until(lambda: observer.call("status")["enabled"])
                observer.call("stop")
                child.done()
                wait_idle(observer)
                time.sleep(0.4)
                assert observer.call("status")["state"] == "DISABLED"
                events.append({"external_stop_no_replay": "PASS"})

                child = Terminal(base+["drive"])
                children.append(child)
                until(lambda: "方向键需重复输入" in child.text())
                for _ in range(12):
                    child.send("w")
                    time.sleep(0.05)
                assert observer.call("status")["state"] == "RUNNING"
                wait_idle(observer)
                child.send("9")
                child.done()
                events.append({"pty_key_silence_stop": "PASS"})

                relay = subprocess.Popen(base+["rpc-stdio"], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True, bufsize=1)
                children.append(relay)
                hello = json.loads(relay.stdout.readline())
                relay.stdin.write(json.dumps({"token": hello["token"], "op": "action", "name": "forward"})+"\n")
                relay.stdin.flush()
                reply = json.loads(relay.stdout.readline())
                assert reply["ok"], reply
                relay.wait(timeout=2)
                assert relay.returncode == 0
                wait_idle(observer)
                events.append({"operator_silence_remote_relay_exits_and_stops": "PASS"})
                relay.stdin.close()
                relay.stdout.close()

                relay = subprocess.Popen(base+["rpc-stdio"], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True, bufsize=1)
                children.append(relay)
                hello = json.loads(relay.stdout.readline())
                request = json.dumps({"token": hello["token"], "op": "action", "name": "forward"})+"\n"
                relay.stdin.write(request)
                relay.stdin.flush()
                assert json.loads(relay.stdout.readline())["ok"]
                relay.stdin.write(request)
                relay.stdin.flush()
                relay.wait(timeout=2)
                wait_idle(observer)
                events.append({"replayed_transport_request_rejected": "PASS"})
                relay.stdin.close()
                relay.stdout.close()

                relay = subprocess.Popen(base+["rpc-stdio"], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True, bufsize=1)
                children.append(relay)
                hello = json.loads(relay.stdout.readline())
                relay.stdin.write(json.dumps({"token": hello["token"], "op": "action", "name": "forward"})+"\n")
                relay.stdin.flush()
                reply = json.loads(relay.stdout.readline())
                relay.send_signal(signal.SIGSTOP)
                time.sleep(0.45)
                wait_idle(observer)
                relay.stdin.write(json.dumps({"token": reply["token"], "op": "action", "name": "forward"})+"\n")
                relay.stdin.flush()
                relay.send_signal(signal.SIGCONT)
                relay.wait(timeout=2)
                assert observer.call("status")["state"] == "DISABLED"
                events.append({"frozen_relay_and_stale_backlog_no_resume": "PASS"})
                relay.stdin.close()
                relay.stdout.close()

                before = observer.call("status")
                watched = subprocess.run(base+["watch", "--seconds", "0.5"], capture_output=True, text=True, timeout=4)
                assert watched.returncode == 0 and "实际" in watched.stdout
                assert observer.call("status")["owner"] == before["owner"] is None
                events.append({"watch_observes_without_control_ownership": "PASS"})
                child = Terminal(base+["watch"])
                children.append(child)
                until(lambda: "实际" in child.text())
                child.send("q")
                child.done()
                assert observer.call("status")["owner"] is None
                events.append({"pty_watch_q_exits_without_motion": "PASS"})
        finally:
            for child in children:
                if isinstance(child, Terminal):
                    child.close()
                elif child.poll() is None:
                    child.send_signal(signal.SIGCONT)
                    child.terminate()
                    child.wait(timeout=3)
            daemon.terminate()
            daemon.wait(timeout=6)
    print(json.dumps({"integration": "PASS", "simulation_only": True, "events": events}, ensure_ascii=False))


if __name__ == "__main__":
    run()
