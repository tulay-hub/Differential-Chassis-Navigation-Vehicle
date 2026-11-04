"""Guarded host-side mDNS/metadata update; default checks without writing."""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT=Path('/home/norco/car_controller')
TARGETS={'avahi-daemon.conf':Path('/etc/avahi/avahi-daemon.conf'),'web_network.json':ROOT/'config/web_network.json'}
PRESERVE=('car-base-controller.service','car-base-ros2.service','car-raw-encoder-odom.service',
          'car-navigation-view.service','car-web-controller.service','h7-web-gateway.service','car-lidar-frames.service')

def digest(data):return hashlib.sha256(data).hexdigest()

def run(args,timeout=12):
    result=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if result.returncode:raise RuntimeError('Command failed: '+args[0])
    return result.stdout

def service(name):
    return dict(line.split('=',1) for line in run(['systemctl','show',name,'-p','MainPID','-p','ActiveState','-p','UnitFileState']).splitlines() if '=' in line)

def validate_service_states(states):
    for name in ('car-base-controller.service','car-web-controller.service'):
        if states.get(name,{}).get('ActiveState')!='active':raise RuntimeError('Required control/web service not active: '+name)
    if any(v.get('ActiveState') in ('activating','deactivating','reloading') for v in states.values()):
        raise RuntimeError('Service transition in progress')

def validate_candidates(before,after):
    original=before['avahi-daemon.conf'].decode();candidate=after['avahi-daemon.conf'].decode()
    old=re.findall(r'^allow-interfaces=.*$',original,re.M)
    if len(old)!=1 or set(old[0].split('=',1)[1].split(','))!={'p2p0','wlan0'}:raise ValueError('Avahi baseline differs')
    expected=original.replace(old[0],'allow-interfaces=p2p0,wlan0,eth0',1)
    if candidate!=expected:raise ValueError('Unexpected Avahi change')
    a=json.loads(before['web_network.json']);b=json.loads(after['web_network.json'])
    expected=dict(a,router_admin_ip='192.168.30.1',router_mode='wisp')
    if b!=expected:raise ValueError('Unexpected web network change')

def check_link_identity(row,name,mac,sysfs=Path('/sys/class/net')):
    actual=(sysfs/name/'address').read_text().strip().lower()
    if actual!=mac or 'LOWER_UP' not in row.get('flags',[]):raise RuntimeError('Interface identity/link changed: '+name)

def snapshot():
    links=json.loads(run(['ip','-j','-4','addr']))
    by_name={row['ifname']:row for row in links}
    expected={'eth0':('10:0c:29:01:b1:34','192.168.30.66'),'eth2':('10:0c:29:01:b1:35','192.168.1.50'),
              'p2p0':('3a:7a:cc:25:ab:8d',None),'wlan0':('38:7a:cc:25:ab:8d','192.168.66.1')}
    for name,(mac,address) in expected.items():
        row=by_name.get(name,{})
        check_link_identity(row,name,mac)
        ips=[a['local'] for a in row.get('addr_info',[])]
        if address and address not in ips:raise RuntimeError('Protected address missing: '+name)
    company=[a['local'] for a in by_name['p2p0'].get('addr_info',[]) if not a['local'].startswith('169.254.')]
    if len(company)!=1:raise RuntimeError('Company address unavailable')
    routes=json.loads(run(['ip','-j','-4','route']))
    defaults=[r for r in routes if r.get('dst')=='default']
    if not defaults or any(r.get('dev')!='p2p0' for r in defaults):raise RuntimeError('Company default route changed')
    profile=run(['nmcli','-g','GENERAL.CON-UUID','device','show','p2p0']).strip()
    if profile!='d7636546-f6d2-46d3-b7f2-1046cf29abac':raise RuntimeError('Company Wi-Fi profile changed')
    listing=run(['systemctl','list-units','--type=service','--no-pager','--no-legend','--plain'])
    discovered={line.split()[0] for line in listing.splitlines() if line.split() and re.fullmatch(r'(?:car-|h7-|norco-car-|livox).*\.service',line.split()[0])}
    names=set(PRESERVE)|discovered|{'NetworkManager.service','norco-car-hotspot.service'}
    states={name:service(name) for name in sorted(names)}
    validate_service_states(states)
    sys.path.insert(0,str(ROOT))
    from car_base.ipc import Client
    from car_base.model import load_config
    from car_base.h7_gateway_client import GatewayClient
    with Client(load_config(ROOT/'config/base_controller.json')['socket']) as client:base=client.call('status')
    if base.get('state')!='DISABLED' or base.get('owner') is not None or not 0<=base.get('feedback_age_s',99)<=.3:
        raise RuntimeError('Base is not parked with fresh feedback')
    if any(abs(v)>.2 for v in base.get('physical_feedback_rpm',[999,999])):raise RuntimeError('Wheels are moving')
    gateway=GatewayClient().call('status')
    if gateway.get('active_job') or gateway.get('operation_job'):raise RuntimeError('Navigation/operation in progress')
    return {'company_ip':company[0],'default_routes':[{k:r.get(k) for k in ('dst','dev','gateway','metric')} for r in defaults],
            'services':states,'company_profile':profile,'base_state':base['state']}

