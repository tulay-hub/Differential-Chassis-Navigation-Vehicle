"""Stage reviewed static files outside production; no service or motion changes."""
import base64
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
from zoneinfo import ZoneInfo

folder = Path(__file__).resolve().parent
root = folder.parents[2]
names = ['web/app.js', 'web/console.js', 'web/navigation.js', 'web/map_manager.js', 'web/index.html']
digest = lambda data: hashlib.sha256(data).hexdigest()
expected = {n: digest((folder / 'before' / n).read_bytes()) for n in names}
files = {n: digest((root / n).read_bytes()) for n in names}
stage = '/home/norco/car_controller/logs/map_overlay_v2_candidate_' + datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S')
manifest = {'candidate': stage, 'expected': expected, 'files': files}
payload = {'manifest': manifest, 'content': {n: base64.b64encode((root / n).read_bytes()).decode('ascii') for n in names}}
program = '''import base64,hashlib,json,sys
from pathlib import Path
p=json.load(sys.stdin);m=p['manifest'];root=Path('/home/norco/car_controller')
sha=lambda b:hashlib.sha256(b).hexdigest()
for n,h in m['expected'].items():
 assert sha((root/n).read_bytes())==h,'Production source changed: '+n
stage=Path(m['candidate']);stage.mkdir(parents=True,exist_ok=False)
for n,h in m['files'].items():
 data=base64.b64decode(p['content'][n],validate=True);assert sha(data)==h
 path=stage/n;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
(stage/'manifest.json').write_text(json.dumps(m,indent=2))
print(json.dumps({'staged':len(m['files']),'production_sources_match':True,'stage':str(stage)}))'''
ssh = ['ssh', '-S', 'none', '-i', '/home/tulay/.ssh/id_ed25519_car_norco', '-o', 'HostKeyAlias=192.168.66.1',
       '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'norco@norco.local',
       '/usr/bin/python3 -c ' + shlex.quote(program)]
result = subprocess.run(ssh, input=json.dumps(payload), capture_output=True, text=True)
if result.returncode:
    print(result.stderr)
    raise SystemExit(result.returncode)
(folder / 'candidate.json').write_text(json.dumps(manifest, indent=2) + '\n')
print(result.stdout.strip())
