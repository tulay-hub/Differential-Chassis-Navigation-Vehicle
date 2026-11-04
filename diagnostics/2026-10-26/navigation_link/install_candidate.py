"""Root installer template. Only invoked after explicit deployment confirmation."""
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
root=Path('/home/norco/car_controller');fusion=Path('/home/norco/encoder_imu_fusion');stage=Path(manifest['candidate'])
unit=Path('/etc/systemd/system/car-navigation-view.service')
sys.path.insert(0,str(root));from car_base.ipc import Client
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
for name,expected in manifest['expected'].items():
    assert digest(root/name)==expected,'Production file changed: '+name
    assert digest(stage/'app'/name)==manifest['files'][name],'Candidate changed: '+name
assert digest(fusion/'scripts/fusion_io.py')==manifest['fusion_expected'],'Fusion changed'
assert not (fusion/'scripts/fusion_watchdog.py').exists(),'New fusion watchdog already exists; review required'
for name,value in manifest['fusion_files'].items():assert digest(stage/'fusion/scripts'/name)==value
assert not unit.exists(),'Navigation view service already exists; review required'
assert digest(stage/'car-navigation-view.service')==manifest['unit_sha256']
def status():
    with Client('/tmp/norco_car_base.sock') as c:return c.call('status')
def stopped(s):
    return s['state']=='DISABLED' and s['owner'] is None and all(abs(x)<.1 for x in s['physical_target_rpm']) and all(abs(x)<1 for x in s.get('physical_feedback_rpm',[]))
initial=status();assert stopped(initial),'Chassis is not idle'
protected=['car-base-controller.service','car-base-ros2.service','car-lidar-frames.service','car-robot-description.service']
def pids():return {u:subprocess.check_output(['systemctl','show',u,'-p','MainPID','--value'],text=True).strip() for u in protected}
before=pids();stamp=datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S')
backup=Path('/var/backups/norco-navigation')/stamp;backup.mkdir(parents=True)
targets={root/name:stage/'app'/name for name in manifest['files']}
targets.update({fusion/'scripts'/name:stage/'fusion/scripts'/name for name in manifest['fusion_files']})
targets[unit]=stage/'car-navigation-view.service'
old={}
for target in targets:
    if target.exists():
        path=backup/str(target).lstrip('/');path.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,path);old[str(target)]=str(path)
    else:old[str(target)]=None
shutil.copy2(fusion/'config/ekf_runtime.yaml',backup/'ekf_runtime.yaml')
(backup/'files.json').write_text(json.dumps(old,indent=2))
account=pwd.getpwnam('norco')
def systemctl(*args):subprocess.run(['systemctl',*args],check=True,capture_output=True,text=True)
def restore():
    for u in ['car-web-controller.service','car-navigation-view.service','car-encoder-imu-fusion.service']:
        subprocess.run(['systemctl','stop',u],capture_output=True)
    subprocess.run(['systemctl','disable','car-navigation-view.service'],capture_output=True)
    for target,prior in old.items():
        p=Path(target)
        if prior:shutil.copy2(prior,p)
        else:p.unlink(missing_ok=True)
    shutil.copy2(backup/'ekf_runtime.yaml',fusion/'config/ekf_runtime.yaml')
    systemctl('daemon-reload');systemctl('start','car-encoder-imu-fusion.service');systemctl('start','car-web-controller.service')
def interrupted(signum,frame):raise RuntimeError('Deployment interrupted by signal '+str(signum))
for sig in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT):signal.signal(sig,interrupted)
try:
    systemctl('stop','car-web-controller.service');systemctl('stop','car-encoder-imu-fusion.service')
    assert stopped(status()),'Chassis changed before replacement'
    for target,source in targets.items():
        target.parent.mkdir(parents=True,exist_ok=True);tmp=target.with_name(target.name+'.navigation_new')
        shutil.copy2(source,tmp);os.chmod(tmp,0o644)
        if target!=unit:os.chown(tmp,account.pw_uid,account.pw_gid)
        os.replace(tmp,target)
    systemctl('daemon-reload');systemctl('start','car-encoder-imu-fusion.service')
    systemctl('enable','--now','car-navigation-view.service');systemctl('start','car-web-controller.service')
    from car_base.navigation_data import NavigationCache
    cache=NavigationCache();ready=None;deadline=time.monotonic()+45;consecutive=0
    while time.monotonic()<deadline:
        ready=cache.snapshot();consecutive=consecutive+1 if ready['data_ready'] else 0
        if consecutive>=5:break
        time.sleep(.5)
    assert consecutive>=5,'ROS data chain not ready: '+json.dumps(ready.get('reasons'),ensure_ascii=False)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));http={}
    interfaces=json.loads(subprocess.check_output(['ip','-j','-4','addr','show'],text=True))
    network=json.loads((root/'config/web_network.json').read_text());hosts=[network['hotspot_address'],network['wired_address']]
    for row in interfaces:
        if row['ifname']=='p2p0':hosts.extend(a['local'] for a in row.get('addr_info',[]) if a['scope']=='global')
    for host in dict.fromkeys(hosts):
        for name in ['web/index.html','web/style.css','web/console.js','web/app.js','web/navigation.js']:
            endpoint='' if name.endswith('index.html') else name.split('/')[-1]
            # Extra interface listeners are reconciled asynchronously after web_ready.
            deadline=time.monotonic()+20
            while True:
                try:
                    with opener.open('http://'+host+':8080/'+endpoint,timeout=3) as response:data=response.read();assert response.status==200
                    break
                except (urllib.error.URLError,TimeoutError,ConnectionError):
                    if time.monotonic()>=deadline:raise RuntimeError('Web listener did not become ready: '+host)
                    time.sleep(.5)
            assert hashlib.sha256(data).hexdigest()==manifest['files'][name]
        try:opener.open('http://'+host+':8080/api/v1/navigation/status',timeout=3)
        except urllib.error.HTTPError as exc:assert exc.code==401
        else:raise AssertionError('Navigation API must require authentication')
        http[host]={'static_ui':200,'navigation_unauthenticated':401}
    final=status();assert stopped(final) and final['process_id']==initial['process_id']
    assert pids()==before,'Protected service restarted unexpectedly'
    result={'status':'deployed','backup':str(backup),'candidate':str(stage),'http':http,
            'protected_pids':before,'base':{k:final.get(k) for k in ['process_id','state','owner','physical_target_rpm']},
            'navigation':ready,'motion_commands_sent':False,'changed_services':['car-encoder-imu-fusion.service','car-web-controller.service','car-navigation-view.service']}
    (backup/'acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False))
except BaseException as exc:
    restore();(backup/'failure.txt').write_text(str(exc));raise
