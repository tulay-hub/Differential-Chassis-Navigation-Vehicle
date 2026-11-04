import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

path=Path(__file__).resolve().parents[1]/"deployment/network/car_hotspot_network.py"
spec=importlib.util.spec_from_file_location("hotspot_network",path)
network=importlib.util.module_from_spec(spec)
spec.loader.exec_module(network)


class HotspotStartupTests(unittest.TestCase):
    def test_waits_for_interface_before_activation(self):
        now=[0]
        def sleep(seconds):now[0]+=seconds
        results=[SimpleNamespace(returncode=0,stdout="20 (unavailable)",stderr=""),
                 SimpleNamespace(returncode=0,stdout="30 (disconnected)",stderr=""),
                 SimpleNamespace(returncode=0,stdout="",stderr="")]
        with patch.object(network,"connected",return_value=False), \
             patch.object(network.time,"monotonic",side_effect=lambda:now[0]), \
             patch.object(network.time,"sleep",side_effect=sleep), \
             patch.object(network.subprocess,"run",side_effect=results) as run:
            self.assertTrue(network.activate_uplink())
            up=[call.args[0] for call in run.call_args_list if "up" in call.args[0]]
            self.assertEqual(len(up),1)
            self.assertEqual(up[0][-1],"p2p0")
            self.assertGreaterEqual(now[0],2)

    def test_unavailable_uplink_wait_is_bounded(self):
        now=[0]
        def sleep(seconds):now[0]+=seconds
        result=SimpleNamespace(returncode=0,stdout="20 (unavailable)",stderr="")
        with patch.object(network,"connected",return_value=False), \
             patch.object(network.time,"monotonic",side_effect=lambda:now[0]), \
             patch.object(network.time,"sleep",side_effect=sleep), \
             patch.object(network.subprocess,"run",return_value=result):
            self.assertFalse(network.activate_uplink())
            self.assertLessEqual(now[0],37)

    def test_realigning_uplink_restarts_existing_ap(self):
        with patch.object(network,"connected",side_effect=[False,True,False]), \
             patch.object(network,"activate_uplink",return_value=True), \
             patch.object(network,"apply_nat") as nat, \
             patch.object(network.subprocess,"run") as run:
            network.start()
            self.assertEqual([call.args[0][-2:] for call in run.call_args_list],
                             [["down",network.HOTSPOT],["ifname","wlan0"]])
            nat.assert_called_once()

    def test_aligned_active_ap_is_preserved(self):
        with patch.object(network,"connected",side_effect=[True,True]), \
             patch.object(network,"activate_uplink",return_value=True), \
             patch.object(network,"apply_nat") as nat, \
             patch.object(network.subprocess,"run") as run:
            network.start()
            run.assert_not_called()
            nat.assert_called_once()
