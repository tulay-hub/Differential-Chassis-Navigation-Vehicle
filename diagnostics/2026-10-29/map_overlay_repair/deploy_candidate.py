"""Apply an explicitly approved map/telemetry/task candidate; default is read-only."""
import argparse
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

ROOT=Path('/home/norco/car_controller')
NAV=Path('/home/norco/h7_mapping_ws/src/h7_navigation_bringup/config/navigation.yaml')
NAV_LINK=Path('/home/norco/h7_mapping_ws/install/h7_navigation_bringup/share/h7_navigation_bringup/config/navigation.yaml')
RAW='car-raw-encoder-odom.service'
RAW_UNIT=Path('/etc/systemd/system')/RAW
RAW_BOOT=Path('/etc/systemd/system/multi-user.target.wants')/RAW
FILES=('scripts/navigation_view_bridge.py', 'config/navigation_view.json', 'car_base/navigation_data.py', 'car_base/map_store.py', 'car_base/web_server.py', 'car_base/h7_gateway_runtime.py', 'car_base/h7_ros_adapter.py', 'car_base/api_contract.py', 'config/navigation_position_only.xml', 'web/index.html', 'web/style.css', 'web/app.js', 'web/navigation.js', 'web/map_manager.js', 'web/h7_gateway_ui.js', 'web/console.js', 'docs/api_v1.md', 'docs/openapi_v1.json', 'docs/map_overlay_tasks_20261029.md')
RESTART=('h7-web-gateway.service','car-navigation-view.service','car-web-controller.service')
PRESERVE=('car-base-controller.service','car-base-ros2.service',
          'car-raw-encoder-odom.service','car-robot-description.service','car-lidar-frames.service')
BLOCKED_NODES={'controller_server','planner_server','bt_navigator','velocity_smoother'}


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def emit(event,**value):print(json.dumps({'event':event,**value},ensure_ascii=False),flush=True)
def run(args,timeout=25):
    result=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if result.returncode:raise RuntimeError('命令失败：'+' '.join(args)+'；'+result.stderr[-1600:])
    return result.stdout
def systemctl(*args):return run(['sudo','-n','systemctl',*args],timeout=45)
def service_state(name):return dict(line.split('=',1) for line in run(['systemctl','show',name,'-p','ActiveState','-p','MainPID','-p','UnitFileState']).splitlines() if '=' in line)
def gateway():
    from car_base.h7_gateway_client import GatewayClient
    return GatewayClient()
def parked():
    from car_base.ipc import Client
    from car_base.model import load_config
    with Client(load_config(ROOT/'config/base_controller.json')['socket']) as client:value=client.call('status')
    age=value.get('feedback_age_s');speed=value.get('physical_feedback_rpm');target=value.get('physical_target_rpm')
    if (value.get('state')!='DISABLED' or value.get('owner') is not None or type(age) not in (int,float) or not 0<=age<=.3 or
        not isinstance(speed,list) or len(speed)!=2 or any(type(v) not in (int,float) or not abs(v)<=.2 for v in speed) or
        not isinstance(target,list) or len(target)!=2 or any(type(v) not in (int,float) or not abs(v)<=.01 for v in target)):
        raise RuntimeError('底盘未确认停稳，停止部署')
    return {k:value.get(k) for k in ('state','owner','feedback_age_s','physical_feedback_rpm','physical_target_rpm','process_id')}
def graph(command):return run(['/bin/bash','-c','source /opt/ros/humble/setup.bash && timeout 8 '+command],timeout=12)
def external_processes():
    names={'amcl','map_server','dual_fusion_cpp','pointcloud_to_laserscan_node','livox_ros_driver2_node',
           'async_slam_toolbox_node','sync_slam_toolbox_node','cartographer_node','cartographer_occupancy_grid_node','rviz2'}
    output={}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():continue
        try:
            args=[x.decode(errors='replace') for x in (entry/'cmdline').read_bytes().split(b'\0') if x]
            if not args or Path(args[0]).name not in names:continue
            output[entry.name]={'executable':Path(args[0]).name,'start_ticks':(entry/'stat').read_text().rsplit(')',1)[1].split()[19]}
        except (OSError,IndexError):pass
    return output
