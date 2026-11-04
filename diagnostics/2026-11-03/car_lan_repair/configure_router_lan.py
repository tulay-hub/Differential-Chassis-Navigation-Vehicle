"""Prepared two-stage Tenda LAN switch. No writes unless explicitly --apply."""
import argparse
import getpass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request

from router_protocol import ApplySession,wisp_payload,lan_payload,BACKUP_SHA256

ROOT=Path(__file__).resolve().parent
TENDA_PROFILE='6818149f-abb7-419a-9dae-75765723056d'
COMPANY_PROFILE='cf7db354-1f75-4893-a9eb-22993272d177'
ROUTER_MAC='d8:32:14:e3:d5:60'
ROUTER_IPS=('10.10.24.67','192.168.0.1','192.168.30.1')
SSH_BASE=['-i',str(Path.home()/'.ssh/id_ed25519_car_norco'),'-o','HostKeyAlias=192.168.66.1',
          '-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=6']

def emit(event,**value):
    print(json.dumps({'event':event,**value},ensure_ascii=False),flush=True)

def run(args,timeout=45,check=True):
    result=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if check and result.returncode:raise RuntimeError('Command failed: '+args[0]+'; '+result.stderr[-350:])
    return result

def client_addresses():
    rows=json.loads(run(['ip','-j','-4','addr','show','dev','wlo1']).stdout)
    return [a['local'] for row in rows for a in row.get('addr_info',[]) if a.get('scope')=='global']

def current_profile():return run(['nmcli','-g','GENERAL.CON-UUID','device','show','wlo1']).stdout.strip()

def reconnect_tenda():
    emit('client_reconnecting_to_tenda')
    run(['nmcli','--wait','10','connection','down','uuid',TENDA_PROFILE],check=False)
    run(['nmcli','--wait','40','connection','up','uuid',TENDA_PROFILE,'ifname','wlo1'],timeout=45,check=False)

def wait_client(network,seconds=150):
    wanted=ipaddress.ip_network(network);end=time.monotonic()+seconds;last_reconnect=0
    while time.monotonic()<end:
        addresses=client_addresses()
        if current_profile()==TENDA_PROFILE and any(ipaddress.ip_address(a) in wanted for a in addresses):
            emit('client_subnet_ready',subnet=network,addresses=addresses);return
        if time.monotonic()-last_reconnect>35:
            reconnect_tenda();last_reconnect=time.monotonic()
        time.sleep(3)
    raise TimeoutError('Tenda client did not obtain the expected subnet')

def verify_identity(address):
    if address not in ROUTER_IPS:raise ValueError('Router address outside reviewed plan')
    route=run(['ip','-j','-4','route','get',address]).stdout
    values=json.loads(route)
    if not values or values[0].get('dev')!='wlo1' or values[0].get('gateway'):
        raise RuntimeError('Router is not directly on the client LAN')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://'+address+'/js/macro_config.js',timeout=4) as response:source=response.read().decode()
    if not re.search(r'CONFIG_PRODUCT\s*=\s*[\"\x27]ac10v6[\"\x27]',source):raise RuntimeError('Router model mismatch')
    neighbors=json.loads(run(['ip','-j','neigh','show','to',address,'dev','wlo1']).stdout)
    if not any(row.get('lladdr','').lower()==ROUTER_MAC for row in neighbors):raise RuntimeError('Router MAC mismatch')

def connect_router(address,password,seconds=50):
    end=time.monotonic()+seconds;last=None
    while time.monotonic()<end:
        try:verify_identity(address);break
        except Exception as error:last=type(error).__name__;time.sleep(3)
    else:raise TimeoutError('Reviewed router did not become reachable: '+str(last))
    session=ApplySession('http://'+address,apply_enabled=True);session.login(password,emit=False)
    status=session.json_read('/goform/GetRouterStatus')
    if status.get('deviceName')!='ac10v6' or status.get('lanMAC','').lower()!=ROUTER_MAC:raise RuntimeError('Authenticated router identity mismatch')
    return session,status

def ssh(address,command,timeout=35,check=True):
    return run(['ssh','-S','none',*SSH_BASE,'norco@'+address,command],timeout=timeout,check=check)

def verify_local_plan():
    manifest=json.loads((ROOT/'candidate_manifest.json').read_text())
    if not manifest.get('router_mode_verified'):raise RuntimeError('WISP capability not verified')
    backup=(ROOT/'private/router_configuration_before.cfg').read_bytes()
    if hashlib.sha256(backup).hexdigest()!=BACKUP_SHA256:raise RuntimeError('Original router backup changed')
    for name,row in manifest['files'].items():
        if hashlib.sha256((ROOT/'candidate'/name).read_bytes()).hexdigest()!=row['candidate_sha256']:raise RuntimeError('Host candidate changed')
    for name,expected in manifest.get('helpers',{}).items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=expected:raise RuntimeError('Reviewed helper changed: '+name)
    # The 30.66 static address must never be issued by the router's DHCP pool.
    before=json.loads((ROOT/'private/lan_before.json').read_text());lan_payload(before)
    if current_profile()!=TENDA_PROFILE:raise RuntimeError('Operator is not connected to reviewed Tenda Wi-Fi')
    if run(['nmcli','-g','ipv4.method','connection','show','uuid',TENDA_PROFILE]).stdout.strip()!='auto':raise RuntimeError('Tenda client is not configured for DHCP')
    return manifest

