"""Apply the explicitly approved H7 web gateway bundle with bounded rollback."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

ROOT=Path('/home/norco/car_controller')
SERVICE=Path('/etc/systemd/system/h7-web-gateway.service')
RESTART=('car-base-ros2.service','car-navigation-view.service','car-web-controller.service')
PRESERVE=('car-base-controller.service','car-robot-description.service','car-lidar-frames.service')
BLOCKED_NODES={'controller_server','planner_server','bt_navigator','velocity_smoother'}

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def emit(event,**value):print(json.dumps({'event':event,**value},ensure_ascii=False),flush=True)
def run(args,timeout=25,check=True):
    result=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if check and result.returncode:raise RuntimeError('命令失败：'+' '.join(args)+'；'+result.stderr[-1800:])
    return result

def sudo_systemctl(*args):return run(['sudo','-n','systemctl',*args],timeout=45)
def service_state(name):
    result=run(['systemctl','show',name,'-p','ActiveState','-p','MainPID','-p','UnitFileState'])
    return dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)

def base_status():
    sys.path.insert(0,str(ROOT))
    from car_base.ipc import Client
    from car_base.model import load_config
    with Client(load_config(ROOT/'config/base_controller.json')['socket']) as client:return client.call('status')

def parked():
    value=base_status();age=value.get('feedback_age_s');speeds=value.get('physical_feedback_rpm')
    if (value.get('state')!='DISABLED' or value.get('owner') is not None or
        type(age) not in (int,float) or not 0<=age<=.3 or not isinstance(speeds,list) or len(speeds)!=2 or
        any(type(x) not in (int,float) or abs(x)>.2 for x in speeds) or
        any(abs(x)>.01 for x in value.get('physical_target_rpm',[999,999]))):
        raise RuntimeError('底盘未确认停稳，停止部署')
    return {key:value.get(key) for key in ('state','owner','feedback_age_s','physical_target_rpm','physical_feedback_rpm','process_id')}

def graph_nodes():
    result=run(['/bin/bash','-c','source /opt/ros/humble/setup.bash && timeout 8 ros2 node list'],timeout=12)
    return sorted(set(line.strip() for line in result.stdout.splitlines() if line.startswith('/')))

def external_processes():
    protected={}
    executables={'amcl','map_server','dual_fusion_cpp','pointcloud_to_laserscan_node','livox_ros_driver2_node','async_slam_toolbox_node','rviz2'}
    for directory in Path('/proc').iterdir():
        if not directory.name.isdigit():continue
        try:
            parts=[x.decode(errors='replace') for x in (directory/'cmdline').read_bytes().split(b'\0') if x]
            if not parts or Path(parts[0]).name not in executables:continue
            process_stat=(directory/'stat').read_text();tail=process_stat.rsplit(')',1)[1].split()
            protected[directory.name]={'executable':Path(parts[0]).name,'start_ticks':tail[19]}
        except (OSError,IndexError):continue
    return protected

def no_velocity_publisher():
    result=run(['/bin/bash','-c','source /opt/ros/humble/setup.bash && timeout 6 ros2 topic info /cmd_vel'],timeout=10)
    if 'Publisher count: 0' not in result.stdout:raise RuntimeError('/cmd_vel 当前存在发布者，停止部署')

def data_snapshot():
    output={}
    for directory in (ROOT/'data/map_workspace',Path('/home/norco/h7_mapping_ws/maps')):
        for path in directory.rglob('*') if directory.is_dir() else []:
            if path.is_file() and not path.is_symlink():output[str(path)]=digest(path)
    return output

def atomic_write(path,data,mode):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.h7-deploy-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.chmod(tmp,mode);os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def wait_for(fn,seconds):
    end=time.monotonic()+seconds;last=None
    while time.monotonic()<end:
        try:
            value=fn()
            if value:return value
        except Exception as error:last=error
        time.sleep(.3)
    raise RuntimeError('部署验证等待超时：'+str(last))

def load_bundle(bundle,stage,sha):
    if digest(bundle)!=sha:raise RuntimeError('部署包 SHA256 不一致')
    payload={}
    with tarfile.open(bundle,'r:gz') as tar:
        members=tar.getmembers()
        if len(members)>100 or sum(item.size for item in members)>20_000_000:raise RuntimeError('部署包超出限制')
        for item in members:
            if not item.isfile() or item.name.startswith('/') or '..' in PurePosixPath(item.name).parts:raise RuntimeError('部署包路径非法')
            if item.name in payload:raise RuntimeError('部署包存在重复路径')
            payload[item.name]=tar.extractfile(item).read()
    manifest=json.loads(payload['manifest.json']);project=manifest['project_files']
    expected={'manifest.json','systemd/h7-web-gateway.service'}|{'project/'+n for n in project}
    if set(payload)!=expected or manifest['target_root']!=str(ROOT) or manifest['service_target']!=str(SERVICE):raise RuntimeError('部署包清单不符')
    for name,h in project.items():
        if PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts:raise RuntimeError('项目路径非法')
        if hashlib.sha256(payload['project/'+name]).hexdigest()!=h:raise RuntimeError('包内文件哈希不符：'+name)
    if hashlib.sha256(payload['systemd/h7-web-gateway.service']).hexdigest()!=manifest['service_sha256']:raise RuntimeError('包内服务哈希不符')
    for name,data in payload.items():
        path=stage/'candidate'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    return manifest,payload

def precheck(manifest,stage):
    conflicts=[];baseline=manifest['existing_baseline_sha256']
    for name in manifest['project_files']:
        path=ROOT/name
        if path.is_symlink():conflicts.append(name+' 是符号链接')
        elif name in baseline:
            if not path.is_file() or digest(path)!=baseline[name]:conflicts.append(name+' 已变化')
        elif path.exists():conflicts.append(name+' 新路径已被占用')
    if conflicts:raise RuntimeError('基线冲突：'+'；'.join(conflicts))
    if SERVICE.exists() or SERVICE.is_symlink():raise RuntimeError('网关服务目标路径已存在')
    run(['sudo','-n','true'])
    run(['/usr/bin/python3','-B','-m','compileall','-q',str(stage/'candidate/project/car_base'),str(stage/'candidate/project/scripts')])
    for name in ('h7_gateway_process.sh','start_h7_web_gateway.sh'):
        run(['/bin/bash','-n',str(stage/'candidate/project/scripts'/name)])
    run(['systemd-analyze','verify',str(stage/'candidate/systemd/h7-web-gateway.service')])
    base=parked();nodes=graph_nodes()
    conflicts=sorted({name.rsplit('/',1)[-1] for name in nodes}&BLOCKED_NODES)
    if conflicts:raise RuntimeError('检测到其他窗口运行的导航控制节点：'+', '.join(conflicts))
    if '/slam_toolbox' in nodes and '/amcl' in nodes:raise RuntimeError('SLAM 与 AMCL 同时运行，停止部署')
    no_velocity_publisher()
    states={name:service_state(name) for name in RESTART+PRESERVE}
    if any(states[name].get('ActiveState')!='active' for name in RESTART+PRESERVE):raise RuntimeError('原服务状态不符合预期，停止部署')
    return {'base':base,'nodes':nodes,'services':states,'external_processes':external_processes(),
            'raw_odom_service':service_state('car-raw-encoder-odom.service'),
            'baseline_files':len(baseline),'new_files':len(manifest['project_files'])-len(baseline)}

def verify(manifest,before,data_before):
    for name,h in manifest['project_files'].items():
        if digest(ROOT/name)!=h:raise RuntimeError('已安装文件不符：'+name)
    if digest(SERVICE)!=manifest['service_sha256']:raise RuntimeError('服务文件哈希不符')
    names=RESTART+PRESERVE+('h7-web-gateway.service',)
    states=wait_for(lambda:({n:service_state(n) for n in names}) if all(service_state(n).get('ActiveState')=='active' for n in names) else None,20)
    for name in PRESERVE:
        if states[name]['MainPID']!=before['services'][name]['MainPID']:raise RuntimeError('应保留服务的进程发生变化：'+name)
    current_external=external_processes()
    for pid,identity in before.get('external_processes',{}).items():
        if current_external.get(pid)!=identity:raise RuntimeError('应保留的外部 ROS 进程发生变化：'+pid)
    raw_odom=service_state('car-raw-encoder-odom.service')
    if before['raw_odom_service'].get('ActiveState')=='active' and raw_odom.get('MainPID')!=before['raw_odom_service'].get('MainPID'):
        raise RuntimeError('原始编码器里程计服务进程发生变化')
    base=wait_for(parked,12)
    from car_base.h7_gateway_client import GatewayClient
    from car_base.navigation_data import NavigationCache
    gateway=GatewayClient()
    def ready_gateway():
        value=gateway.call('status')
        return value if value['readiness'].get('velocity_bridge_ready') and NavigationCache().snapshot().get('available') else None
    status=wait_for(ready_gateway,20)
    if status.get('active_job') or status.get('operation_job') or status.get('active_map') or status.get('mode')!='IDLE':raise RuntimeError('网关启动时出现非空任务')
    if any(status.get('managed_processes',{}).values()):raise RuntimeError('网关意外启动受管理进程')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));http=[]
    for host in ('192.168.66.1','192.168.30.66','10.10.24.188'):
        origin='http://'+host+':8080'
        with opener.open(origin+'/',timeout=5) as response:html=response.read();code=response.status
        if code!=200 or b'h7_gateway_ui.js' not in html or b'prepareNavInputs' not in html:raise RuntimeError('网页内容未更新：'+host)
        with opener.open(origin+'/h7_gateway_ui.js',timeout=5) as response:data=response.read()
        if hashlib.sha256(data).hexdigest()!=manifest['project_files']['web/h7_gateway_ui.js']:raise RuntimeError('网页脚本不匹配：'+host)
        try:opener.open(origin+'/api/v1/navigation/readiness',timeout=5)
        except urllib.error.HTTPError as error:
            if error.code!=401:raise RuntimeError('未登录接口行为异常：'+host)
        else:raise RuntimeError('未登录接口意外放行')
        http.append({'address':origin+'/','http':200,'authenticated_api_requires_login':True})
    if data_snapshot()!=data_before:raise RuntimeError('地图或现有地图数据库发生变化')
    nodes=graph_nodes()
    if {name.rsplit('/',1)[-1] for name in nodes}&BLOCKED_NODES:raise RuntimeError('部署后意外出现导航控制节点')
    return {'services':states,'base':base,'gateway':status,'http':http,'nodes':nodes,
            'external_processes_preserved':current_external,'raw_odom_service':raw_odom,
            'maps_and_existing_database_unchanged':True,'motion_commands_sent':False}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--bundle',required=True);parser.add_argument('--stage',required=True);parser.add_argument('--sha256',required=True);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    stage=Path(args.stage);stage.mkdir(parents=True,exist_ok=True,mode=0o700)
    lock=open('/tmp/h7_web_navigation_deploy.lock','a');fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    manifest,payload=load_bundle(Path(args.bundle),stage,args.sha256)
    before=precheck(manifest,stage);(stage/'precheck.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n')
    emit('precheck_passed',**before)
    if not args.apply:return
    stamp=time.strftime('%Y%m%dT%H%M%S');backup=ROOT/'logs/source_backups'/('h7_web_navigation_'+stamp);backup.mkdir(parents=True,mode=0o700,exist_ok=False)
    modes={};applied=[];service_installed=False;mutated=False
    for name in manifest['project_files']:
        path=ROOT/name
        if path.exists():
            dest=backup/'project'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest);modes[name]=stat.S_IMODE(path.stat().st_mode)
    data_before=data_snapshot();(backup/'maps_before.json').write_text(json.dumps(data_before,ensure_ascii=False,indent=2)+'\n')
    (backup/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n');(backup/'services_before.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n')
    try:
        parked();sudo_systemctl('stop','car-web-controller.service');mutated=True;parked()
        for name in manifest['project_files']:
            atomic_write(ROOT/name,payload['project/'+name],modes.get(name,0o644));applied.append(name)
        run(['sudo','-n','install','-m','0644',str(stage/'candidate/systemd/h7-web-gateway.service'),str(SERVICE)]);service_installed=True
        sudo_systemctl('daemon-reload')
        sudo_systemctl('restart','car-base-ros2.service')
        sudo_systemctl('restart','car-navigation-view.service')
        sudo_systemctl('enable','--now','h7-web-gateway.service')
        sudo_systemctl('start','car-web-controller.service')
        result=verify(manifest,before,data_before);result.update(backup=str(backup),bundle_sha256=args.sha256,project_files=len(manifest['project_files']))
        (backup/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');(stage/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        emit('deployment_verified',**result)
    except Exception as error:
        rollback_errors=[]
        if mutated:
            try:sudo_systemctl('stop','car-web-controller.service')
            except Exception as failure:rollback_errors.append(str(failure))
            if service_installed:
                try:sudo_systemctl('disable','--now','h7-web-gateway.service')
                except Exception as failure:rollback_errors.append(str(failure))
            for name in reversed(applied):
                try:
                    previous=backup/'project'/name;target=ROOT/name
                    if previous.exists():atomic_write(target,previous.read_bytes(),modes[name])
                    elif target.is_file() and digest(target)==manifest['project_files'][name]:target.unlink()
                    else:rollback_errors.append('新文件已变化，未删除：'+name)
                except Exception as failure:rollback_errors.append(str(failure))
            if service_installed:
                try:
                    if digest(SERVICE)==manifest['service_sha256']:run(['sudo','-n','rm','--',str(SERVICE)])
                    else:rollback_errors.append('服务文件已变化，未移除')
                except Exception as failure:rollback_errors.append(str(failure))
            try:
                sudo_systemctl('daemon-reload')
                for name in RESTART:sudo_systemctl('restart',name)
            except Exception as failure:rollback_errors.append(str(failure))
        result={'error':str(error),'backup':str(backup),'rolled_back':mutated and not rollback_errors,'rollback_errors':rollback_errors}
        (stage/'failure.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');emit('deployment_failed',**result);raise

if __name__=='__main__':main()
