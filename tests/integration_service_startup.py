"""On-board transient service acceptance, always simulated and isolated."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run():
    unit = "car-base-startup-test-"+str(os.getpid())
    with tempfile.TemporaryDirectory(prefix="car_startup_test_") as folder:
        tmp = Path(folder)
        cfg = json.loads((ROOT/"config/base_controller.json").read_text())
        cfg["socket"] = str(tmp/"base.sock")
        config = tmp/"base.json"
        config.write_text(json.dumps(cfg))
        base = ["sudo", "-n", "/usr/bin/python3", "-B", str(ROOT/"scripts/ensure_base_service.py"),
                "--simulate", "--config", str(config), "--unit", unit]
        try:
            observed = json.loads(subprocess.check_output(base+["--observe"], text=True))
            assert observed["action"] == "start" and not observed["status"]["allow_motion"]
            motion = json.loads(subprocess.check_output(base, text=True))
            assert motion["action"] == "upgrade" and motion["status"]["allow_motion"]
            assert not motion["status"]["enabled"]
            again = json.loads(subprocess.check_output(base, text=True))
            assert again["action"] == "reuse"
            assert motion["status"]["process_id"] == again["status"]["process_id"]
            assert again["status"]["physical_target_rpm"] == [0, 0]
        finally:
            subprocess.run(["sudo", "-n", "systemctl", "stop", unit], capture_output=True)
    print(json.dumps({"integration": "PASS", "simulation_only": True,
                      "events": ["automatic_observer_start", "safe_motion_mode_upgrade",
                                 "repeated_start_reuses_process", "startup_never_enables"]}))


if __name__ == "__main__":
    run()
