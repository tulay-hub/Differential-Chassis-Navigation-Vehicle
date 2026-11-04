"""Isolated simulated daemon/web fixture; never opens the real serial port."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.web_server import password_record


class Simulation:
    def __init__(self, port=0, hosts=None):
        self.port = port
        self.hosts = hosts or ["127.0.0.1"]
        self.folder = tempfile.TemporaryDirectory(prefix="car_web_test_")
        self.tmp = Path(self.folder.name)
        self.cfg = json.loads((ROOT/"config/base_controller.json").read_text())
        self.cfg["socket"] = str(self.tmp/"base.sock")
        self.config = self.tmp/"base.json"
        self.config.write_text(json.dumps(self.cfg))
        self.auth = self.tmp/"web_auth.json"
        self.password = "simulation-only"
        self.auth.write_text(json.dumps(password_record(self.password)))
        self.web = self.daemon = None
        self.output = (self.tmp/"output.log").open("w+")
        self.web_output = (self.tmp/"web.log").open("w+")

    def __enter__(self):
        self.daemon = subprocess.Popen([sys.executable, "-u", "-B", str(ROOT/"scripts/car_base_controller.py"),
            "--config", str(self.config), "daemon", "--simulate", "--allow-motion",
            "--log", str(self.tmp/"events.jsonl")], stdout=self.output, stderr=subprocess.STDOUT)
        deadline = time.monotonic()+5
        while not Path(self.cfg["socket"]).exists():
            assert self.daemon.poll() is None, "Simulated daemon startup failed"
            assert time.monotonic()<deadline
            time.sleep(0.025)
        self.web = subprocess.Popen([sys.executable, "-u", "-B", str(getattr(self,"web_entrypoint",ROOT/"scripts/car_base_web.py")),
            "--config", str(self.config), "--auth", str(self.auth), "--navigation-cache",str(self.tmp/'navigation'),"--map-store",str(self.tmp/'maps'),"--map-export-dir",str(self.tmp/'map_files'), *[part for host in self.hosts for part in ("--host",host)], "--port", str(self.port)],
            stdout=self.web_output, stderr=subprocess.STDOUT)
        deadline = time.monotonic()+5
        while time.monotonic()<deadline:
            self.web_output.seek(0)
            for line in self.web_output.readlines():
                try:
                    event=json.loads(line)
                except ValueError:
                    continue
                if event.get("event")=="web_ready":
                    self.port = event["port"]
                    self.url = "http://127.0.0.1:"+str(self.port)
                    return self
            assert self.web.poll() is None, self.web_output.read()
            time.sleep(0.025)
        raise AssertionError("Web startup timed out")

    def __exit__(self, *args):
        for process in (self.web, self.daemon):
            if process is not None and process.poll() is None:
                process.send_signal(signal.SIGCONT)
                process.terminate()
                process.wait(timeout=8)
        if args[0]:
            for stream in (self.output, self.web_output):
                stream.seek(0)
                print(stream.read()[-4000:])
        self.output.close()
        self.web_output.close()
        self.folder.cleanup()
