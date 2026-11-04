#!/usr/bin/env python3
"""Verify runtime package resolution and ELF dependencies, without launching a robot."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from ament_index_python.packages import get_package_prefix

p = argparse.ArgumentParser(); p.add_argument('--output', required=True, type=Path)
a = p.parse_args()
root = Path('/home/norco/algorithm_ws')
mode = os.environ.get('H7_ALGORITHM_MODE', 'binary')
packages = [line.split('\t')[0] for line in (root/'validation/build_packages.tsv').read_text().splitlines()]
prefixes = {pkg: get_package_prefix(pkg) for pkg in packages}
expected = str(root/'install')+'/' if mode == 'source' else '/opt/ros/humble'
failures = [pkg for pkg, prefix in prefixes.items() if not prefix.startswith(expected)]
elfs = [('nav2_controller', 'controller_server'), ('nav2_planner', 'planner_server'),
        ('nav2_amcl', 'amcl'), ('slam_toolbox', 'async_slam_toolbox_node')]
link_output = {}
for package, exe in elfs:
    path = Path(prefixes[package])/'lib'/package/exe
    proc = subprocess.run(['ldd', str(path)], capture_output=True, text=True)
    link_output[package] = proc.stdout + proc.stderr
    if proc.returncode or 'not found' in proc.stdout: failures.append(package + ':ELF')
    if mode == 'source':
        for line in proc.stdout.splitlines():
            if any(name in line for name in ('libnav2_', 'libnav_2d_', 'libslam_toolbox_')):
                if '=>' in line and str(root/'install') not in line and str(root/'build') not in line:
                    failures.append(package + ':underlay library:' + line.strip())
result = {'mode': mode, 'package_prefixes': prefixes, 'ldd': link_output,
          'failures': failures, 'passed': not failures}
a.output.parent.mkdir(parents=True, exist_ok=True)
a.output.write_text(json.dumps(result, indent=2))
print(json.dumps({'mode': mode, 'checked_packages': len(packages), 'failures': failures, 'passed': not failures}, indent=2))
raise SystemExit(0 if result['passed'] else 1)
