"""Static installer template; no service restarts and no motion requests."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

manifest=__MANIFEST__;root=Path('/home/norco/car_controller');stage=Path(manifest['candidate'])
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
for name,expected in manifest['expected'].items():
    assert name.startswith('web/') and digest(root/name)==expected,'Production source changed: '+name
    assert digest(stage/name)==manifest['files'][name],'Candidate source changed: '+name
sys.path.insert(0,str(root));from car_base.ipc import Client
def status():
    with Client('/tmp/norco_car_base.sock') as client:return client.call('status')
def idle(value):return value['state']=='DISABLED' and value['owner'] is None and all(abs(x)<.1 for x in value['physical_target_rpm']) and all(abs(x)<1 for x in value.get('physical_feedback_rpm') or [])
initial=status();assert idle(initial),'Chassis must be disabled and stopped'
protected=['car-base-controller.service','car-base-ros2.service','car-lidar-frames.service','car-robot-description.service','car-encoder-imu-fusion.service','car-web-controller.service','car-navigation-view.service']
def pids():return {u:subprocess.check_output(['systemctl','show',u,'-p','MainPID','--value'],text=True).strip() for u in protected}
before=pids();backup=root/'logs/source_backups'/('unified_drive_'+datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'));backup.mkdir(parents=True)
for name in manifest['files']:
    saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(root/name,saved)
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2));account=pwd.getpwnam('norco')
try:
    for name in manifest['files']:
        target=root/name;temp=target.with_name(target.name+'.unified_new');shutil.copy2(stage/name,temp);os.chown(temp,account.pw_uid,account.pw_gid);os.chmod(temp,0o644);os.replace(temp,target)
    network=json.loads((root/'config/web_network.json').read_text());hosts=[network['hotspot_address'],network['wired_address']]
    for interface in json.loads(subprocess.check_output(['ip','-j','-4','addr'],text=True)):
        if interface['ifname']=='p2p0':hosts.extend(a['local'] for a in interface.get('addr_info',[]) if a['scope']=='global')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));http={}
    for host in dict.fromkeys(hosts):
        for name,expected in manifest['files'].items():
            endpoint='' if name=='web/index.html' else name.rsplit('/',1)[-1]
            with opener.open('http://'+host+':8080/'+endpoint,timeout=4) as response:data=response.read();assert response.status==200
            assert hashlib.sha256(data).hexdigest()==expected,'HTTP source mismatch: '+name
        http[host]={'verified_assets':6,'status':200}
    final=status();assert idle(final) and final['process_id']==initial['process_id'];assert pids()==before,'Service PID changed during installation'
    result={'status':'deployed','backup':str(backup),'http':http,'protected_pids':before,'service_restarts':[],
            'base':{k:final[k] for k in ['state','owner','physical_target_rpm','process_id']},'motion_commands_sent':False}
    (backup/'acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))
except BaseException as error:
    for name in manifest['files']:shutil.copy2(backup/name,root/name);os.chown(root/name,account.pw_uid,account.pw_gid)
    (backup/'failure.txt').write_text(str(error));raise
