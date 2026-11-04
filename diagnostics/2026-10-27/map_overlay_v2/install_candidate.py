"""Install only the explicitly approved static candidate and rollback on failure."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

manifest = __MANIFEST__
root = Path('/home/norco/car_controller')
stage = Path(manifest['candidate'])
digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
for name, expected in manifest['expected'].items():
    assert digest(root / name) == expected, 'Production source changed: ' + name
    assert digest(stage / name) == manifest['files'][name], 'Candidate source changed: ' + name
sys.path.insert(0, str(root))
from car_base.ipc import Client

def status():
    with Client('/tmp/norco_car_base.sock') as client:
        return client.call('status')

def idle(value):
    return (value['state'] == 'DISABLED' and value['owner'] is None
            and all(abs(v) < .1 for v in value['physical_target_rpm'])
            and all(abs(v) < 1 for v in value.get('physical_feedback_rpm') or []))

units = ['car-base-controller.service', 'car-web-controller.service', 'car-navigation-view.service',
         'car-base-ros2.service', 'car-lidar-frames.service', 'car-robot-description.service',
         'car-encoder-imu-fusion.service']
def pids():
    return {unit: subprocess.check_output(['systemctl', 'show', unit, '-p', 'MainPID', '--value'], text=True).strip()
            for unit in units}

initial = status()
assert idle(initial), 'Chassis must be stopped and disabled'
before = pids()
backup = root / 'logs/source_backups' / ('map_overlay_v2_' + datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'))
backup.mkdir(parents=True, mode=0o700)
for name in manifest['files']:
    dst = backup / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root / name, dst)
(backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))

def replace_file(src, dst):
    tmp = dst.with_name(dst.name + '.overlay_v2_new')
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)

def interrupted(signum, frame):
    raise RuntimeError('Interrupted: ' + str(signum))

for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(sig, interrupted)

try:
    for name in manifest['files']:
        replace_file(stage / name, root / name)
    network = json.loads((root / 'config/web_network.json').read_text())
    hosts = [network['hotspot_address'], network['wired_address']]
    for iface in json.loads(subprocess.check_output(['ip', '-j', '-4', 'addr'], text=True)):
        if iface['ifname'] == 'p2p0':
            hosts.extend(a['local'] for a in iface.get('addr_info', []) if a['scope'] == 'global')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    http = {}
    for host in dict.fromkeys(hosts):
        for name, expected in manifest['files'].items():
            endpoint = '' if name.endswith('index.html') else name.rsplit('/', 1)[-1]
            with opener.open('http://' + host + ':8080/' + endpoint, timeout=5) as response:
                assert response.status == 200 and hashlib.sha256(response.read()).hexdigest() == expected, name
        http[host] = 200
    final = status()
    assert idle(final) and final['process_id'] == initial['process_id'], 'Chassis state changed'
    after = pids()
    assert after['car-web-controller.service'] == before['car-web-controller.service'], 'Web service changed'
    result = {'status': 'deployed', 'backup': str(backup), 'files': list(manifest['files']), 'http': http,
              'service_pids_before': before, 'service_pids_after': after, 'services_restarted': [],
              'base': {k: final[k] for k in ['state', 'owner', 'physical_target_rpm', 'process_id']},
              'motion_commands_sent': False}
    (backup / 'acceptance.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False))
except BaseException as error:
    # Restore the old bridge before the old app, so a concurrent refresh stays compatible.
    for name in ['web/navigation.js', 'web/map_manager.js', 'web/app.js', 'web/console.js', 'web/index.html']:
        replace_file(backup / name, root / name)
    (backup / 'failure.txt').write_text(str(error))
    raise
