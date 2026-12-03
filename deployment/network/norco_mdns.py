#!/usr/bin/env python3
"""Publish the H7 web hostname on the vehicle LAN."""

import json
import subprocess
import time


AVAHI_BUS = "org.freedesktop.Avahi"
HOSTNAME = "norco.local"
IPV4 = 0
NO_REVERSE_RECORD = 16


def address_records(interfaces):
    for interface in interfaces:
        if (interface["ifname"] != "eth0" or "UP" not in interface["flags"]
                or interface.get("operstate") == "DOWN"):
            continue
        for entry in interface.get("addr_info", []):
            if (entry.get("family") == "inet" and entry.get("scope") == "global"
                    and entry.get("local") == "192.168.30.66"
                    and entry.get("preferred_life_time", 1) != 0):
                return ((interface["ifindex"], entry["local"]),)
    return ()


def publish(hostname):
    import dbus

    bus = dbus.SystemBus(private=True)
    try:
        server = dbus.Interface(bus.get_object(AVAHI_BUS, "/"), AVAHI_BUS + ".Server")
        group = dbus.Interface(
            bus.get_object(AVAHI_BUS, server.EntryGroupNew(), introspect=False),
            AVAHI_BUS + ".EntryGroup",
        )
        published = ()
        while True:
            current = address_records(
                json.loads(subprocess.check_output(["ip", "-j", "-4", "addr", "show"], timeout=3))
            )
            if current != published:
                group.Reset()
                for index, address in current:
                    group.AddAddress(
                        dbus.Int32(index), dbus.Int32(IPV4),
                        dbus.UInt32(NO_REVERSE_RECORD), hostname, address,
                    )
                if current:
                    group.Commit()
                print(f"{hostname} address records: {current}", flush=True)
                published = current
            elif published and int(group.GetState()) in (3, 4):
                raise RuntimeError(f"Avahi could not publish {hostname}")
            time.sleep(2)
    finally:
        bus.close()


if __name__ == "__main__":
    publish(HOSTNAME)
