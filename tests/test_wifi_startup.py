from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base import wifi


def result(code=0, text="", error=""):
    return SimpleNamespace(returncode=code, stdout=text, stderr=error)


class WifiStartupTests(unittest.TestCase):
    def test_explicit_company_or_wired_target_never_switches_wifi(self):
        with patch.object(wifi, "_run") as run:
            for target in ("norco@10.10.24.97", "norco@192.168.30.66"):
                self.assertFalse(wifi.ensure_hotspot_wifi(target)["changed"])
            run.assert_not_called()

    @patch("car_base.wifi.shutil.which", return_value="/usr/bin/nmcli")
    def test_connected_hotspot_never_reconnects(self, _):
        with patch.object(wifi, "_profiles", return_value=["hotspot"]), patch.object(wifi, "_ssid", return_value=wifi.SSID), patch.object(wifi, "_run") as run:
            self.assertEqual(wifi.ensure_hotspot_wifi("norco@192.168.66.1")["reason"], "already_connected")
            run.assert_not_called()

    @patch("car_base.wifi.shutil.which", return_value="/usr/bin/nmcli")
    def test_saved_profile_is_activated_without_password_read(self, _):
        with patch.object(wifi, "_profiles", side_effect=[["company"], ["company", "hotspot"], ["hotspot"]]), patch.object(wifi, "_ssid", side_effect=lambda identity: wifi.SSID if identity == "hotspot" else "Company"), patch.object(wifi, "_run", return_value=result()) as run:
            self.assertTrue(wifi.ensure_hotspot_wifi("norco@192.168.66.1", "/nonexistent")["changed"])
            run.assert_called_once_with("--wait", "25", "connection", "up", "uuid", "hotspot", timeout=30)

    @patch("car_base.wifi.shutil.which", return_value="/usr/bin/nmcli")
    def test_connection_failure_restores_previous_wifi(self, _):
        with patch.object(wifi, "_profiles", side_effect=[["company"], ["hotspot"]]), patch.object(wifi, "_ssid", side_effect=lambda identity: wifi.SSID if identity == "hotspot" else "Company"), patch.object(wifi, "_run", side_effect=[result(10, error="not available"), result()]) as run:
            with self.assertRaisesRegex(RuntimeError, "连接失败"):
                wifi.ensure_hotspot_wifi("norco@192.168.66.1")
            self.assertEqual(run.call_args.args, ("--wait", "15", "connection", "up", "uuid", "company"))

    @patch("car_base.wifi.shutil.which", return_value="/usr/bin/nmcli")
    def test_missing_credentials_does_not_interrupt_current_wifi(self, _):
        with patch.object(wifi, "_profiles", return_value=["company"]), patch.object(wifi, "_ssid", return_value="Company"), patch.object(wifi, "_run") as run:
            with self.assertRaisesRegex(RuntimeError, "尚未保存"):
                wifi.ensure_hotspot_wifi("norco@192.168.66.1", "/nonexistent")
            run.assert_not_called()

    def test_non_networkmanager_system_can_use_manual_connection(self):
        with patch("car_base.wifi.shutil.which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "--no-auto-wifi"):
                wifi.ensure_hotspot_wifi("norco@192.168.66.1")


if __name__ == "__main__":
    unittest.main()