DB=ROOT/'data/map_workspace/workspace.sqlite3'
def database_snapshot():
    if not DB.exists():raise RuntimeError('地图数据库不存在，停止部署')
    with sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True) as db:
        result={}
        names=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for name in names:
            if not name.replace('_','').isalnum():raise RuntimeError('未知数据库表名')
            columns=[r[1] for r in db.execute('PRAGMA table_info('+name+')')]
            checksum=hashlib.sha256();count=0
            for row in db.execute('SELECT * FROM '+name+' ORDER BY rowid'):
                count+=1
                for item in row:
                    value=(b'blob:'+item) if isinstance(item,bytes) else json.dumps(item,ensure_ascii=False,allow_nan=False).encode()
                    checksum.update(str(len(value)).encode()+b':'+value)
            result[name]={'columns':columns,'count':count,'sha256':checksum.hexdigest()}
        return result

def backup_database(path):
    source=sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True)
    destination=sqlite3.connect(path)
    try:source.backup(destination)
    finally:destination.close();source.close()

def verify_database(before):
    after=database_snapshot()
    if any(after.get(name)!=value for name,value in before.items()):raise RuntimeError('既有地图数据库记录发生变化')
    extras=set(after)-set(before)
    if extras-{'map_archives'}:raise RuntimeError('新增了未授权的数据库表')
    if 'map_archives' in extras and (after['map_archives']['count']!=0 or after['map_archives']['columns']!=['map_id','archived_at']):
        raise RuntimeError('地图回收站初始化不符合预期')
    return after

def data_snapshot():
    output={}
    for directory in (ROOT/'data/map_workspace',Path('/home/norco/h7_mapping_ws/maps')):
        for path in directory.rglob('*') if directory.is_dir() else ():
            if path.is_file() and not path.is_symlink() and not path.name.startswith('workspace.sqlite3'):
                output[str(path)]=digest(path)
    return output
def atomic_write(path,data,mode):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.h7-ui-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.chmod(name,mode);os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)
def wait_for(fn,seconds):
    end=time.monotonic()+seconds;last=None
    while time.monotonic()<end:
        try:
            value=fn()
            if value:return value
        except Exception as error:last=error
        time.sleep(.3)
    raise RuntimeError('等待验证超时：'+str(last))
def load_bundle(path,expected):
    if digest(path)!=expected:raise RuntimeError('部署包哈希不符')
    with tarfile.open(path,'r:gz') as archive:
        members=archive.getmembers();names=[m.name for m in members]
        allowed={'manifest.json','external/navigation.yaml'}|{'project/'+name for name in FILES}
        if len(names)!=len(allowed) or set(names)!=allowed or any(not m.isfile() or m.size>4_000_000 for m in members):
            raise RuntimeError('部署包内容不符合白名单')
        payload={m.name:archive.extractfile(m).read() for m in members}
    manifest=json.loads(payload['manifest.json'])
    if set(manifest['project_files'])!=set(FILES) or set(manifest['baseline'])!=set(FILES):raise RuntimeError('文件清单不符')
    for name in FILES:
        if hashlib.sha256(payload['project/'+name]).hexdigest()!=manifest['project_files'][name]:raise RuntimeError('候选文件哈希不符：'+name)
        if name.endswith('.py'):ast.parse(payload['project/'+name],filename=name)
    if hashlib.sha256(payload['external/navigation.yaml']).hexdigest()!=manifest['navigation']['candidate_sha256']:
        raise RuntimeError('导航配置候选哈希不符')
    return manifest,payload
