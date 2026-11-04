"""Install the approved web candidate while the physical chassis is idle."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

manifest=__MANIFEST__
root=Path('/home/norco/car_controller');stage=Path(manifest['candidate'])
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
for name,expected in manifest['expected'].items():
    assert digest(root/name)==expected,'Production source changed: '+name
    assert digest(stage/'app'/name)==manifest['files'][name],'Candidate source changed: '+name
acceptance=json.loads((stage/'acceptance.json').read_text())
assert acceptance['total']>=44 and not acceptance['production_modified'] and not acceptance['real_hardware_used']
sys.path.insert(0,str(root))
from car_base.ipc import Client

def status():
    with Client('/tmp/norco_car_base.sock') as client:return client.call('status')

def idle(value):
    age=value.get('feedback_age_s')
    return (value['state']=='DISABLED' and value['owner'] is None and age is not None and age<=.3
            and all(abs(v)<.1 for v in value['physical_target_rpm'])
            and all(abs(v)<1 for v in value.get('physical_feedback_rpm') or []))

protected=['car-base-controller.service','car-base-ros2.service','car-lidar-frames.service',
           'car-robot-description.service','car-encoder-imu-fusion.service','car-navigation-view.service']
def pids():
    return {unit:subprocess.check_output(['systemctl','show',unit,'-p','MainPID','--value'],text=True).strip()
            for unit in protected}
def systemctl(*args):
    subprocess.run(['systemctl',*args],check=True,capture_output=True,text=True)

initial=status();assert idle(initial),'Chassis must be stopped, disabled and have fresh feedback'
before=pids()
backup=root/'logs/source_backups'/('teleop_5m_'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'))
backup.mkdir(parents=True,mode=0o700)
owners={}
for name in manifest['files']:
    path=root/name;st=path.stat();owners[name]=(st.st_uid,st.st_gid,st.st_mode & 0o777)
    saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,saved)
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2))

def install(src,dst,owner):
    tmp=dst.with_name(dst.name+'.teleop_5m_new');shutil.copy2(src,tmp)
    os.chown(tmp,owner[0],owner[1]);os.chmod(tmp,owner[2]);os.replace(tmp,dst)
def restore():
    subprocess.run(['systemctl','stop','car-web-controller.service'],capture_output=True)
    for name in manifest['files']:install(backup/name,root/name,owners[name])
    systemctl('start','car-web-controller.service')
def interrupted(signum,frame):raise RuntimeError('Interrupted: '+str(signum))
for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)

try:
    systemctl('stop','car-web-controller.service');assert idle(status()),'Chassis changed during preparation'
    for name in manifest['files']:install(stage/'app'/name,root/name,owners[name])
    systemctl('start','car-web-controller.service')
    network=json.loads((root/'config/web_network.json').read_text());hosts=[network['hotspot_address'],network['wired_address']]
    for iface in json.loads(subprocess.check_output(['ip','-j','-4','addr'],text=True)):
        if iface['ifname']=='p2p0':hosts.extend(a['local'] for a in iface.get('addr_info',[]) if a['scope']=='global')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));http={}
    for host in dict.fromkeys(hosts):
        for name,expected in manifest['files'].items():
            if not name.startswith('web/'):continue
            endpoint='' if name.endswith('index.html') else name.rsplit('/',1)[-1]
            deadline=time.monotonic()+20
            while True:
                try:
                    with opener.open('http://'+host+':8080/'+endpoint,timeout=3) as response:
                        data=response.read();assert response.status==200
                    break
                except (urllib.error.URLError,ConnectionError,TimeoutError):
                    if time.monotonic()>=deadline:raise
                    time.sleep(.4)
            assert hashlib.sha256(data).hexdigest()==expected,name
        http[host]=200
    final=status();assert idle(final) and final['process_id']==initial['process_id'],'Chassis state changed'
    after=pids();assert after['car-base-controller.service']==before['car-base-controller.service'],'Base service changed'
    result={'status':'deployed','backup':str(backup),'files':list(manifest['files']),
            'services_restarted':['car-web-controller.service'],'protected_pids_before':before,'protected_pids_after':after,
            'http':http,'base':{k:final[k] for k in ['state','owner','physical_target_rpm','process_id']},'motion_commands_sent':False}
    (backup/'acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))
except BaseException as error:
    restore();(backup/'failure.txt').write_text(str(error));raise
