"""Deploy reviewed scan/map/icon files; keep chassis and upstream ROS services."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

manifest=__MANIFEST__;root=Path('/home/norco/car_controller');stage=Path(manifest['candidate'])
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
for name,value in manifest['expected'].items():
    assert digest(root/name)==value,'Production source changed: '+name
    assert digest(stage/'app'/name)==manifest['files'][name],'Candidate source changed: '+name
acceptance=json.loads((stage/'acceptance.json').read_text());assert acceptance['map_save_http_verified'] and acceptance['sensor_subscriptions']=={'/scan_merged':['sensor_msgs/msg/LaserScan']}
sys.path.insert(0,str(root));from car_base.ipc import Client
def status():
    with Client('/tmp/norco_car_base.sock') as client:return client.call('status')
def idle(s):return s['state']=='DISABLED' and s['owner'] is None and all(abs(v)<.1 for v in s['physical_target_rpm']) and all(abs(v)<1 for v in s.get('physical_feedback_rpm') or [])
initial=status();assert idle(initial),'Chassis must be stopped and disabled'
protected=['car-base-controller.service','car-base-ros2.service','car-lidar-frames.service','car-robot-description.service','car-encoder-imu-fusion.service']
changed=['car-web-controller.service','car-navigation-view.service']
def pids():return {u:subprocess.check_output(['systemctl','show',u,'-p','MainPID','--value'],text=True).strip() for u in protected}
before=pids();account=pwd.getpwnam('norco');target=Path('/home/norco/h7_mapping_ws/maps');assert target.is_dir()
original_maps={str(p):digest(p) for p in target.iterdir() if p.is_file()}
backup=root/'logs/source_backups'/('scan_map_files_'+datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'));backup.mkdir(parents=True,mode=0o700)
old={}
for name in manifest['files']:
    p=root/name
    if p.exists():
        saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,saved);old[name]=str(saved)
    else:old[name]=None
(backup/'files.json').write_text(json.dumps(old,indent=2))
def systemctl(*args):subprocess.run(['systemctl',*args],check=True,capture_output=True,text=True)
def restore():
    subprocess.run(['systemctl','stop',*changed],capture_output=True)
    for name,saved in old.items():
        p=root/name
        if saved:shutil.copy2(saved,p);os.chown(p,account.pw_uid,account.pw_gid)
        else:p.unlink(missing_ok=True)
    systemctl('start','car-navigation-view.service');systemctl('start','car-web-controller.service')
def interrupted(signum,frame):raise RuntimeError('Interrupted: '+str(signum))
for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,interrupted)
try:
    systemctl('stop',*changed);assert idle(status())
    source_db=root/'data/map_workspace/workspace.sqlite3'
    with sqlite3.connect('file:'+str(source_db)+'?mode=ro',uri=True) as source,sqlite3.connect(backup/'workspace.sqlite3') as saved:source.backup(saved)
    for name in manifest['files']:
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name(p.name+'.scan_maps_new');shutil.copy2(stage/'app'/name,tmp);os.chmod(tmp,0o644);os.chown(tmp,account.pw_uid,account.pw_gid);os.replace(tmp,p)
    sync=subprocess.run(['/usr/bin/python3','-B',str(root/'scripts/sync_web_maps.py'),'--map-store',str(source_db.parent),'--export-dir',str(target)],user=account.pw_uid,group=account.pw_gid,check=True,capture_output=True,text=True)
    exported=json.loads(sync.stdout)
    systemctl('start','car-navigation-view.service');systemctl('start','car-web-controller.service')
    from car_base.navigation_data import NavigationCache
    cache=NavigationCache();deadline=time.monotonic()+30
    while True:
        cloud=cache.pointcloud()
        if cache.snapshot()['available'] and cloud['available'] and cloud.get('sources')==['/scan_merged'] and cloud.get('kind')=='laser_scan_2d':break
        assert time.monotonic()<deadline,'No fresh /scan_merged display data';time.sleep(.3)
    network=json.loads((root/'config/web_network.json').read_text());hosts=[network['hotspot_address'],network['wired_address']]
    for interface in json.loads(subprocess.check_output(['ip','-j','-4','addr'],text=True)):
        if interface['ifname']=='p2p0':hosts.extend(a['local'] for a in interface.get('addr_info',[]) if a['scope']=='global')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));http={}
    for host in dict.fromkeys(hosts):
        for name,value in manifest['files'].items():
            if not name.startswith('web/'):continue
            endpoint='' if name.endswith('index.html') else name.rsplit('/',1)[-1];deadline=time.monotonic()+20
            while True:
                try:
                    with opener.open('http://'+host+':8080/'+endpoint,timeout=3) as response:data=response.read();assert response.status==200
                    break
                except (urllib.error.URLError,ConnectionError,TimeoutError):
                    if time.monotonic()>=deadline:raise
                    time.sleep(.5)
            assert hashlib.sha256(data).hexdigest()==value
        http[host]=200
    differences=[name for name,old_hash in original_maps.items() if digest(Path(name))!=old_hash]
    with sqlite3.connect(backup/'workspace.sqlite3') as old_db,sqlite3.connect('file:'+str(source_db)+'?mode=ro',uri=True) as current:
        for table in ['maps','waypoints','tasks']:
            ids={r[0] for r in old_db.execute('SELECT id FROM '+table)};now={r[0] for r in current.execute('SELECT id FROM '+table)};assert ids<=now,'Existing '+table+' IDs missing'
    final=status();assert idle(final) and final['process_id']==initial['process_id'];assert pids()==before,'Protected service changed'
    result={'status':'deployed','backup':str(backup),'changed_services':changed,'protected_pids':before,'http':http,'map_export':exported,
            'preexisting_map_files_changed':differences,'scan':{k:v for k,v in cloud.items() if k not in ('points','outline')},'scan_points':len(cloud['points']),
            'base':{k:final[k] for k in ['state','owner','physical_target_rpm','process_id']},'motion_commands_sent':False}
    (backup/'acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False))
except BaseException as error:
    restore();(backup/'failure.txt').write_text(str(error));raise