def host_action(rollback=None,precheck=False,address='192.168.30.66'):
    stage='/tmp/car-router-lan-host-20261103'
    ssh(address,'mkdir -m 700 -p '+stage+'/candidate')
    names=['apply_host_config.py','candidate_manifest.json']
    run(['scp',*SSH_BASE,*[str(ROOT/name) for name in names],'norco@'+address+':'+stage+'/'])
    run(['scp',*SSH_BASE,str(ROOT/'candidate/avahi-daemon.conf'),str(ROOT/'candidate/web_network.json'),
         'norco@'+address+':'+stage+'/candidate/'])
    command=('' if precheck else 'sudo -n ')+'/usr/bin/python3 -B '+stage+'/apply_host_config.py --directory '+stage
    command+=(' --rollback-backup '+shlex.quote(rollback)) if rollback else ('' if precheck else ' --apply')
    result=ssh(address,command,timeout=50)
    rows=[]
    for line in result.stdout.splitlines():
        try:rows.append(json.loads(line))
        except ValueError:pass
    if not rows:raise RuntimeError('Host did not return a verification record')
    return rows[-1]

def client_verify(company_ip):
    end=time.monotonic()+45;addresses=set()
    while time.monotonic()<end:
        result=run(['getent','ahostsv4','norco.local'],check=False,timeout=6)
        addresses={line.split()[0] for line in result.stdout.splitlines() if line.split()}
        if addresses=={'192.168.30.66'}:break
        time.sleep(2)
    else:raise RuntimeError('norco.local did not resolve exclusively to the car LAN address')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    checks=[]
    for address in ('norco.local','192.168.30.66'):
        with opener.open('http://'+address+':8080/',timeout=5) as response:body=response.read();code=response.status
        if code!=200:raise RuntimeError('Web control entrance unavailable')
        checks.append({'host':address,'http':code,'bytes':len(body)})
    route=json.loads(run(['ip','-j','-4','route','get','192.168.30.66']).stdout)[0]
    if route.get('dev')!='wlo1' or route.get('gateway'):raise RuntimeError('Control traffic is not on the local LAN')
    hostname=ssh('norco.local','hostname').stdout.strip()
    if hostname!='norco':raise RuntimeError('SSH host verification failed')
    dhcp=run(['nmcli','-g','DHCP4.OPTION','device','show','wlo1']).stdout
    server=re.search(r'dhcp_server_identifier\s*=\s*([0-9.]+)',dhcp)
    if not server or server[1]!='192.168.30.1':raise RuntimeError('Client DHCP is not supplied by the independent Tenda LAN')
    uplink=ssh(company_ip,'hostname',timeout=15,check=False)
    internet=False
    try:
        with opener.open('https://www.baidu.com/',timeout=8) as response:internet=response.status==200
    except Exception:pass
    return {'internet_reachable':internet,'resolved_addresses':sorted(addresses),'web':checks,'control_route':route,'ssh_hostname':hostname,
            'dhcp_server':server[1],'router_company_uplink_reachable':uplink.returncode==0 and uplink.stdout.strip()=='norco'}

def rollback_router(password):
    reconnect_tenda();time.sleep(3)
    session=None;selected=None
    for address in reversed(ROUTER_IPS):
        try:
            verify_identity(address);session,_=connect_router(address,password,seconds=5)
            selected=address;break
        except Exception:continue
    if selected is None:raise RuntimeError('Could not verify router identity for rollback; manual recovery required')
    emit('restoring_original_router_backup',address=selected)
    try:session.restore_backup((ROOT/'private/router_configuration_before.cfg').read_bytes())
    except urllib.error.HTTPError:raise
    except (urllib.error.URLError,TimeoutError,ConnectionError):emit('restore_response_interrupted_checking_state')
    # Never resubmit an upload whose response was lost during reboot.
    wait_client('10.10.24.0/24',seconds=170)
    return {'original_router_backup_restored':True}

def watch_client(done):
    end=time.monotonic()+600
    while time.monotonic()<end:
        if done.exists():return
        time.sleep(5)
    run(['nmcli','--wait','40','connection','up','uuid',COMPANY_PROFILE,'ifname','wlo1'],timeout=45,check=False)

