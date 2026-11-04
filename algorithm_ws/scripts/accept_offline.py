#!/usr/bin/env python3
"""Accept current unchanged-source regression only after all required checks pass."""
import hashlib
import json
from datetime import datetime
from pathlib import Path
import subprocess

root = Path('/home/norco/algorithm_ws')
required = ['binary/slam/replay_result.json', 'source/slam/replay_result.json',
            'slam_comparison.json', 'binary/nav/nav_result.json', 'source/nav/nav_result.json']
checks = {name: json.loads((root/'validation'/name).read_text()) for name in required}
trees = {}
for name in ('navigation2', 'slam_toolbox'):
    path = root/'src'/name
    trees[name] = {'commit': subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'],text=True).strip(),
        'status': subprocess.check_output(['git','-C',str(path),'status','--porcelain'],text=True),
        'diff_sha256': hashlib.sha256(subprocess.check_output(['git','-C',str(path),'diff','HEAD'])).hexdigest()}
result = {'checked_at': datetime.now().isoformat(), 'build_complete': (root/'logs/build.complete').exists(),
    'checks': {name: value['passed'] for name, value in checks.items()}, 'sources': trees,
    'physical_road_test': 'pending: manual driving, no navigation goal sent during isolated tests',
    'default_mode': 'binary until physical acceptance',
    'passed': (root/'logs/build.complete').exists() and all(v['passed'] for v in checks.values())}
(root/'validation/acceptance.json').write_text(json.dumps(result,indent=2))
marker = root/'validation/offline_checks.passed'
if result['passed']: marker.write_text(result['checked_at']+'\n')
elif marker.exists(): marker.unlink()
print(json.dumps(result,indent=2)); raise SystemExit(0 if result['passed'] else 1)
