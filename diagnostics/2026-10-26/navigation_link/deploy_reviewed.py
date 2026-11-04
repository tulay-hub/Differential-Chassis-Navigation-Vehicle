"""Execute the concrete reviewed deployment only after explicit approval."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess

p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');args=p.parse_args()
if not args.apply:p.error('Explicit deployment approval and --apply required')
folder=Path(__file__).resolve().parent;m=json.loads((folder/'candidate.json').read_text())
source=(folder/'install_candidate.py').read_text().replace('__MANIFEST__',repr(m))
installer=m['candidate']+'/install_reviewed.py'
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@norco.local']
writer='from pathlib import Path;import sys;Path('+repr(installer)+').write_text(sys.stdin.read())'
r=subprocess.run(ssh+['python3 -c '+shlex.quote(writer)],input=source,capture_output=True,text=True)
if r.returncode:print(r.stderr);raise SystemExit(r.returncode)
r=subprocess.run(ssh+['sudo -n /usr/bin/python3 '+shlex.quote(installer)],capture_output=True,text=True)
print(r.stdout,r.stderr)
if r.returncode==0:(folder/'deployment.json').write_text(r.stdout)
raise SystemExit(r.returncode)
