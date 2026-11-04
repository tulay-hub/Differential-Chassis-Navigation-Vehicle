"""Approved mDNS scope change with source guard and timed rollback."""
import base64,hashlib,json,subprocess
from pathlib import Path
folder=Path(__file__).resolve().parent
original=(folder/'before/avahi-daemon.conf').read_bytes()
candidate=(folder/'candidate/avahi-daemon.conf').read_bytes()
program=r'''
import base64,datetime,hashlib,json,os,subprocess,sys,tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0,'/home/norco/car_controller');from car_base.ipc import Client
conf=Path('/etc/avahi/avahi-daemon.conf');expected=EXPECTED;data=base64.b64decode(CANDIDATE);digest=hashlib.sha256(data).hexdigest()
if hashlib.sha256(conf.read_bytes()).hexdigest()!=expected:raise RuntimeError('Avahi configuration changed since inspection')
with Client('/tmp/norco_car_base.sock') as client:base=client.call('status')
if base['state']!='DISABLED' or base['owner'] is not None:raise RuntimeError('Chassis is occupied; change deferred')
units=['car-base-controller.service','car-web-controller.service','car-base-ros2.service','car-encoder-imu-fusion.service','car-lidar-frames.service','car-livox-runtime.service','car-robot-description.service']
def snapshot():
 addresses=json.loads(subprocess.check_output(['ip','-j','-4','addr','show'],text=True))
 return {'addresses':{row['ifname']:sorted(x['local'] for x in row.get('addr_info',[])) for row in addresses},'service_pids':{name:subprocess.check_output(['systemctl','show',name,'-p','MainPID','--value'],text=True).strip() for name in units}}
before=snapshot();stamp=datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S');backup=Path('/var/backups/norco-mdns')/stamp
subprocess.run(['sudo','-n','mkdir','-p',str(backup)],check=True)
subprocess.run(['sudo','-n','cp','-a',str(conf),str(backup/'avahi-daemon.conf')],check=True)
unit='norco-mdns-rollback-'+stamp
rollback="import hashlib,shutil,subprocess; from pathlib import Path; p=Path('/etc/avahi/avahi-daemon.conf'); d=hashlib.sha256(p.read_bytes()).hexdigest(); "+"shutil.copy2("+repr(str(backup/'avahi-daemon.conf'))+",p) if d=="+repr(digest)+" else None; subprocess.run(['systemctl','restart','avahi-daemon.service'],check=True) if d=="+repr(digest)+" else None"
subprocess.run(['sudo','-n','systemd-run','--quiet','--unit='+unit,'--on-active=180s','--timer-property=AccuracySec=1s','/usr/bin/python3','-c',rollback],check=True)
fd,path=tempfile.mkstemp(prefix='norco-mdns-',suffix='.conf');os.close(fd);temporary=Path(path);temporary.write_bytes(data)
try:
 subprocess.run(['sudo','-n','install','-o','root','-g','root','-m','644',str(temporary),str(conf)],check=True)
 subprocess.run(['sudo','-n','systemctl','restart','avahi-daemon.service'],check=True)
 assert subprocess.check_output(['systemctl','is-active','avahi-daemon.service'],text=True).strip()=='active'
 after=snapshot();assert before==after,'Unexpected network or control service change'
 with Client('/tmp/norco_car_base.sock') as client:final=client.call('status')
 assert final['process_id']==base['process_id'] and final['state']=='DISABLED' and final['owner'] is None
 print(json.dumps({'status':'applied_pending_client_verification','backup':str(backup),'rollback_unit':unit,'candidate_sha256':digest,'before':before,'after':after,'base_process_id':base['process_id'],'auto_rollback_seconds':180}))
except Exception:
 subprocess.run(['sudo','-n','cp','-a',str(backup/'avahi-daemon.conf'),str(conf)],check=True)
 subprocess.run(['sudo','-n','systemctl','restart','avahi-daemon.service'],check=True)
 subprocess.run(['sudo','-n','systemctl','stop',unit+'.timer'],check=True)
 raise
finally:temporary.unlink(missing_ok=True)
'''.replace('EXPECTED',repr(hashlib.sha256(original).hexdigest())).replace('CANDIDATE',repr(base64.b64encode(candidate).decode()))
r=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@10.10.24.203','python3 -'],input=program,text=True,capture_output=True)
print(r.stdout,r.stderr)
if r.returncode==0:(folder/'applied.json').write_text(r.stdout)
raise SystemExit(r.returncode)