def check_navigation(manifest,payload):
    import yaml
    if NAV.is_symlink() or NAV_LINK.resolve(strict=True)!=NAV:raise RuntimeError('导航源配置或安装链接发生变化')
    if digest(NAV)!=manifest['navigation']['source_sha256']:raise RuntimeError('导航配置基线冲突')
    before=yaml.safe_load(NAV.read_text());candidate=yaml.safe_load(payload['external/navigation.yaml'])
    expected=json.loads(json.dumps(before));controller=expected['controller_server']['ros__parameters']
    controller['goal_checker_plugins']=['goal_checker','position_only_goal_checker']
    controller['position_only_goal_checker']={'plugin':'nav2_controller::SimpleGoalChecker','xy_goal_tolerance':.02,'yaw_goal_tolerance':3.141592653589793,'stateful':True}
    planner=expected['planner_server']['ros__parameters'];planner['planner_plugins']=['GridBased','PositionOnlyGridBased']
    planner['GridBased']['tolerance']=.02
    planner['PositionOnlyGridBased']={**planner['GridBased'],'use_final_approach_orientation':True}
    if candidate!=expected:raise RuntimeError('导航配置变更超出位置目标规划器与检查器范围')

def validate_encoder_publisher(state,publisher):
    if state=='inactive' and 'Publisher count: 0' in publisher:return True
    if state=='active' and 'Publisher count: 1' in publisher and 'Node name: raw_encoder_odom\n' in publisher:return False
    raise RuntimeError('/odom 发布端或原始编码器状态冲突，禁止自动启动')

def precheck(manifest,payload):
    for name in FILES:
        target=ROOT/name;expected=manifest['baseline'][name]
        if target.is_symlink() or (expected is None and target.exists()) or (expected is not None and (not target.is_file() or digest(target)!=expected)):
            raise RuntimeError('文件基线冲突：'+name)
    check_navigation(manifest,payload);run(['sudo','-n','true'])
    states={u:service_state(u) for u in RESTART+PRESERVE}
    if any(s.get('ActiveState')!='active' for u,s in states.items() if u!=RAW):raise RuntimeError('应运行的服务状态异常')
    if RAW_UNIT.is_symlink() or digest(RAW_UNIT)!=manifest['raw_encoder_boot']['unit_sha256']:raise RuntimeError('原始编码器服务文件基线已变化')
    if RAW_BOOT.exists() or RAW_BOOT.is_symlink():
        if not RAW_BOOT.is_symlink() or RAW_BOOT.resolve()!=RAW_UNIT:raise RuntimeError('原始编码器开机链接存在冲突')
    imu=service_state('car-encoder-imu-fusion.service')
    if imu.get('ActiveState')!='inactive' or imu.get('UnitFileState')!='disabled':raise RuntimeError('IMU 融合状态已变化，停止部署')
    base=parked();activity=gateway().call('activity');status=gateway().call('status')
    if activity.get('active_job') or activity.get('operation_job') or activity.get('unresolved') or any(status.get('managed_processes',{}).values()):
        raise RuntimeError('网关有任务、未解决 Action 或受管子进程，停止部署')
    if status.get('active_map'):raise RuntimeError('网关已加载定位地图，停止部署以保留操作状态')
    nodes=sorted({line for line in graph('ros2 node list').splitlines() if line.startswith('/')})
    if {n.rsplit('/',1)[-1] for n in nodes}&BLOCKED_NODES:raise RuntimeError('已有导航控制节点，停止部署')
    if 'Publisher count: 0' not in graph('ros2 topic info /cmd_vel'):raise RuntimeError('/cmd_vel 已有发布者，停止部署')
    odom=graph('ros2 topic info /odom --verbose')
    publisher=odom.split('Subscription count:',1)[0]
    start_raw=validate_encoder_publisher(states[RAW]['ActiveState'],publisher)
    return {'base':base,'gateway':{k:status.get(k) for k in ('mode','active_job','operation_job','managed_processes')},
            'services':states,'imu_service':imu,'external_processes':external_processes(),'nodes':nodes,'odom_publishers':publisher,
            'start_raw_encoder':start_raw,'encoder_boot_wanted':RAW_BOOT.is_symlink(),'database':database_snapshot()}