def http_ok(address):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://'+address+':8080/',timeout=4) as response:
        if response.status!=200:raise RuntimeError('Web entrance unavailable')

def atomic_write(path,data,metadata):
    fd,name=tempfile.mkstemp(prefix='.router-lan-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.chmod(name,stat.S_IMODE(metadata.st_mode));os.chown(name,metadata.st_uid,metadata.st_gid)
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

def apply_transaction(targets,payload,backup,verify,restart,expected_before=None):
    before={name:path.read_bytes() for name,path in targets.items()}
    if expected_before is not None and before!=expected_before:raise RuntimeError('Concurrent edit before transaction')
    metadata={name:path.stat() for name,path in targets.items()}
    backup.mkdir(parents=True,exist_ok=False,mode=0o700)
    for name,path in targets.items():shutil.copy2(path,backup/name)
    changed=[]
    try:
        for name,path in targets.items():
            if path.read_bytes()!=before[name]:raise RuntimeError('Concurrent edit before write')
            atomic_write(path,payload[name],metadata[name]);changed.append(name)
        restart();return verify()
    except Exception:
        for name in reversed(changed):
            if targets[name].read_bytes()!=payload[name]:raise RuntimeError('Concurrent edit detected; rollback stopped')
            atomic_write(targets[name],before[name],metadata[name])
        restart();raise

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--directory',required=True);parser.add_argument('--apply',action='store_true')
    parser.add_argument('--rollback-backup');args=parser.parse_args();folder=Path(args.directory)
    manifest=json.loads((folder/'candidate_manifest.json').read_text());before={k:p.read_bytes() for k,p in TARGETS.items()}
    helper_hash=manifest.get('helpers',{}).get('apply_host_config.py')
    if helper_hash and digest(Path(__file__).read_bytes())!=helper_hash:raise RuntimeError('Host helper checksum differs')
    payload={k:(folder/'candidate'/k).read_bytes() for k in TARGETS}
    if args.rollback_backup:
        backup=Path(args.rollback_backup)
        if backup.parent!=ROOT/'logs/source_backups' or not backup.name.startswith('router_lan_host_'):raise RuntimeError('Invalid rollback directory')
        if os.geteuid()!=0:raise RuntimeError('Rollback requires sudo')
        state=snapshot()
        for name,path in TARGETS.items():
            if digest(path.read_bytes())!=manifest['files'][name]['candidate_sha256']:raise RuntimeError('Concurrent edit blocks rollback')
            original=(backup/name).read_bytes()
            if digest(original)!=manifest['files'][name]['baseline_sha256']:raise RuntimeError('Rollback checksum differs')
            atomic_write(path,original,path.stat())
        run(['systemctl','restart','avahi-daemon.service'])
        if snapshot()!=state:raise RuntimeError('Protected state changed during rollback')
        print(json.dumps({'status':'host_rolled_back','backup':str(backup)}),flush=True);return
    for name in TARGETS:
        row=manifest['files'][name]
        if digest(before[name])!=row['baseline_sha256'] or digest(payload[name])!=row['candidate_sha256']:raise RuntimeError('File baseline/candidate conflict: '+name)
    validate_candidates(before,payload);state=snapshot()
    print(json.dumps({'event':'host_precheck_passed','state':state,'applied':False},ensure_ascii=False),flush=True)
    if not args.apply:return
    if os.geteuid()!=0:raise RuntimeError('Apply requires sudo')
    if not manifest.get('router_mode_verified'):raise RuntimeError('Router mode was not reviewed')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://192.168.30.1/login.html',timeout=4) as response:
        if b'tenda' not in response.read().lower():raise RuntimeError('Expected router LAN not reachable')
    backup=ROOT/'logs/source_backups'/('router_lan_host_'+time.strftime('%Y%m%dT%H%M%S'))
    def verify():
        after=snapshot()
        if after!=state:raise RuntimeError('Protected route/profile/service state changed')
        if service('avahi-daemon.service')['ActiveState']!='active':raise RuntimeError('Avahi restart failed')
        for address in (state['company_ip'],'192.168.30.66','192.168.66.1'):http_ok(address)
        return {'status':'host_applied','backup':str(backup),'company_preserved':True,'company_ip':state['company_ip'],'radar_preserved':True,
                'services_preserved':True,'wired_control':'192.168.30.66','mdns_interfaces':['p2p0','wlan0','eth0'],'motion_commands_sent':False}
    result=apply_transaction(TARGETS,payload,backup,verify,lambda:run(['systemctl','restart','avahi-daemon.service']),expected_before=before)
    (backup/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False),flush=True)

if __name__=='__main__':main()
