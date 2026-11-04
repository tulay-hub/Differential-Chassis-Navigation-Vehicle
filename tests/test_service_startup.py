import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("ensure_base_service", ROOT/"scripts/ensure_base_service.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StartupTests(unittest.TestCase):
    def status(self, **values):
        return dict({"state": "DISABLED", "allow_motion": False, "owner": None,
                     "process_id": 123, "reason": "等待指令"}, **values)

    def test_missing_service_starts(self):
        self.assertEqual(module.decision(None, True, 0), "start")

    def test_existing_healthy_motion_service_reused(self):
        self.assertEqual(module.decision(self.status(allow_motion=True), True, 123), "reuse")

    def test_watch_does_not_restart_motion_service(self):
        self.assertEqual(module.decision(self.status(allow_motion=True), False, 123), "reuse")

    def test_own_stationary_observer_can_upgrade(self):
        self.assertEqual(module.decision(self.status(), True, 123), "upgrade")

    def test_external_observer_not_killed(self):
        with self.assertRaises(RuntimeError):
            module.decision(self.status(), True, 999)

    def test_fault_and_estop_never_automatically_reset(self):
        for state in ("FAULT", "ESTOP", "OFFLINE"):
            with self.assertRaises(RuntimeError):
                module.decision(self.status(state=state), True, 123)

    def test_owned_but_unsettled_observer_not_replaced(self):
        with self.assertRaises(RuntimeError):
            module.decision(self.status(state="STOPPING"), True, 123)


if __name__ == "__main__":
    unittest.main()