def verify(manifest,before,data_before):
    for name in FILES:
        if digest(ROOT/name)!=manifest['project_files'][name]:raise RuntimeError('安装后文件哈希不符：'+name)
    if digest(NAV)!=manifest['navigation']['candidate_sha256']:raise RuntimeError('安装后容差配置不符')
    states=wait_for(lambda:({u:service_state(u) for u in RESTART+PRESERVE}) if all(service_state(u).get('ActiveState')=='active' for u in RESTART+PRESERVE) else None,20)
    for unit in PRESERVE:
        if unit==RAW and before['start_raw_encoder']:continue
        if states[unit]['MainPID']!=before['services'][unit]['MainPID']:raise RuntimeError('应保留服务的 PID 改变：'+unit)
    if not RAW_BOOT.is_symlink() or RAW_BOOT.resolve()!=RAW_UNIT:raise RuntimeError('原始编码器开机启动链接未就绪')
    if digest(RAW_UNIT)!=manifest['raw_encoder_boot']['unit_sha256']:raise RuntimeError('原始编码器服务在部署期间发生变化')
    publisher=graph('ros2 topic info /odom --verbose').split('Subscription count:',1)[0]
    validate_encoder_publisher(states[RAW]['ActiveState'],publisher)
    protected=external_processes()
    for pid,identity in before['external_processes'].items():
        if protected.get(pid)!=identity:raise RuntimeError('其他窗口的 ROS 进程已变化：'+pid)
    imu=service_state('car-encoder-imu-fusion.service')
    if imu!=before['imu_service']:raise RuntimeError('IMU 融合服务状态改变')
    status=wait_for(lambda:gateway().call('status'),15)
    if status.get('active_job') or status.get('operation_job') or status.get('active_map') or any(status.get('managed_processes',{}).values()):
        raise RuntimeError('网关重启后意外接管地图或任务')
    if not status.get('readiness',{}).get('velocity_bridge_ready'):raise RuntimeError('底盘速度互锁桥不就绪')
    hosts=['192.168.66.1','192.168.30.66'];ssh=os.environ.get('SSH_CONNECTION','').split()
    if len(ssh)==4 and ssh[2] not in hosts:hosts.append(ssh[2])
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));http=[]
    for host in hosts:
        origin='http://'+host+':8080'
        def check_entry():
            for name in ('web/index.html','web/map_manager.js','web/h7_gateway_ui.js'):
                path='/' if name.endswith('index.html') else '/'+Path(name).name
                with opener.open(origin+path,timeout=3) as response:data=response.read()
                if hashlib.sha256(data).hexdigest()!=manifest['project_files'][name]:raise RuntimeError('网页入口内容不匹配：'+origin+path)
            try:opener.open(origin+'/api/v1/navigation/readiness',timeout=3)
            except urllib.error.HTTPError as error:
                if error.code!=401:raise
            else:raise RuntimeError('未登录接口意外放行')
            return {'address':origin+'/','http':200,'api_requires_login':True}
        try:entry=wait_for(check_entry,30)
        except RuntimeError as error:raise RuntimeError('网页入口未就绪：'+origin+'；'+str(error)) from error
        http.append(entry);emit('http_entry_verified',**entry)
    if data_snapshot()!=data_before:raise RuntimeError('部署期间地图导出文件发生变化')
    database_after=verify_database(before['database'])
    def view_ready():
        from car_base.navigation_data import NavigationCache
        value=NavigationCache().snapshot()
        return value if value.get('available') and value.get('odom_source')=='raw_encoder' and all(value.get('inputs',{}).get(k,{}).get('ok') for k in ('odom','odom_tf')) else None
    view=wait_for(view_ready,30)
    base=parked()
    return {'services':states,'base':base,'http':http,'gateway':status,'raw_encoder_only':True,
            'external_processes_preserved':protected,'map_files_unchanged':True,'existing_database_rows_unchanged':True,'database':database_after,
            'map_source':view.get('map_source'),'odom_publishers':publisher,'encoder_boot_enabled':True,'motion_commands_sent':False}
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--bundle',required=True);parser.add_argument('--sha256',required=True);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    sys.path.insert(0,str(ROOT));manifest,payload=load_bundle(Path(args.bundle),args.sha256)
    # A read-only precheck never creates a deployment directory or changes services.
    before=precheck(manifest,payload);emit('precheck_passed',**before)
    if not args.apply:return
    lock=open('/tmp/h7_map_overlay_deploy.lock','a');fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    before=precheck(manifest,payload);stamp=time.strftime('%Y%m%dT%H%M%S')
    backup=ROOT/'logs/source_backups'/('map_overlay_tasks_'+stamp);backup.mkdir(parents=True,mode=0o700,exist_ok=False)
    targets={name:ROOT/name for name in FILES};targets['external/navigation.yaml']=NAV
    modes={};applied=[];mutated=False;boot_added=None;raw_started_pid=None;data_before=data_snapshot()
    for name,target in targets.items():
        if target.exists():
            previous=backup/'files'/name;previous.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,previous);modes[name]=stat.S_IMODE(target.stat().st_mode)
    (backup/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    (backup/'before.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n')
    (backup/'maps_before.json').write_text(json.dumps(data_before,ensure_ascii=False,indent=2)+'\n')
    try:
        parked();mutated=True;systemctl('stop','car-web-controller.service');systemctl('stop','h7-web-gateway.service');systemctl('stop','car-navigation-view.service');parked();verify_database(before['database']);backup_database(backup/'workspace.sqlite3')
        for name,target in targets.items():
            data=payload[name if name.startswith('external/') else 'project/'+name]
            atomic_write(target,data,modes.get(name,0o644));applied.append(name)
        systemctl('add-wants','multi-user.target',RAW)
        if not before['encoder_boot_wanted']:
            identity=RAW_BOOT.lstat();boot_added=(identity.st_ino,identity.st_mtime_ns)
        try:systemctl('start',RAW)
        finally:
            if before['start_raw_encoder']:
                raw_state=service_state(RAW)
                if raw_state.get('MainPID') not in (None,'0'):raw_started_pid=raw_state['MainPID']
        systemctl('start','car-navigation-view.service');systemctl('start','h7-web-gateway.service');systemctl('start','car-web-controller.service')
        result=verify(manifest,before,data_before);result.update(backup=str(backup),project_files=len(FILES),external_files=1,bundle_sha256=args.sha256)
        (backup/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');emit('deployment_verified',**result)
    except Exception as error:
        failures=[]
        if mutated:
            for unit in reversed(RESTART):
                try:systemctl('stop',unit)
                except Exception as failure:failures.append(str(failure))
            if raw_started_pid is not None:
                try:
                    if service_state(RAW).get('MainPID')!=raw_started_pid:raise RuntimeError('原始编码器进程已变化，未停止其他窗口的进程')
                    systemctl('stop',RAW)
                except Exception as failure:failures.append(str(failure))
            if boot_added is not None:
                try:
                    identity=RAW_BOOT.lstat()
                    if not RAW_BOOT.is_symlink() or RAW_BOOT.resolve()!=RAW_UNIT or (identity.st_ino,identity.st_mtime_ns)!=boot_added:
                        raise RuntimeError('开机链接出现并发修改，未覆盖')
                    run(['sudo','-n','unlink',str(RAW_BOOT)]);systemctl('daemon-reload')
                except Exception as failure:failures.append(str(failure))
            for name in reversed(applied):
                target=targets[name];previous=backup/'files'/name
                expected=manifest['navigation']['candidate_sha256'] if name.startswith('external/') else manifest['project_files'][name]
                try:
                    if not target.is_file() or digest(target)!=expected:raise RuntimeError('文件出现并发修改，未覆盖：'+name)
                    if previous.exists():atomic_write(target,previous.read_bytes(),modes[name])
                    else:target.unlink()
                except Exception as failure:failures.append(str(failure))
            for unit in RESTART:
                try:systemctl('start',unit)
                except Exception as failure:failures.append(str(failure))
        result={'error':str(error),'backup':str(backup),'rolled_back':mutated and not failures,'rollback_errors':failures}
        (backup/'failure.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');emit('deployment_failed',**result);raise


if __name__=='__main__':main()
