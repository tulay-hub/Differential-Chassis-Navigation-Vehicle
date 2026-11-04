#!/usr/bin/env python3
"""Boot-time AP/STA and scoped legacy NAT for the Norco kernel."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys

UPLINK = "norco-car-uplink-24g"
HOTSPOT = "norco-car-hotspot"
RULES = [
    ("nat", ["POSTROUTING", "-s", "192.168.66.0/24", "-o", "p2p0", "-j", "MASQUERADE"]),
    ("filter", ["FORWARD", "-i", "wlan0", "-o", "p2p0", "-s", "192.168.66.0/24", "-j", "ACCEPT"]),
    ("filter", ["FORWARD", "-i", "p2p0", "-o", "wlan0", "-d", "192.168.66.0/24",
                "-m", "conntrack", "--ctstate", "RELATED,ESTABLISHED", "-j", "ACCEPT"]),
]


def connected(device, profile):
    result = subprocess.run(["nmcli", "-g", "GENERAL.CONNECTION", "device", "show", device],
                            capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() == profile


def apply_nat(remove=False):
    with Path("/run/norco-car-hotspot-nat.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not remove:
            result = subprocess.run(["ip", "-j", "-4", "addr", "show", "dev", "wlan0"],
                                    capture_output=True, text=True, check=True)
            addresses = [a["local"] for d in json.loads(result.stdout) for a in d.get("addr_info", [])]
            if "192.168.66.1" not in addresses:
                return
            Path("/proc/sys/net/ipv4/ip_forward").write_text("1\n")
        for table, rule in RULES:
            prefix = ["/usr/sbin/iptables-legacy", "-w", "5", "-t", table]
            found = subprocess.run(prefix+["-C"]+rule, capture_output=True).returncode == 0
            if remove and found:
                subprocess.run(prefix+["-D"]+rule, check=True)
            elif not remove and not found:
                subprocess.run(prefix+["-A"]+rule, check=True)


def start():
    if not connected("p2p0", UPLINK):
        result = subprocess.run(["nmcli", "--wait", "25", "connection", "up", UPLINK, "ifname", "p2p0"],
                                capture_output=True, text=True)
        if result.returncode:
            print("Company uplink unavailable; trying local hotspot anyway: "+result.stderr, file=sys.stderr)
    if not connected("wlan0", HOTSPOT):
        subprocess.run(["nmcli", "--wait", "25", "connection", "up", HOTSPOT, "ifname", "wlan0"], check=True)
    apply_nat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("start", "nat", "stop"))
    args = parser.parse_args()
    if args.operation == "start":
        start()
    elif args.operation == "nat":
        apply_nat()
    else:
        if connected("wlan0", HOTSPOT):
            subprocess.run(["nmcli", "--wait", "10", "connection", "down", HOTSPOT], check=True)
        apply_nat(remove=True)


if __name__ == "__main__":
    main()
