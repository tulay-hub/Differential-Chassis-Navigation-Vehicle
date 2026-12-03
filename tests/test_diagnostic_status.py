import json
import tempfile
import unittest
from pathlib import Path

from car_base.diagnostic_status import diagnostic_snapshot, router_wifi_snapshot


class DiagnosticStatusTests(unittest.TestCase):
    def test_fresh_inputs_and_idle_command_are_reported_without_a_fault(self):
        value = {
            "generated_mono_s": 10, "checks": [{"id": "localization", "ok": True, "age_s": .05}],
            "safety": {"inputs_ready": True, "command_fresh": False,
                       "reason": "command_idle_or_stale", "age_s": .02,
                       "source_ages_s": {"front": .1, "rear": .1, "camera": .1}, "output": [0, 0, 0]},
        }
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "status.json").write_text(json.dumps(value))
            result = diagnostic_snapshot(folder, {"status": {"owner": None, "state": "DISABLED"}},
                                         {"available": True, "readiness": {"can_send_goal": True}}, now=10.1)
            self.assertTrue(result["localization"]["available"])
            self.assertEqual(result["speed_protection"]["state"], "idle")
            self.assertTrue(all(row["state"] == "fresh" for row in result["perception"]))
            old = diagnostic_snapshot(folder, {}, {}, now=20)
            self.assertFalse(old["available"])
            self.assertEqual(old["speed_protection"]["state"], "unavailable")

    def test_task_step_and_owner_are_read_only_projections(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "status.json").write_text(json.dumps({"generated_mono_s": 10}))
            result = diagnostic_snapshot(
                folder, {"status": {"owner": "bridge"}}, {"active_job": "job-1"},
                {"state": "WAITING_OPERATOR", "point_index": 2, "point_count": 4}, now=10.1,
            )
        self.assertEqual(result["control"]["mode"], "navigation")
        self.assertEqual(result["navigation"]["point_index"], 2)

    def test_wifi_secrets_require_a_fresh_valid_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "wifi.json")
            self.assertFalse(router_wifi_snapshot(path, now=10)["available"])
            value = {"state": "online", "observed_monotonic": 10, "radios": [
                {"band": band, "ssid": "car", "password": "fixture-only"}
                for band in ("2.4GHz", "5GHz")
            ]}
            path.write_text(json.dumps(value))
            self.assertTrue(router_wifi_snapshot(path, now=20)["available"])
            self.assertEqual(router_wifi_snapshot(path, now=200)["radios"], [])
            value["radios"][0]["password"] = None
            path.write_text(json.dumps(value))
            self.assertFalse(router_wifi_snapshot(path, now=20)["available"])


if __name__ == "__main__":
    unittest.main()
