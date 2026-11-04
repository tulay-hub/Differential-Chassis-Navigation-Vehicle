"""Install approved static UI files without restarting any robot service."""
import argparse,json,subprocess
from pathlib import Path
parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');args=parser.parse_args()
if not args.apply:parser.error('Requires explicit user deployment confirmation and --apply')
folder=Path(__file__).resolve().parent;manifest=json.loads((folder/'candidate.json').read_text())
program=r'''import datetime,hashlib,json,os,shutil,subprocess,sys,urllib.error,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo
root=Path('/home/norco/car_controller');manifest=MANIFEST;candidate=Path(manifest['candidate'])
for name,expected in manifest['expected'].items():
 if hashlib.sha256((root/name).read_bytes()).hexdigest()!=expected:raise RuntimeError('Live UI changed since review: '+name)
 if hashlib.sha256((candidate/name).read_bytes()).hexdigest()!=manifest['files'][name]:raise RuntimeError('Candidate changed: '+name)
sys.path.insert(0,str(root));from car_base.ipc import Client
with Client('/tmp/norco_car_base.sock') as client:initial=client.call('status')
if initial['state']!='DISABLED' or initial['owner'] is not None:raise RuntimeError('Chassis occupied; UI update deferred')
units=['car-base-controller.service','car-web-controller.service','car-base-ros2.service','car-encoder-imu-fusion.service','car-lidar-frames.service','car-livox-runtime.service','car-robot-description.service']
def pids():return {unit:subprocess.check_output(['systemctl','show',unit,'-p','MainPID','--value'],text=True).strip() for unit in units}
before=pids();stamp=datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S');backup=root/'logs/source_backups'/('ui_brand_'+stamp);backup.mkdir(parents=True)
for name in manifest['files']:
 prior=backup/name;prior.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/name,prior)
 target=root/name;shutil.copy2(candidate/name,target.with_name(target.name+'.ui_new'))
try:
 # All bytes are staged first; keep the replacement window short.
 for name in ('web/style.css','web/console.js','web/app.js','web/index.html'):
  target=root/name;os.replace(target.with_name(target.name+'.ui_new'),target)
 interfaces=json.loads(subprocess.check_output(['ip','-j','-4','addr','show'],text=True))
 network=json.loads((root/'config/web_network.json').read_text());hosts=[network['hotspot_address'],network['wired_address']]
 for row in interfaces:
  if row['ifname']=='p2p0':hosts.extend(a['local'] for a in row.get('addr_info',[]) if a['scope']=='global')
 opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));checks={}
 for address in dict.fromkeys(hosts):
  base='http://'+address+':8080/'
  for name in manifest['files']:
   endpoint='' if name.endswith('index.html') else name.split('/')[-1]
   with opener.open(base+endpoint,timeout=3) as response:data=response.read();assert response.status==200
   assert hashlib.sha256(data).hexdigest()==manifest['files'][name]
  checks[address]={'http':200,'approved_ui_verified':True}
 after=pids();assert before==after,'Robot service PID changed during UI update'
 with Client('/tmp/norco_car_base.sock') as client:final=client.call('status')
 assert final['process_id']==initial['process_id'] and final['state']=='DISABLED' and final['owner'] is None
 result={'status':'deployed','backup':str(backup),'http':checks,'service_pids_before':before,'service_pids_after':after,'services_restarted':False,'base':{k:final.get(k) for k in ('process_id','state','owner','physical_target_rpm')}}
 (backup/'acceptance.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False,indent=2))
except Exception:
 for name in manifest['files']:shutil.copy2(backup/name,root/name)
 raise
'''.replace('MANIFEST',repr(manifest))
r=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@norco.local','python3 -'],input=program,text=True,capture_output=True)
print(r.stdout,r.stderr)
if r.returncode==0:(folder/'deployment.json').write_text(r.stdout)
raise SystemExit(r.returncode)