def worker(password):
    result_path=ROOT/'apply_result.json';done=ROOT/'worker_done';done.unlink(missing_ok=True)
    watcher=subprocess.Popen([sys.executable,'-u','-B',str(Path(__file__)),'--apply','--watch-client'],
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    changed=False;host_backup=None;result={};success=False;network_restored=False;management_available=False
    try:
        manifest=verify_local_plan()
        guard=host_action(precheck=True,address=manifest['company_ip_before'])
        if guard.get('event')!='host_precheck_passed' or guard.get('applied') is not False:raise RuntimeError('Fresh robot guard did not pass')
        emit('fresh_robot_guard_passed')
        before=json.loads((ROOT/'private/wisp_before.json').read_text())
        initial,status=connect_router('10.10.24.67',password)
        actual=initial.json_read('/goform/WifiExtraGet')
        for key in ('wl_mode','ssid','mac','security','wifi_chkHz','handset'):
            if actual.get(key)!=before.get(key):raise RuntimeError('Upstream/mode baseline changed: '+key)
        if status.get('workMode')!='client+ap':raise RuntimeError('Router is no longer in the reviewed repeater mode')
        payload=wisp_payload(actual);emit('switching_to_wisp',upstream_ssid=actual['ssid'])
        try:initial.submit('/goform/WifiExtraSet',payload);changed=True
        except urllib.error.HTTPError:raise
        except (urllib.error.URLError,TimeoutError,ConnectionError):changed=True;emit('mode_response_interrupted_checking_state')
        wait_client('192.168.0.0/24')
        middle,status=connect_router('192.168.0.1',password)
        if status.get('workMode')!='wisp':raise RuntimeError('WISP mode was not accepted')
        wifi=middle.json_read('/goform/WifiExtraGet')
        if any(wifi.get(k)!=actual.get(k) for k in ('ssid','mac','wpapsk_key')):raise RuntimeError('Upstream Wi-Fi changed unexpectedly')
        lan=middle.json_read('/goform/AdvGetLanIp');emit('configuring_independent_lan',address='192.168.30.1')
        try:middle.submit('/goform/AdvSetLanip',lan_payload(lan))
        except urllib.error.HTTPError:raise
        except (urllib.error.URLError,TimeoutError,ConnectionError):emit('lan_response_interrupted_checking_state')
        reconnect_tenda();wait_client('192.168.30.0/24')
        final,status=connect_router('192.168.30.1',password)
        lan=final.json_read('/goform/AdvGetLanIp')
        if status.get('workMode')!='wisp' or status.get('lanIP')!='192.168.30.1':raise RuntimeError('Final router mode/address differs')
        if any(lan.get(k)!=v for k,v in {'dhcpEn':'1','startIp':'192.168.30.100','endIp':'192.168.30.200'}.items()):raise RuntimeError('Final DHCP pool differs')
        if (status.get('wl24gName'),status.get('wl5gName'))!=('Tenda_E3D560','Tenda_E3D560_5G'):raise RuntimeError('Client Wi-Fi names changed')
        emit('updating_host_mdns');host=host_action();host_backup=host['backup']
        validation=client_verify(host['company_ip'])
        fallback=False
        if not validation.get('internet_reachable',False):
            emit('local_control_verified_restoring_operator_company_management')
            fallback=run(['nmcli','--wait','40','connection','up','uuid',COMPANY_PROFILE,'ifname','wlo1'],timeout=45,check=False).returncode==0
        management_available=validation.get('internet_reachable',False) or fallback
        result={'status':'applied_verified' if management_available else 'local_control_verified_management_pending','router_mode':'wisp','router_lan':'192.168.30.1','host':host,'client':validation,
                'operator_company_fallback':fallback,'company_wifi_disabled':False,'motion_commands_sent':False,'company_disconnect_test_performed':False}
        result['recovery_watcher_active']=not management_available
        success=True;emit('network_configuration_verified',**result)
    except Exception as error:
        failures=[]
        if host_backup:
            try:host_action(rollback=host_backup)
            except Exception as e:failures.append('Host rollback: '+str(e))
        if changed:
            try:rollback_router(password);network_restored=True
            except Exception as e:failures.append(str(e))
        result={'status':'failed','error':str(error),'rollback_errors':failures,'motion_commands_sent':False}
        emit('configuration_failed',**result)
    finally:
        password=None;result_path.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        if (success and management_available) or not changed or network_restored:
            done.write_text('done\n');watcher.terminate()
        # On failure the independent watchdog can still restore company Wi-Fi on
        # the OPERATOR computer. It never changes the robot's p2p0 connection.

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');parser.add_argument('--worker',action='store_true');parser.add_argument('--watch-client',action='store_true')
    args=parser.parse_args()
    if args.watch_client:
        if not args.apply:raise RuntimeError('Network recovery watcher requires explicit --apply')
        watch_client(ROOT/'worker_done');return
    if args.worker:
        if not args.apply:raise RuntimeError('Worker requires --apply')
        worker(sys.stdin.readline().rstrip('\n'));return
    manifest=verify_local_plan()
    if not args.apply:
        emit('plan_checked_no_changes',router_mode=manifest['router_mode_candidate'],router_lan=manifest['planned_router_lan'],
             car_control=manifest['existing_car_control'],company_preserved=True,apply_required=True);return
    password=getpass.getpass('Router administrator password (RAM only): ')
    log_path=ROOT/'apply.log';fd=os.open(log_path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as log:
        process=subprocess.Popen([sys.executable,'-u','-B',str(Path(__file__)),'--apply','--worker'],
            stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,text=True,start_new_session=True)
        process.stdin.write(password+'\n');process.stdin.close()
    password=None;emit('detached_worker_started',pid=process.pid,log=str(log_path),result=str(ROOT/'apply_result.json'))

if __name__=='__main__':main()
