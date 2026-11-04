"""Approved scoped deployment with source guards, backups and HTTP acceptance."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[3]
names=['car_base/network_status.py','car_base/web_server.py','config/web_network.json',
       'web/index.html','web/app.js','web/style.css','tests/test_network_status.py']
files={n:base64.b64encode((ROOT/n).read_bytes()).decode() for n in names}
before=Path(__file__).resolve().parent/'before'
expected={n:hashlib.sha256((before/n).read_bytes()).hexdigest() for n in
          ('car_base/web_server.py','web/index.html','web/app.js','web/style.css')}
program='''
import base64,datetime,hashlib,json,os,shutil,subprocess,sys,time,urllib.error,urllib.request
from pathlib import Path
root=Path('/home/norco/car_controller');files=FILES;expected=EXPECTED
for name,digest in expected.items():
 if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:
  raise RuntimeError('Remote source changed since inspection; refusing overwrite: '+name)
for name in ('car_base/network_status.py','config/web_network.json'):
 if (root/name).exists():raise RuntimeError('Unexpected existing file, refusing overwrite: '+name)
sys.path.insert(0,str(root));from car_base.ipc import Client
cfg=json.loads((root/'config/base_controller.json').read_text())
def chassis():
 with Client(cfg['socket']) as c:s=c.call('status')
 return {k:s.get(k) for k in ('process_id','state','owner','physical_target_rpm')}
initial=chassis()
if initial['owner'] is not None or any(abs(v)>.01 for v in initial['physical_target_rpm']):
 raise RuntimeError('Chassis is occupied or moving; web update deferred')
stamp=datetime.datetime.now().strftime('%Y%m%dT%H%M%S');backup=root/'logs/source_backups'/('web_network_'+stamp);backup.mkdir(parents=True)
unit=Path('/etc/systemd/system/car-web-controller.service');old_unit=unit.read_text()
lines=old_unit.splitlines();found=False
for i,line in enumerate(lines):
 if line.startswith('ExecStart=') and 'car_base_web.py' in line:
  if '--allow-network-access' not in line:lines[i]=line+' --allow-network-access'
  found=True
if not found:raise RuntimeError('Unexpected web service entrypoint')
new_unit='\\n'.join(lines)+'\\n';(backup/'previous_web.service').write_text(old_unit)
files['deployment/car-web-controller.service']=base64.b64encode(new_unit.encode()).decode()
manifest={'backup':str(backup),'before':initial,'files':{}}
for name,encoded in files.items():
 target=root/name;data=base64.b64decode(encoded);prior=backup/'previous'/name
 if target.exists():prior.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,prior)
 candidate=backup/'candidate'/name;candidate.parent.mkdir(parents=True,exist_ok=True);candidate.write_bytes(data)
 if name.endswith('.py'):compile(data,str(target),'exec')
 manifest['files'][name]={'existed':target.exists(),'sha256':hashlib.sha256(data).hexdigest()}
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\\n')
try:
 for name in files:
  target=root/name;target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_name(target.name+'.network_new')
  shutil.copy2(backup/'candidate'/name,temp);os.replace(temp,target)
 subprocess.run(['sudo','-n','install','-m','644',str(backup/'candidate/deployment/car-web-controller.service'),str(unit)],check=True)
 subprocess.run(['sudo','-n','systemctl','daemon-reload'],check=True)
 subprocess.run(['sudo','-n','systemctl','restart','car-web-controller.service'],check=True)
 opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));results={}
 deadline=time.monotonic()+20
 for ip in ('192.168.66.1','192.168.30.66','10.10.24.168'):
  url='http://'+ip+':8080/'
  while True:
   try:
    with opener.open(url,timeout=1) as response:
     html=response.read();assert response.status==200 and b'id="networkAccessForm"' in html
    try:opener.open(url+'api/network',timeout=1)
    except urllib.error.HTTPError as e:assert e.code==401
    else:raise RuntimeError('Network API unexpectedly allowed anonymous access')
    results[ip]={'homepage':200,'network_api_without_login':401};break
   except (OSError,AssertionError):
    if time.monotonic()>deadline:raise
    time.sleep(.2)
 final=chassis()
 if final['process_id']!=initial['process_id'] or final['owner'] is not None:
  raise RuntimeError('Unexpected chassis process/owner change during verification')
 manifest.update(after=final,http=results,service=subprocess.check_output(['systemctl','is-active','car-web-controller.service'],text=True).strip(),
  actual_hashes={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in files})
 (backup/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\\n')
 print(json.dumps(manifest,ensure_ascii=False,indent=2))
except Exception:
 for name,row in manifest['files'].items():
  target=root/name
  if row['existed']:shutil.copy2(backup/'previous'/name,target)
  elif target.exists():target.unlink()
 subprocess.run(['sudo','-n','install','-m','644',str(backup/'previous_web.service'),str(unit)],check=True)
 subprocess.run(['sudo','-n','systemctl','daemon-reload'],check=True)
 subprocess.run(['sudo','-n','systemctl','restart','car-web-controller.service'],check=True)
 raise
'''.replace('FILES',repr(files)).replace('EXPECTED',repr(expected))
result=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','IdentitiesOnly=yes',
    '-o','BatchMode=yes','norco@192.168.66.1','/usr/bin/python3 -'],input=program,text=True,capture_output=True)
if result.stderr:print(result.stderr,file=__import__('sys').stderr,end='')
print(result.stdout,end='')
raise SystemExit(result.returncode)
