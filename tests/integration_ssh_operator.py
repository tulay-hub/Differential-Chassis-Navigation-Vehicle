"""Real SSH client/relay acceptance against a remote temporary simulated daemon."""
import argparse
import json
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.transport import SSHClient


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True)
    parser.add_argument("--control-path")
    parser.add_argument("--remote-root", default="/home/norco/car_controller")
    args = parser.parse_args()
    # The supervisor only ever starts --simulate, with a unique socket/config/log.
    script = r'''
import json, pathlib, subprocess, sys, tempfile, time
cfg = json.loads(sys.stdin.readline())
with tempfile.TemporaryDirectory(prefix="car_ssh_accept_") as folder:
    tmp=pathlib.Path(folder)
    cfg["socket"]=str(tmp/"base.sock")
    config=tmp/"base.json"
    config.write_text(json.dumps(cfg))
    with (tmp/"output.txt").open("w+") as output:
        proc=subprocess.Popen(["/usr/bin/python3", "-B", sys.argv[1]+"/scripts/car_base_controller.py",
            "--config",str(config),"daemon","--simulate","--allow-motion","--log",str(tmp/"events.jsonl")],
            stdout=output,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+5
            while not pathlib.Path(cfg["socket"]).exists():
                if proc.poll() is not None or time.monotonic()>deadline:
                    output.seek(0)
                    raise RuntimeError(output.read())
                time.sleep(0.03)
            print(json.dumps({"ready":True,"config":str(config)}),flush=True)
            sys.stdin.readline()
        finally:
            proc.terminate()
            proc.wait(timeout=6)
'''
    ssh = ["ssh", "-T"]
    if args.control_path:
        ssh += ["-S", args.control_path]
    ssh += [args.target, shlex.join(["/usr/bin/python3", "-u", "-c", script, args.remote_root])]
    supervisor = subprocess.Popen(ssh, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    events = []
    try:
        supervisor.stdin.write((ROOT/"config/base_controller.json").read_text().replace("\n", "")+"\n")
        supervisor.stdin.flush()
        ready = json.loads(supervisor.stdout.readline())
        assert ready["ready"]
        def connect():
            return SSHClient(args.target, args.remote_root, ready["config"], args.control_path)
        with connect() as observer, connect() as operator:
            assert observer.call("status")["state"] == "DISABLED"
            operator.call("action", name="forward")
            end = time.monotonic()+0.5
            while time.monotonic()<end:
                operator.call("action", name="forward", continuation=True)
                time.sleep(0.04)
            moving = observer.call("status")
            assert moving["enabled"] and moving["odometry"]["x_m"] > 0
            events.append({"real_ssh_operator_heartbeat": "PASS"})
            operator.process.send_signal(signal.SIGSTOP)
            try:
                deadline = time.monotonic()+4
                while time.monotonic()<deadline:
                    stopped = observer.call("status")
                    if stopped["state"] == "DISABLED":
                        break
                    time.sleep(0.05)
                else:
                    raise AssertionError("Frozen operator did not stop")
                assert stopped["owner"] is None and stopped["physical_target_rpm"] == [0, 0]
                events.append({"frozen_operator_board_relay_stops": "PASS", "reason": stopped["reason"]})
            finally:
                operator.process.send_signal(signal.SIGCONT)
            try:
                operator.call("action", name="forward", continuation=True)
            except (OSError, RuntimeError):
                pass
            else:
                raise AssertionError("Expired SSH session resumed")
            assert observer.call("status")["state"] == "DISABLED"
            events.append({"ssh_resume_rejects_old_motion": "PASS"})
        with connect() as new_operator:
            assert new_operator.call("status")["state"] == "DISABLED"
        events.append({"new_ssh_session_starts_stopped": "PASS"})
    finally:
        supervisor.stdin.write("shutdown\n")
        supervisor.stdin.flush()
        supervisor.stdin.close()
        supervisor.wait(timeout=8)
        supervisor.stdout.close()
    assert supervisor.returncode == 0
    print(json.dumps({"integration": "PASS", "simulation_only": True, "real_ssh": True, "events": events}, ensure_ascii=False))


if __name__ == "__main__":
    run()
