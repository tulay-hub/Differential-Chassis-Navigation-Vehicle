"""Apply only after approval: rebased web UI and durable mapping captures."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT=Path('/home/norco/car_controller')
FILES={'car_base/mapping_capture.py', 'web/map_manager.js', 'web/index.html', 'car_base/api_contract.py', 'web/navigation.js', 'web/h7_gateway_ui.js', 'car_base/web_server.py', 'web/style.css', 'car_base/map_store.py', 'web/app.js'}
BASE='car-base-controller.service'
WEB='car-web-controller.service'

def run(args):
    r=subprocess.run(args,capture_output=True,text=True,timeout=45)
    if r.returncode:raise RuntimeError('Command failed: '+' '.join(args)+'; '+r.stderr[-1000:])
    return r.stdout

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
def emit(**value):print(json.dumps(value,ensure_ascii=False),flush=True)
def unit(name):return dict(x.split('=',1) for x in run(['systemctl','show',name,'-p','MainPID','-p','ActiveState','-p','UnitFileState']).splitlines())
def ctl(op,name):return run(['sudo','-n','systemctl',op,name])

def base_status():
    from car_base.ipc import Client
    from car_base.model import load_config
    with Client(load_config(ROOT/'config/base_controller.json')['socket']) as c:return c.call('status')

def parked():
    s=base_status()
    if (s['state']!='DISABLED' or s['owner'] is not None or not 0<=s.get('feedback_age_s',99)<=.3 or
        any(abs(v)>.2 for v in s['physical_feedback_rpm']) or any(abs(v)>.01 for v in s['physical_target_rpm'])):
        raise RuntimeError('Chassis is not parked; no changes allowed')
    return s

def quiet_gateway():
    from car_base.h7_gateway_client import GatewayClient
    s=GatewayClient().call('status')
    if s.get('active_job') or s.get('operation_job'):raise RuntimeError('Active navigation or mode operation')
    return {k:s.get(k) for k in ('mode','active_job','operation_job','active_map')}

def protected():
    names={line.split()[0] for line in run(['systemctl','list-units','--type=service','--no-pager','--no-legend','--plain']).splitlines()
           if line.split() and line.split()[0].startswith(('car-','h7-','livox','norco-car-'))}
    return {n:unit(n) for n in sorted(names-{WEB})}

def network():
    links=json.loads(run(['ip','-j','-4','addr']))
    return {'addresses':{r['ifname']:[a['local']+'/'+str(a['prefixlen']) for a in r.get('addr_info',[])] for r in links},
            'routes':json.loads(run(['ip','-j','-4','route'])),
            'config_sha256':{str(p):digest(p) for p in (ROOT/'config/base_controller.json',ROOT/'config/web_network.json',Path('/etc/avahi/avahi-daemon.conf'))}}

def map_files():
    return {str(p):digest(p) for folder in (Path('/home/norco/h7_mapping_ws/maps'),ROOT/'data/map_workspace')
            for p in folder.rglob('*') if p.is_file() and p.suffix in ('.yaml','.pgm','.png')}

def atomic(path,data,metadata):
    fd,name=tempfile.mkstemp(prefix='.manual-control-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.chmod(name,stat.S_IMODE(metadata.st_mode) if metadata is not None else 0o644);os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

def wait(check,seconds=25):
    end=time.monotonic()+seconds;last=None
    while time.monotonic()<end:
        try:return check()
        except Exception as e:last=e;time.sleep(.25)
    raise RuntimeError('Verification timeout: '+str(last))

def http_verify(manifest,addresses):
    op=urllib.request.build_opener(urllib.request.ProxyHandler({}));out=[]
    for address in addresses:
        origin='http://'+address+':8080'
        with op.open(origin+'/',timeout=4) as r:
            if r.status!=200:raise RuntimeError('Root unavailable')
        with op.open(origin+'/app.js',timeout=4) as r:data=r.read()
        if hashlib.sha256(data).hexdigest()!=manifest['files']['web/app.js']['candidate_sha256']:raise RuntimeError('Served JS checksum mismatch')
        with op.open(origin+'/navigation.js',timeout=4) as r:nav=r.read()
        if hashlib.sha256(nav).hexdigest()!=manifest['files']['web/navigation.js']['candidate_sha256']:raise RuntimeError('Served navigation checksum mismatch')
        try:op.open(origin+'/api/v1/status',timeout=4)
        except urllib.error.HTTPError as e:
            if e.code!=401:raise
        else:raise RuntimeError('Unauthenticated API unexpectedly permitted')
        out.append({'origin':origin,'root_http':200,'app_js_matches':True,'unauthenticated_status':401})
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument('--directory',required=True);p.add_argument('--apply',action='store_true');a=p.parse_args()
    folder=Path(a.directory);sys.path.insert(0,str(ROOT))
    manifest=json.loads((folder/'deployment_manifest.json').read_text())
    if set(manifest['files'])!=FILES:raise RuntimeError('Unexpected deployment file set')
    metadata={};payload={}
    for name,row in manifest['files'].items():
        path=ROOT/name
        if path.is_symlink() or digest(path)!=row['baseline_sha256']:raise RuntimeError('Baseline changed: '+name)
        data=(folder/'candidate'/name).read_bytes()
        if hashlib.sha256(data).hexdigest()!=row['candidate_sha256']:raise RuntimeError('Candidate changed: '+name)
        if name.endswith('.py'):ast.parse(data,filename=name)
        payload[name]=data;metadata[name]=path.stat() if path.exists() else None
    before={'base':parked(),'gateway':quiet_gateway(),'protected':protected(),'network':network(),'maps':map_files(),
            'services':{BASE:unit(BASE),WEB:unit(WEB)}}
    if any(v['ActiveState']!='active' for v in before['services'].values()):raise RuntimeError('Required service not active')
    emit(event='deployment_precheck_passed',parked=True,files=len(FILES),apply=a.apply)
    (folder/'precheck.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n')
    if not a.apply:return
    backup=ROOT/'logs/source_backups'/('mapping_workflow_rebased_'+time.strftime('%Y%m%dT%H%M%S'))
    backup.mkdir(parents=True,mode=0o700)
    for name in FILES:
        dst=backup/name;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/name,dst) if (ROOT/name).exists() else None
    (backup/'before.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n')
    changed=[];web_stopped=False
    try:
        ctl('stop',WEB);web_stopped=True
        handoff=parked();quiet_gateway()
        if protected()!=before['protected'] or network()!=before['network']:raise RuntimeError('Protected state changed before write')
        for name in manifest['files']:
            if digest(ROOT/name)!=manifest['files'][name]['baseline_sha256']:raise RuntimeError('Concurrent edit: '+name)
            atomic(ROOT/name,payload[name],metadata[name]);changed.append(name)
        after_base=parked()
        if after_base['process_id']!=before['base']['process_id']:raise RuntimeError('Base process changed')
        if after_base['odometry']!=handoff['odometry']:raise RuntimeError('Odometry changed while parked')
        ctl('start',WEB)
        addresses=['192.168.66.1','192.168.30.66']
        addresses.extend(ip.split('/')[0] for ip in before['network']['addresses'].get('p2p0',[]))
        http=wait(lambda:http_verify(manifest,addresses))
        if protected()!=before['protected']:raise RuntimeError('Protected service state/PID changed')
        if network()!=before['network']:raise RuntimeError('Network or safety configuration changed')
        if map_files()!=before['maps']:raise RuntimeError('Map export changed')
        if quiet_gateway()!=before['gateway']:raise RuntimeError('Gateway state changed')
        for name,row in manifest['files'].items():
            if digest(ROOT/name)!=row['candidate_sha256']:raise RuntimeError('Post-install checksum mismatch')
        result={'status':'deployed_verified_no_motion_test','backup':str(backup),'base_before':before['base'],'base_after':after_base,
                'services':{BASE:unit(BASE),WEB:unit(WEB)},'protected_services_unchanged':True,'network_unchanged':True,
                'map_exports_unchanged':True,'http':http,'motion_commands_sent':False,
                'base_internal_odometry_preserved':True,'robot_company_wifi_preserved':True}
        (backup/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        (folder/'deployment_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');emit(**result)
    except Exception as e:
        errors=[]
        try:ctl('stop',WEB)
        except Exception as err:errors.append(str(err))
        for name in reversed(changed):
            try:
                if digest(ROOT/name)!=manifest['files'][name]['candidate_sha256']:raise RuntimeError('Concurrent edit blocks rollback: '+name)
                atomic(ROOT/name,(backup/name).read_bytes(),metadata[name]) if metadata[name] is not None else (ROOT/name).unlink()
            except Exception as err:errors.append(str(err))
        if web_stopped:
            try:ctl('start',WEB)
            except Exception as err:errors.append(str(err))
        result={'status':'failed_rolled_back' if not errors else 'failed_recovery_required','error':str(e),'rollback_errors':errors,'backup':str(backup)}
        (folder/'deployment_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');emit(**result);raise

if __name__=='__main__':main()
