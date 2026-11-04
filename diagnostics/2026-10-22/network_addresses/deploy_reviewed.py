"""Deploy the reviewed address UI only after explicit user confirmation."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');args=parser.parse_args()
if not args.apply:parser.error('Requires explicit user deployment confirmation and --apply')
folder=Path(__file__).resolve().parent;root=folder.parents[2]
expected=json.loads((folder/'expected_hashes.json').read_text())
files={name:base64.b64encode((root/name).read_bytes()).decode() for name in expected}
program=r'''
import base64,datetime,hashlib,json,os,shutil,subprocess,sys,time,urllib.error,urllib.request
from pathlib import Path
root=Path('/home/norco/car_controller');expected=EXPECTED;files=FILES
for name,digest in expected.items():
 if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:
  raise RuntimeError('Source changed since review; refusing overwrite: '+name)
sys.path.insert(0,str(root));from car_base.ipc import Client
cfg=json.loads((root/'config/base_controller.json').read_text())
def chassis():
 with Client(cfg['socket']) as client:state=client.call('status')
 return {k:state.get(k) for k in ('process_id','state','owner','physical_target_rpm')}
initial=chassis()
if initial['state']!='DISABLED' or initial['owner'] is not None or any(abs(v)>.01 for v in initial['physical_target_rpm']):
 raise RuntimeError('Chassis is not idle; no deployment performed')
backup=root/'logs/source_backups'/('web_addresses_'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S'));backup.mkdir(parents=True)
manifest={'backup':str(backup),'before':initial,'files':{}}
for name,encoded in files.items():
 target=root/name;data=base64.b64decode(encoded)
 if name.endswith('.py'):compile(data,str(target),'exec')
 prior=backup/'previous'/name;prior.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,prior)
 candidate=backup/'candidate'/name;candidate.parent.mkdir(parents=True,exist_ok=True);candidate.write_bytes(data)
 manifest['files'][name]=hashlib.sha256(data).hexdigest()
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
try:
 for name in files:
  target=root/name;temp=target.with_name(target.name+'.address_new');shutil.copy2(backup/'candidate'/name,temp);os.replace(temp,target)
 subprocess.run(['sudo','-n','systemctl','restart','car-web-controller.service'],check=True)
 opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));checks={}
 for address in ('192.168.66.1','192.168.30.66','10.10.24.168'):
  url='http://'+address+':8080/';deadline=time.monotonic()+15
  while True:
   try:
    with opener.open(url,timeout=1) as response:html=response.read().decode();assert response.status==200
    assert 'id="networkAddressForm"' in html
    assert html.index('id="reasonLabel"')<html.index('id="taskPanel"')
    for name in ('web/app.js','web/style.css'):
     with opener.open(url+name.split('/')[-1],timeout=1) as response:assert hashlib.sha256(response.read()).hexdigest()==manifest['files'][name]
    try:opener.open(url+'api/network',timeout=1)
    except urllib.error.HTTPError as error:assert error.code==401
    else:raise RuntimeError('Anonymous API access was accepted')
    checks[address]={'homepage':200,'anonymous_network_api':401,'updated_assets':True,'health_before_tasks':True};break
   except (OSError,AssertionError):
    if time.monotonic()>deadline:raise
    time.sleep(.2)
 final=chassis();assert final['process_id']==initial['process_id'] and final['owner'] is None
 assert final['state']=='DISABLED' and all(abs(v)<.01 for v in final['physical_target_rpm'])
 manifest.update(after=final,http=checks,service=subprocess.check_output(['systemctl','is-active','car-web-controller.service'],text=True).strip())
 (backup/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n');print(json.dumps(manifest,ensure_ascii=False,indent=2))
except Exception:
 for name in files:shutil.copy2(backup/'previous'/name,root/name)
 subprocess.run(['sudo','-n','systemctl','restart','car-web-controller.service'],check=True)
 raise
'''.replace('EXPECTED',repr(expected)).replace('FILES',repr(files))
result=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=4','norco@10.10.24.168','python3 -'],input=program,text=True,capture_output=True)
print(result.stdout,end='');print(result.stderr,end='')
(folder/'deployment_result.json').write_text(result.stdout)
raise SystemExit(result.returncode)
