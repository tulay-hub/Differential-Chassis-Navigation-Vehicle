"""Deploy the fixed five-file candidate only after explicit user approval."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument('--apply', action='store_true')
args = parser.parse_args()
if not args.apply:
    parser.error('Explicit user approval and --apply are required')
folder = Path(__file__).resolve().parent
root = folder.parents[2]
manifest = json.loads((folder / 'candidate.json').read_text())
for name, expected in manifest['files'].items():
    assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, 'Local source changed: ' + name
program = (folder / 'install_candidate.py').read_text().replace('__MANIFEST__', repr(manifest))
compile(program, 'map_overlay_install', 'exec')
ssh = ['ssh', '-S', 'none', '-i', '/home/tulay/.ssh/id_ed25519_car_norco', '-o', 'HostKeyAlias=192.168.66.1',
       '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'norco@norco.local',
       '/usr/bin/python3 -c ' + shlex.quote(program)]
result = subprocess.run(ssh, capture_output=True, text=True)
print(result.stdout, result.stderr)
if result.returncode == 0:
    (folder / 'deployment.json').write_text(result.stdout)
raise SystemExit(result.returncode)
