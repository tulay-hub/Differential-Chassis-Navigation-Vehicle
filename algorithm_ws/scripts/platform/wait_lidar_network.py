#!/usr/bin/env python3
"""Wait for configured Livox host addresses; never alter network settings."""
import argparse
import ipaddress
import json
from pathlib import Path
import subprocess
import time


def host_addresses(config):
    addresses=set()
    for value in config.values():
        if not isinstance(value,dict):
            continue
        entries=value.get('host_net_info',[])
        if isinstance(entries,dict):
            entries=[entries]
        for entry in entries:
            addresses.add(str(ipaddress.IPv4Address(entry['host_ip'])))
    if not addresses:
        raise ValueError('No configured Livox host IPv4 addresses')
    return addresses


def ready_addresses(interfaces):
    return {entry['local'] for interface in interfaces if interface.get('operstate')=='UP'
            for entry in interface.get('addr_info',[]) if entry.get('family')=='inet'}


def wait_for_addresses(expected, timeout=30., interval=.2):
    deadline=time.monotonic()+timeout
    consecutive=0
    last_report=-10.
    while time.monotonic()<deadline:
        try:
            result=subprocess.run(['ip','-j','-4','address','show'],check=True,
                                  capture_output=True,text=True,timeout=2)
            present=ready_addresses(json.loads(result.stdout))
            missing=expected-present
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            missing=expected
            if time.monotonic()-last_report>=5:
                print('Waiting for lidar host network: '+str(error),flush=True)
                last_report=time.monotonic()
        consecutive=consecutive+1 if not missing else 0
        if consecutive>=3:
            print('Lidar host network ready: '+', '.join(sorted(expected)),flush=True)
            return True
        if missing and time.monotonic()-last_report>=5:
            print('Waiting for lidar host addresses: '+', '.join(sorted(missing)),flush=True)
            last_report=time.monotonic()
        time.sleep(interval)
    print('Lidar host network readiness timed out',flush=True)
    return False


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',required=True,type=Path)
    parser.add_argument('--timeout',type=float,default=30.)
    args=parser.parse_args()
    if not 0<args.timeout<=35:
        parser.error('timeout must be between 0 and 35 seconds')
    raise SystemExit(0 if wait_for_addresses(host_addresses(json.loads(args.config.read_text())),args.timeout) else 1)


if __name__=='__main__':
    main()
