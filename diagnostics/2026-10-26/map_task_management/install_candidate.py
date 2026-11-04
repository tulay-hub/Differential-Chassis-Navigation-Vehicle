"""Guarded installer template. Run only after explicit deployment approval."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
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
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
for name,expected in manifest['expected'].items():
    assert digest(root/name)==expected,'Production file changed: '+name
    assert digest(stage/'app'/name)==manifest['files'][name],'Candidate file changed: '+name
assert json.loads((stage/'acceptance.json').read_text())['http_verified'],'Candidate not verified'
sys.path.insert(0,str(root));from car_base.ipc import Client
def status():
    with Client('/tmp/norco_car_base.sock') as client:return client.call('status')
def idle(value):
    return value['state']=='DISABLED' and value['owner'] is None and all(abs(v)<.1 for v in value['physical_target_rpm']) and all(abs(v)<1 for v in value.get('physical_feedback_rpm',[]))
initial=status();assert idle(initial),'Chassis must be disabled and stopped before web restart'
protected=['car-base-controller.service','car-base-ros2.service','car-lidar-frames.service','car-robot-description.service','car-encoder-imu-fusion.service']
changed=['car-web-controller.service','car-navigation-view.service']
def pids():return {unit:subprocess.check_output(['systemctl','show',unit,'-p','MainPID','--value'],text=True).strip() for unit in protected}
before=pids();stamp=datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S')
backup=root/'logs/source_backups'/('map_workspace_'+stamp);backup.mkdir(parents=True)
prior={};account=pwd.getpwnam('norco')
for name in manifest['files']:
    target=root/name
    if target.exists():
        saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,saved);prior[name]=str(saved)
    else:prior[name]=None
(backup/'files.json').write_text(json.dumps(prior,indent=2))
def systemctl(*args):subprocess.run(['systemctl',*args],check=True,capture_output=True,text=True)
def restore():
    subprocess.run(['systemctl','stop',*changed],capture_output=True)
    for name,saved in prior.items():
        target=root/name
        if saved:shutil.copy2(saved,target);os.chown(target,account.pw_uid,account.pw_gid)
        else:target.unlink(missing_ok=True)
    # Persistent user map data is deliberately outside the replacement set.
    systemctl('start','car-navigation-view.service');systemctl('start','car-web-controller.service')
def interrupted(signum,frame):raise RuntimeError('Installer interrupted by signal '+str(signum))
for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)
try:
    systemctl('stop',*changed);assert idle(status()),'Chassis state changed before replacement'
    for name in manifest['files']:
        target=root/name;target.parent.mkdir(parents=True,exist_ok=True);tmp=target.with_name(target.name+'.map_workspace_new')
        shutil.copy2(stage/'app'/name,tmp);os.chmod(tmp,0o644);os.chown(tmp,account.pw_uid,account.pw_gid);os.replace(tmp,target)
    systemctl('start','car-navigation-view.service');systemctl('start','car-web-controller.service')
    from car_base.navigation_data import NavigationCache
    cache=NavigationCache();deadline=time.monotonic()+30
    while not cache.snapshot()['available']:
        assert time.monotonic()<deadline,'Read-only ROS bridge did not become available';time.sleep(.3)
    network=json.loads((root/'config/web_network.json').read_text());hosts=[network['hotspot_address'],network['wired_address']]
    interfaces=json.loads(subprocess.check_output(['ip','-j','-4','addr','show'],text=True))
    for interface in interfaces:
        if interface['ifname']=='p2p0':hosts.extend(a['local'] for a in interface.get('addr_info',[]) if a['scope']=='global')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));http={}
    assets=[name for name in manifest['files'] if name.startswith('web/')]
    for host in dict.fromkeys(hosts):
        for name in assets:
            endpoint='' if name.endswith('index.html') else name.rsplit('/',1)[-1];deadline=time.monotonic()+20
            while True:
                try:
                    with opener.open('http://'+host+':8080/'+endpoint,timeout=3) as response:data=response.read();assert response.status==200
                    break
                except (urllib.error.URLError,ConnectionError,TimeoutError):
                    if time.monotonic()>=deadline:raise RuntimeError('Web listener unavailable: '+host)
                    time.sleep(.5)
            assert hashlib.sha256(data).hexdigest()==manifest['files'][name],'Web content mismatch: '+name
        for endpoint in ['/api/v1/maps','/api/v1/navigation/pointcloud','/api/v1/mapping/status']:
            try:opener.open('http://'+host+':8080'+endpoint,timeout=3)
            except urllib.error.HTTPError as error:assert error.code==401
            else:raise AssertionError('New API must require authentication: '+endpoint)
        http[host]={'static_files_verified':len(assets),'management_api_unauthenticated':401}
    final=status();assert idle(final) and final['process_id']==initial['process_id'],'Chassis state or process changed'
    after=pids();assert before==after,'Protected service PID changed during deployment'
    result={'status':'deployed','candidate':str(stage),'backup':str(backup),'changed_services':changed,
            'protected_pids':after,'http':http,'navigation':cache.snapshot(),'pointcloud':{k:v for k,v in cache.pointcloud().items() if k!='points'},
            'base':{k:final.get(k) for k in ['state','owner','physical_target_rpm','process_id']},'motion_commands_sent':False}
    (backup/'acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))
except BaseException as error:
    restore();(backup/'failure.txt').write_text(str(error));raise
