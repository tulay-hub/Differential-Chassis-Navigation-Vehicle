"""Prepare isolated static assets; apply only after explicit user approval."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

FOLDER=Path(__file__).resolve().parent;ROOT=FOLDER.parents[2]
parser=argparse.ArgumentParser();mode=parser.add_mutually_exclusive_group(required=True)
mode.add_argument('--prepare',action='store_true');mode.add_argument('--apply',action='store_true')
parser.add_argument('--host',default='norco.local');args=parser.parse_args()
names=['web/style.css','web/console.js','web/app.js','web/navigation.js','web/map_manager.js','web/index.html']
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@'+args.host]
if args.prepare:
    baseline=json.loads((ROOT/'diagnostics/2026-10-26/map_task_management/candidate.json').read_text())['files']
    payload={name:{'data':base64.b64encode((ROOT/name).read_bytes()).decode(),'sha256':hashlib.sha256((ROOT/name).read_bytes()).hexdigest(),'expected':baseline[name]} for name in names}
    source=r'''
import base64,datetime,functools,hashlib,http.server,json,threading,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo
payload=__PAYLOAD__;root=Path('/home/norco/car_controller')
for name,value in payload.items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==value['expected'],'Production source changed: '+name
stage=root/'logs'/('unified_drive_candidate_'+datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'));stage.mkdir()
for name,value in payload.items():
    target=stage/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(base64.b64decode(value['data']))
    assert hashlib.sha256(target.read_bytes()).hexdigest()==value['sha256']
class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*args):pass
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Handler,directory=str(stage/'web')))
worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start();opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    for name,value in payload.items():
        with opener.open('http://127.0.0.1:'+str(server.server_port)+'/'+name.rsplit('/',1)[-1],timeout=3) as response:data=response.read();assert response.status==200
        assert hashlib.sha256(data).hexdigest()==value['sha256']
finally:server.shutdown();server.server_close();worker.join(timeout=2)
manifest={'candidate':str(stage),'files':{n:v['sha256'] for n,v in payload.items()},'expected':{n:v['expected'] for n,v in payload.items()},'isolated_http_assets_verified':6,'production_modified':False}
(stage/'manifest.json').write_text(json.dumps(manifest,indent=2));print(json.dumps(manifest))
'''.replace('__PAYLOAD__',repr(payload))
    compile(source,'prepare_remote','exec')
    result=subprocess.run(ssh+['python3 -'],input=source,capture_output=True,text=True)
    if result.returncode:print(result.stdout,result.stderr);raise SystemExit(result.returncode)
    manifest=json.loads(result.stdout);(FOLDER/'candidate.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps({'candidate':manifest['candidate'],'assets_verified':6,'production_modified':False}))
else:
    manifest=json.loads((FOLDER/'candidate.json').read_text())
    for name,digest in manifest['files'].items():assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,'Local source changed: '+name
    source=(FOLDER/'install_static.py').read_text().replace('__MANIFEST__',repr(manifest));compile(source,'install_remote','exec')
    target=manifest['candidate']+'/install_reviewed.py';writer='from pathlib import Path;import sys;Path('+repr(target)+').write_text(sys.stdin.read())'
    result=subprocess.run(ssh+['python3 -c '+shlex.quote(writer)],input=source,capture_output=True,text=True)
    if result.returncode:print(result.stderr);raise SystemExit(result.returncode)
    result=subprocess.run(ssh+['sudo -n /usr/bin/python3 '+shlex.quote(target)],capture_output=True,text=True)
    print(result.stdout,result.stderr)
    if result.returncode==0:(FOLDER/'deployment.json').write_text(result.stdout)
    raise SystemExit(result.returncode)
