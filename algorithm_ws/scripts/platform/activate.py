#!/usr/bin/env python3
"""Checked one-time migration of idle gateway/telemetry; rolls back on failure."""
import json
import math
import os
from pathlib import Path
import subprocess
import time
from car_base.h7_gateway_client import GatewayClient
from car_base.ipc import Client
from car_base.model import load_config

ROOT = Path(os.environ['H7_PLATFORM_ROOT'])
OLD = ['h7-web-gateway.service', 'car-navigation-view.service']
NEW = ['h7-platform.service', 'h7-platform-telemetry.service']

def systemctl(*args, check=True):
    return subprocess.run(['sudo', '-n', 'systemctl', *args], check=check,
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=65)

def main():
    cfg = load_config(str(Path(os.environ['H7_CAR_ROOT'])/'config/base_controller.json'))
    activity = GatewayClient().call('activity')
    status = GatewayClient().call('status')
    if any(activity.get(k) for k in ['active_job', 'operation_job', 'unresolved']):
        raise SystemExit('Finish the active web operation before migration')
    if any(status.get('managed_processes', {}).values()):
        raise SystemExit('The old gateway still owns running algorithm processes')
    with Client(cfg['socket']) as client:
        for _ in range(10):
            s = client.call('status')
            age = s.get('feedback_age_s')
            speeds = s.get('physical_feedback_rpm')
            if (s.get('state') != 'DISABLED' or s.get('owner') is not None
                or type(age) not in (float, int) or not 0 <= age <= .3
                or not isinstance(speeds, list) or len(speeds) != 2
                or any(type(v) not in (float, int) or not math.isfinite(v) or abs(v) > .2 for v in speeds)):
                raise SystemExit('Chassis is not confirmed stationary with fresh feedback')
            time.sleep(.1)
    baseline = ROOT/'baseline'/time.strftime('platform_migration_%Y%m%d_%H%M%S')
    baseline.mkdir(exist_ok=False)
    before = {'gateway_status': status, 'activity': activity, 'services': {}}
    for name in OLD + NEW:
        enabled = subprocess.run(['systemctl', 'is-enabled', name], text=True, capture_output=True).stdout.strip()
        active = subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0
        before['services'][name] = {'enabled': enabled, 'active': active}
        unit = subprocess.run(['systemctl', 'cat', name], text=True, capture_output=True)
        (baseline/(name+'.before')).write_text(unit.stdout)
    (baseline/'before.json').write_text(json.dumps(before, indent=2))
    try:
        systemctl('disable', *OLD)
        systemctl('stop', OLD[0], OLD[1])
        systemctl('enable', 'h7-platform.target', *NEW)
        systemctl('start', 'h7-platform.target')
        end = time.monotonic()+30
        cache = Path('/run/norco-navigation-view/status.json')
        while time.monotonic() < end:
            try:
                new = GatewayClient(timeout=3).call('status')
                if (new.get('platform', {}).get('root') == str(ROOT)
                    and cache.is_file() and time.time()-cache.stat().st_mtime < 3):
                    break
            except (OSError, RuntimeError):
                pass
            time.sleep(.5)
        else:
            raise RuntimeError('New gateway or telemetry did not become ready within 30 seconds')
        for name in NEW:
            if subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode:
                raise RuntimeError('Service not active: '+name)
        if not cache.is_file() or time.time()-cache.stat().st_mtime > 3:
            raise RuntimeError('New telemetry cache is not fresh')
        report = {'status': new, 'telemetry_cache_age_s': time.time()-cache.stat().st_mtime,
                  'services': {n: 'active' for n in NEW}, 'passed': True}
        result = ROOT/'validation/platform_20261030/activation.json'
        result.parent.mkdir(parents=True, exist_ok=True)
        result.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps(report, ensure_ascii=False), flush=True)
    except BaseException:
        systemctl('stop', 'h7-platform.target', *NEW, check=False)
        systemctl('disable', 'h7-platform.target', *NEW, check=False)
        for name in OLD:
            original = before['services'][name]
            if original['enabled'] == 'enabled':
                systemctl('enable', name, check=False)
            if original['active']:
                systemctl('start', name, check=False)
        raise

if __name__ == '__main__':
    main()

