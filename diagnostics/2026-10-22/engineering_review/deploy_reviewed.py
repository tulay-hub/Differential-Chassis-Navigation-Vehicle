"""Install the already tested candidate after explicit deployment approval."""
import argparse,json,subprocess
from pathlib import Path
parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');parser.add_argument('--host',required=True);args=parser.parse_args()
if not args.apply:parser.error('Explicit user confirmation and --apply are required')
folder=Path(__file__).resolve().parent;manifest=json.loads((folder/'candidate_result.json').read_text())
program=r'''
import datetime,hashlib,json,os,shutil,subprocess,sys,time,urllib.error,urllib.request
from pathlib import Path
manifest=MANIFEST;root=Path('/home/norco/car_controller');candidate=Path(manifest['candidate'])
for name,expected in manifest['expected'].items():
 target=root/name;actual=hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
 if actual!=expected:raise RuntimeError('Live source changed; refusing overwrite: '+name)
 if hashlib.sha256((candidate/name).read_bytes()).hexdigest()!=manifest['files'][name]:raise RuntimeError('Candidate changed: '+name)
sys.path.insert(0,str(root));from car_base.ipc import Client
with Client('/tmp/norco_car_base.sock') as client:initial=client.call('status')
if initial['state']!='DISABLED' or initial['owner'] is not None or any(abs(v)>.01 for v in initial['physical_target_rpm']):
 raise RuntimeError('Chassis not idle; no files changed')
backup=root/'logs/source_backups'/('engineering_'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S'));backup.mkdir(parents=True)
for name,expected in manifest['expected'].items():
 if expected is not None:
  prior=backup/name;prior.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/name,prior)
(backup/'review_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
try:
 for name in manifest['files']:
  target=root/name;target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_name(target.name+'.review_new');shutil.copy2(candidate/name,temp);os.replace(temp,target)
 subprocess.run(['sudo','-n','systemctl','restart','car-web-controller.service'],check=True)
 opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));checks={}
 for address in ('192.168.66.1','192.168.30.66',DEPLOY_HOST):
  url='http://'+address+':8080/';deadline=time.monotonic()+20
  while True:
   try:
    with opener.open(url,timeout=1) as response:html=response.read().decode();assert response.status==200
    assert 'data-workspace-panel="diagnostics"' in html and html.index('id="reasonLabel"')<html.index('id="taskPanel"')
    for name in ('web/app.js','web/telemetry.js','web/console.js','web/style.css'):
     with opener.open(url+name.split('/')[-1],timeout=1) as response:assert hashlib.sha256(response.read()).hexdigest()==manifest['files'][name]
    for path in ('api/v1/health','api/v1/capabilities','api/v1/events','api/v1/openapi.json'):
     try:opener.open(url+path,timeout=1)
     except urllib.error.HTTPError as error:assert error.code==401
     else:raise RuntimeError('Anonymous v1 access accepted')
    checks[address]={'homepage':200,'v1_login_protected':True,'new_assets_verified':True};break
   except (OSError,AssertionError):
    if time.monotonic()>deadline:raise
    time.sleep(.2)
 with Client('/tmp/norco_car_base.sock') as client:final=client.call('status')
 assert final['process_id']==initial['process_id'] and final['state']=='DISABLED' and final['owner'] is None
 result={'backup':str(backup),'candidate':str(candidate),'http':checks,'base_before':{k:initial[k] for k in ('process_id','state','owner','physical_target_rpm')},'base_after':{k:final[k] for k in ('process_id','state','owner','physical_target_rpm')},'service':'active'}
 (backup/'acceptance.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False,indent=2))
except Exception:
 for name,expected in manifest['expected'].items():
  target=root/name
  if expected is not None:shutil.copy2(backup/name,target)
  elif target.exists():target.unlink()
 subprocess.run(['sudo','-n','systemctl','restart','car-web-controller.service'],check=True)
 raise
'''.replace('MANIFEST',repr(manifest)).replace('DEPLOY_HOST',repr(args.host))
r=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=4','norco@'+args.host,'python3 -'],input=program,text=True,capture_output=True)
if r.stdout:(folder/'deployment_result.json').write_text(r.stdout)
print(r.stdout,r.stderr);raise SystemExit(r.returncode)
