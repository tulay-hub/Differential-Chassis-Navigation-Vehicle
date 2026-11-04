"""Deploy only the reviewed candidate after explicit user approval."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');parser.add_argument('--host',default='norco.local');args=parser.parse_args()
if not args.apply:parser.error('Explicit deployment approval and --apply required')
folder=Path(__file__).resolve().parent;manifest=json.loads((folder/'candidate.json').read_text())
root=folder.parents[2]
import hashlib
for name,expected in manifest['files'].items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==expected,'Local source changed; prepare candidate again: '+name
source=(folder/'install_candidate.py').read_text().replace('__MANIFEST__',repr(manifest))
installer=manifest['candidate']+'/install_reviewed.py'
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@'+args.host]
writer='from pathlib import Path;import sys;Path('+repr(installer)+').write_text(sys.stdin.read())'
result=subprocess.run(ssh+['python3 -c '+shlex.quote(writer)],input=source,capture_output=True,text=True)
if result.returncode:print(result.stderr);raise SystemExit(result.returncode)
result=subprocess.run(ssh+['sudo -n /usr/bin/python3 '+shlex.quote(installer)],capture_output=True,text=True)
print(result.stdout,result.stderr)
if result.returncode==0:(folder/'deployment.json').write_text(result.stdout)
raise SystemExit(result.returncode)
