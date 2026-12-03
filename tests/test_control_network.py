from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
records = runpy.run_path(str(ROOT / "deployment/network/norco_mdns.py"))["address_records"]
arp = runpy.run_path(str(ROOT / "deployment/network/91-car-control-arp"))


def interface(name, index, addresses, up=True):
    return {"ifname": name, "ifindex": index, "flags": ["UP"] if up else [],
            "addr_info": [{"family": "inet", "scope": "global", "local": address,
                          "prefixlen": 24, "preferred_life_time": 1} for address in addresses]}


class ControlNetworkTests(unittest.TestCase):
    def test_publishes_only_fixed_vehicle_lan_address(self):
        state = [interface("p2p0", 7, ["10.10.24.137"]),
                 interface("eth0", 4, ["192.168.30.66", "192.168.30.134", "192.168.1.50"]),
                 interface("wlan0", 6, ["192.168.66.1"])]
        self.assertEqual(records(state), ((4, "192.168.30.66"),))
        self.assertEqual(records(state[1:]), ((4, "192.168.30.66"),))

    def test_interface_down_or_address_missing_does_not_publish_another_address(self):
        uplink = interface("p2p0", 7, ["10.10.24.137"])
        wired = interface("eth0", 4, ["192.168.30.134"])
        self.assertEqual(records([uplink, wired]), ())
        wired = interface("eth0", 4, ["192.168.30.66"], up=False)
        self.assertEqual(records([uplink, wired]), ())
        wired = interface("eth0", 4, ["192.168.30.66"])
        wired["operstate"] = "DOWN"
        self.assertEqual(records([uplink, wired]), ())

    def test_arp_settings_match_hardware_instead_of_interface_number(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, mac in (("eth9", "10:0c:29:01:b1:34"), ("eth2", "10:0c:29:01:b1:35")):
                (root / "sys" / name).mkdir(parents=True)
                (root / "sys" / name / "address").write_text(mac)
                (root / "proc" / name).mkdir(parents=True)
                for setting in ("arp_ignore", "arp_announce"):
                    (root / "proc" / name / setting).write_text("0\n")
                arp["apply"](name, "up", root / "sys", root / "proc")
            self.assertEqual((root / "proc/eth9/arp_ignore").read_text(), "1\n")
            self.assertEqual((root / "proc/eth9/arp_announce").read_text(), "2\n")
            self.assertEqual((root / "proc/eth2/arp_ignore").read_text(), "0\n")


if __name__ == "__main__":
    unittest.main()
