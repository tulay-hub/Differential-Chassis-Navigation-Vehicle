#!/usr/bin/env python3
"""Migrate idle legacy sensor processes to the exclusive platform units."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
sys.path.insert(0, '/home/norco/car_controller')
from car_base.h7_gateway_client import GatewayClient
from car_base.ipc import Client
from car_base.model import load_config

ROOT = Path('/home/norco/algorithm_ws')
OLD = ['h7-web-gateway.service', 'car-navigation-view.service', 'car-lidar-frames.service',
       'car-raw-encoder-odom.service', 'car-encoder-imu-fusion.service']
INPUTS = ['h7-platform-odometry.service', 'h7-platform-lidar.service',
          'h7-platform-fusion.service', 'h7-platform-scan.service']

def ctl(*args, check=True):
    r = subprocess.run(['sudo', '-n', 'systemctl', *args], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=80)
    if check and r.returncode:
        raise RuntimeError(r.stdout)
    return r

def legacy_processes():
    names = {'livox_ros_driver2_node', 'dual_fusion_cpp', 'pointcloud_to_laserscan_node',
             'async_slam_toolbox_node', 'sync_slam_toolbox_node', 'cartographer_node',
             'cartographer_occupancy_grid_node', 'amcl', 'map_server', 'controller_server',
             'planner_server', 'bt_navigator', 'velocity_smoother', 'lifecycle_manager', 'rviz2'}
    found = {}
    for p in Path('/proc').iterdir():
        if not p.name.isdigit(): continue
        try:
            args = p.joinpath('cmdline').read_bytes().split(b'\0')
            args = [a.decode(errors='replace') for a in args if a]
            if not args or Path(args[0]).name not in names: continue
            env = p.joinpath('environ').read_bytes().split(b'\0')
            domains = [v for v in env if v.startswith(b'ROS_DOMAIN_ID=')]
            if domains and domains != [b'ROS_DOMAIN_ID=0']: continue
            found[int(p.name)] = args
        except OSError: pass
    return found

def parked():
    activity = GatewayClient().call('activity')
    if any(activity.values()): raise RuntimeError('Finish the current web operation first')
    cfg = load_config('/home/norco/car_controller/config/base_controller.json')
    with Client(cfg['socket']) as client:
        for _ in range(10):
            s = client.call('status')
            speeds = s.get('physical_feedback_rpm')
            age = s.get('feedback_age_s')
            if (s.get('state') != 'DISABLED' or s.get('owner') is not None
                or type(age) not in (int, float) or not 0 <= age <= .3
                or not isinstance(speeds, list) or len(speeds) != 2
                or any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > .2 for v in speeds)):
                raise RuntimeError('Chassis is not confirmed stationary')
            time.sleep(.1)

def main():
    parked()
    backup = Path((ROOT/'validation/exclusive_migration/backup_path.txt').read_text())
    before = {'legacy_processes': legacy_processes(), 'services': {}}
    for unit in OLD + INPUTS + ['h7-platform.service', 'h7-platform-telemetry.service', 'h7-platform.target', 'car-web-controller.service']:
        r = subprocess.run(['systemctl', 'cat', unit], capture_output=True, text=True)
        (backup/(unit+'.unit')).write_text(r.stdout)
        before['services'][unit] = {
            'active': subprocess.run(['systemctl', 'is-active', '--quiet', unit]).returncode == 0,
            'enabled': subprocess.run(['systemctl', 'is-enabled', unit], capture_output=True, text=True).stdout.strip()}
    (backup/'before_services.json').write_text(json.dumps(before, indent=2))
    expected = json.loads((ROOT/'integrations/web_console/baseline.sha256.json').read_text())
    for name, digest in expected.items():
        path = Path('/home/norco/car_controller')/name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError('Web source changed: '+name)
        dest = backup/'web_original'/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
    print('CHECKS_PASSED', flush=True)
    ctl('stop', 'h7-platform.target', 'h7-platform.service', 'h7-platform-telemetry.service')
    ctl('stop', *OLD)
    ctl('disable', *OLD, check=False)
    old = legacy_processes()
    for pid in old:
        try: os.kill(pid, signal.SIGINT)
        except ProcessLookupError: pass
    until = time.monotonic()+15
    while legacy_processes() and time.monotonic() < until: time.sleep(.25)
    for pid in legacy_processes():
        try: os.kill(pid, signal.SIGTERM)
        except ProcessLookupError: pass
    time.sleep(1)
    if legacy_processes(): raise RuntimeError('A legacy ROS process did not stop')
    for name in expected:
        shutil.copy2(ROOT/'integrations/web_console'/name, Path('/home/norco/car_controller')/name)
    bashrc = Path('/home/norco/.bashrc')
    text = bashrc.read_text()
    block = '# Livox ROS2 workspace\nif [ -f "$HOME/ros2_ws/install/local_setup.bash" ]; then\n    source "$HOME/ros2_ws/install/local_setup.bash"\nfi'
    text = text.replace(block, '# Legacy Livox overlay retired; platform wrappers select the unified workspace.')
    if '# Unified H7 algorithm workspace' not in text:
        text += '\n# Unified H7 algorithm workspace\nif [ -f "$HOME/algorithm_ws/install/local_setup.bash" ]; then\n    source "$HOME/algorithm_ws/install/local_setup.bash"\nfi\n'
    bashrc.write_text(text)
    retired = ['start_driver.sh', 'start_fusion.sh', 'start_scan.sh', 'start_mapping.sh',
               'start_localization.sh', 'start_navigation.sh', 'start_localization_inputs.sh']
    for name in retired:
        path = Path('/home/norco/h7_mapping_ws/scripts')/name
        if not path.is_file(): continue
        dest = backup/'retired_scripts'/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        path.write_text('#!/usr/bin/env bash\necho "This legacy entry point is retired. Use /home/norco/algorithm_ws/scripts/platform/ctl.sh or norco.local:8080." >&2\nexit 2\n')
    run = Path('/home/norco/cartographer_ws/run.sh')
    if run.is_file():
        shutil.copy2(run, backup/'cartographer_run.sh')
        run.write_text('#!/usr/bin/env bash\necho "Legacy Cartographer startup retired. Use the unified SLAM Toolbox platform via norco.local:8080." >&2\nexit 2\n')
    subprocess.run(['bash', str(ROOT/'scripts/platform/install_services.sh')], check=True)
    ctl('enable', 'h7-platform.target', 'h7-platform.service', 'h7-platform-telemetry.service', *INPUTS)
    ctl('start', 'h7-platform.target')
    ctl('restart', 'car-web-controller.service')
    until = time.monotonic()+60
    last = None
    while time.monotonic() < until:
        try:
            last = GatewayClient(timeout=5).call('status')
            if last['readiness']['inputs_ready'] and all(last['managed_processes'][n] for n in ['driver','fusion','scan']): break
        except (OSError, RuntimeError, KeyError): pass
        time.sleep(.5)
    else:
        raise RuntimeError('New inputs are not ready: '+json.dumps(last, ensure_ascii=False))
    report = {'status': last, 'retired_processes': before['legacy_processes'],
              'backup': str(backup), 'passed': True}
    (ROOT/'validation/exclusive_migration/migration.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('MIGRATED', json.dumps(report, ensure_ascii=False), flush=True)

if __name__ == '__main__': main()

