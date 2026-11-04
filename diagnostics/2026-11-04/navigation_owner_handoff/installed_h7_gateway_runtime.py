"""H7 navigation orchestration, independent from ROS imports and HTTP workers."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import copy
import os
import math
from pathlib import Path
import re
import threading
import time
import uuid
from itertools import cycle,islice
from car_base.task_steps import normalize_steps

from .h7_gateway_core import (CARTOGRAPHER_NODES, MAPPING_NODES, TERMINAL, ProgressWatchdog, map_identity, number, readiness, require_free,
                              resolve_map, scan_alignment, stable_pose, validate_pose)
from .h7_gateway_client import GatewayError

class GatewayRuntime:
    def __init__(self, store, cache, ros, processes, interlock, jobs, base_status, services=None):
        self.store, self.cache, self.ros, self.processes = store, cache, ros, processes
        self.interlock, self.jobs, self.base_status = interlock, jobs, base_status
        self.services=services
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='h7-job')
        self.mode = 'IDLE'
        self.resolved = None
        self.localization = self._new_localization()
        # Retention is limited by elapsed time in _refresh_localization. A
        # sample-count cap can discard the required two-second window when
        # several web clients or a diagnostic reader query status frequently.
        self.poses = deque()
        self.confirmed_pose = None
        self.confirmed_localization_process = None
        self.active_job = None
        self.active_leg = None
        self.arrival_wait = None
        self.continued_waits = deque(maxlen=128)
        self.operation_job = None
        self.deadline = 0
        self.cancel_event = threading.Event()
        self.last_nomotion = 0
        self.last_scan_check = 0
        self.closed = False

    @staticmethod
    def _new_localization():
        return {'initialized': False, 'covariance_ok': False, 'stable': False,
                'scan_alignment': {'passes': False, 'samples': 0, 'ratio': 0},
                'operator_confirmed': False, 'method': None}

    def _base(self):
        try:
            return self.base_status()
        except (OSError, RuntimeError, ValueError) as error:
            return {'state': 'OFFLINE', 'owner': None, 'feedback_age_s': None,
                    'allow_motion': False, 'communication_error': str(error)[:200]}

    def _refresh_localization(self, snapshot, base):
        if not self.resolved:
            return
        evidence = self.ros.localization_evidence()
        self.localization['initialized'] = bool(evidence.get('initialized'))
        self.localization['covariance_ok'] = bool(evidence.get('covariance_ok'))
        self.localization['particles'] = evidence.get('particles',[])
        pose = snapshot.get('pose')
        stationary = (base.get('state') == 'DISABLED' and base.get('owner') is None and
                      base.get('feedback_age_s') is not None and base['feedback_age_s'] <= .3)
        now = time.monotonic()
        if self.localization.get('operator_confirmed'):
            process = self.processes.identity('localization')
            if process is None or process != self.confirmed_localization_process:
                self.localization['operator_confirmed'] = False
                self.confirmed_pose = None
                self.confirmed_localization_process = None
                self.poses.clear()
        if stationary and pose and snapshot.get('data_ready') and not self.active_job:
            self.poses.append((now, dict(pose)))
            while self.poses and now-self.poses[0][0] > 4:
                self.poses.popleft()
            self.localization['stable'] = stable_pose(self.poses)
            if now-self.last_scan_check>=.5:
                self.localization['scan_alignment'] = scan_alignment(self.resolved, snapshot.get('scan'))
                self.last_scan_check=now
        elif not self.active_job:
            self.poses.clear()
            self.localization['stable'] = False

    def status(self, snapshot=None):
        with self.lock:
            snap = self.cache.snapshot() if snapshot is None else snapshot
            base = self._base()
            self._refresh_localization(snap, base)
            flags = readiness(snap, self.resolved, self.localization, self.processes.running('localization'),self.processes.running('navigation'),
                              base, self.interlock.read(), self.active_job or self.operation_job)
            bridge=self.ros.bridge_identity()
            bridge_pubs=snap.get('publishers',{}).get('/base_controller/status',[])
            flags['velocity_bridge_ready']=bool(bridge.get('source_id')) and len(bridge_pubs)==1 and bridge_pubs[0].get('node')=='norco_car_base_bridge'
            if not flags['velocity_bridge_ready']:
                flags['can_send_goal']=False;flags['reasons'].append('底盘 ROS 控制桥来源或状态已过期')
            if self.ros.unresolved():
                flags['can_send_goal']=False;flags['motion_owner_available']=False
                flags['reasons'].append('上次导航取消未确认，需停止并重新启动受管理的导航进程')
            identity = None if self.resolved is None else {k:self.resolved[k] for k in ('map_id','map_revision','name')}
            return {'platform': {'root': os.environ.get('H7_PLATFORM_ROOT'), 'release': os.environ.get('H7_PLATFORM_RELEASE'), 'algorithm_mode': 'source'}, 'mode': self.mode, 'active_map': identity, 'localization': copy.deepcopy(self.localization),
                    'readiness': flags, 'active_job': self.active_job, 'operation_job': self.operation_job,
                    'control_epoch': self.interlock.read().get('epoch'),
                    'base_control':{k:base.get(k) for k in ('state','reason','owner','feedback_age_s','allow_motion','communication_error')},
                    'bridge':bridge,
                    'managed_processes': {n:self.processes.running(n) for n in ('driver','fusion','scan','mapping','localization','navigation')},
                    'warning': '当前 Nav2 配置未接入实时障碍物层；软件停止不能替代硬件急停。'}

    def _identity(self, value):
        return map_identity(value.get('map_id'), value.get('map_revision'))

    def _same_map(self, value):
        identity = self._identity(value)
        if not self.resolved or any(self.resolved[k] != v for k,v in identity.items()):
            raise ValueError('地图身份与当前加载版本不一致')
        return identity

    def _parked(self):
        base = self._base(); age = base.get('feedback_age_s')
        if (base.get('state') != 'DISABLED' or base.get('owner') is not None or
                not isinstance(age,(float,int)) or isinstance(age,bool) or age < 0 or age > .3):
            raise ValueError('请先停车并等待新鲜底盘反馈及控制权释放')
        return base

    def _ensure_inputs(self):
        snap = self.cache.snapshot()
        if not snap.get('available') or not all(snap.get('inputs',{}).get(n,{}).get('ok') for n in ('scan','odom','odom_tf')):
            raise ValueError('扫描、里程计或 odom TF 未就绪；请先准备并检查真实传感器输入')
        return snap

    def _no_foreign_nodes(self, snap, names):
        found = sorted({n.get('name') for n in snap.get('nodes',[])} & set(names))
        if found:
            raise ValueError('检测到其他窗口运行的节点：'+', '.join(found)+'；请先由其负责人结束')

    def _wait(self, predicate, seconds, process_name=None):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            if self.closed:
                raise RuntimeError('网关正在关闭')
            if process_name and not self.processes.running(process_name):
                raise RuntimeError('受管理进程已退出，请检查网关日志')
            if predicate():
                return
            time.sleep(.2)
        raise TimeoutError('等待 ROS 节点或地图超时，请检查网关日志和输入状态')

    def _stop_owned(self, name):
        if self.processes.running(name):
            self.processes.stop(name)
            self._wait(lambda: not self.processes.running(name), 8)

    def _prepare_inputs(self,value):
        if not self.services:raise RuntimeError('公共输入服务未配置')
        base=self._parked()
        speeds=base.get('physical_feedback_rpm')
        if not isinstance(speeds,list) or len(speeds)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>.2 for x in speeds):
            raise ValueError('轮速反馈未确认停稳，不能启动里程计')
        self.mode='STARTING_INPUTS'
        for name in ('car-base-ros2.service','car-robot-description.service'):
            self.services.start(name)
        odom=self.ros.publishers_for('/odom')
        if len(odom)>1 or (odom and odom[0]['node']!='raw_encoder_odom'):
            raise ValueError('/odom 已有其他来源或多个发布者，不会自动替换')
        if not odom:
            if self.services.active('car-encoder-imu-fusion.service'):
                raise ValueError('编码器/IMU 融合服务仍运行，不会自动切换里程计')
            self.services.start('h7-platform-odometry.service')
            self._wait(lambda:len(self.ros.publishers_for('/odom'))==1,15)
        if self.ros.publishers_for('/odom')[0]['node']!='raw_encoder_odom':raise ValueError('里程计来源不匹配')
        topics=('/livox/lidar_192_168_1_116','/livox/lidar_192_168_1_197')
        counts=[len(self.ros.publishers_for(t)) for t in topics]
        if any(n>1 for n in counts):raise ValueError('雷达话题存在重复发布者')
        if not self.processes.running('driver'):
            if any(counts) or 'livox_lidar_publisher' in self.ros.node_names():
                raise ValueError('雷达输入不属于统一平台服务，请停止旧驱动')
            self.processes.start('driver')
        self._wait(lambda:all(len(self.ros.publishers_for(t))==1 for t in topics),25)
        cloud=self.ros.publishers_for('/points_merged')
        if len(cloud)>1:raise ValueError('雷达融合输出存在重复发布者')
        if cloud and not self.processes.running('fusion'):raise ValueError('检测到旧融合进程，请先停止')
        if not cloud:
            if 'dual_lidar_fusion' in self.ros.node_names():raise ValueError('已有雷达融合节点但尚无输出，请检查该节点')
            self.processes.start('fusion')
            self._wait(lambda:len(self.ros.publishers_for('/points_merged'))==1,20,'fusion')
        scan=self.ros.publishers_for('/scan_merged')
        if len(scan)>1:raise ValueError('二维扫描存在重复发布者')
        if scan and not self.processes.running('scan'):raise ValueError('检测到旧扫描进程，请先停止')
        if not scan:
            if 'pointcloud_to_laserscan' in self.ros.node_names():raise ValueError('已有扫描节点但尚无输出，请检查该节点')
            self.processes.start('scan')
        self._wait(lambda:all(self.cache.snapshot().get('inputs',{}).get(n,{}).get('ok')
                              for n in ('odom','odom_tf','scan')),25)
        self.mode='INPUTS_READY';return {'mode':self.mode,'scan_topic':'/scan_merged'}

    def _stop_modes(self,value):
        self._parked()
        if self.processes.running('mapping'):
            raise ValueError('请先保存并停止建图')
        self._clear_modes()
        return {'mode':self.mode}

    def _stop_inputs(self,value):
        self._parked()
        if any(self.processes.running(n) for n in ('mapping','localization','navigation')):
            raise ValueError('请先结束建图、定位和导航模式，再停止传感器输入')
        for name in ('scan','fusion','driver'):
            self.processes.stop(name)
        self.mode='IDLE'
        return {'mode':self.mode,'inputs_stopped':True}

    def _clear_modes(self):
        self.interlock.stop('模式切换')
        owned_navigation=self.processes.running('navigation')
        for name in ('navigation','localization','mapping'):
            self._stop_owned(name)
        if owned_navigation:
            self._wait(lambda:not ({n.get('name') for n in self.cache.snapshot().get('nodes',[])} &
                                  {'controller_server','planner_server','bt_navigator','velocity_smoother'}),8)
            self.ros.clear_unresolved()
        self.resolved = None
        self.localization = self._new_localization()
        self.confirmed_pose = None
        self.poses.clear()
        self.mode = 'IDLE'

    def _mode_mapping(self, value):
        self._parked();snap=self._ensure_inputs()
        reset = value.get('reset',False)
        if type(reset) is not bool: raise ValueError('reset 必须为布尔值')
        if self.processes.running('mapping') and not reset:
            self.mode='MAPPING';return {'mode':self.mode}
        if not self.processes.running('mapping'):
            self._no_foreign_nodes(snap,MAPPING_NODES)
        self._clear_modes()
        self._wait(lambda:not ({n.get('name') for n in self.cache.snapshot().get('nodes',[])} &
                               ({'slam_toolbox','amcl','map_server','bt_navigator'}|CARTOGRAPHER_NODES)),8)
        snap=self._ensure_inputs()
        self._no_foreign_nodes(snap, {'slam_toolbox','amcl','map_server','bt_navigator'}|CARTOGRAPHER_NODES)
        self.mode='STARTING_MAPPING';self.processes.start('mapping')
        def mapped():
            snap=self.cache.snapshot();publishers=snap.get('publishers',{}).get('/map',[])
            return (snap.get('mapping',{}).get('engine')=='cartographer' and
                    snap.get('mapping',{}).get('running') and (snap.get('map') or {}).get('source_topic')=='/map' and
                    len(publishers)==1 and publishers[0].get('node')=='h7_cartographer_grid')
        self._wait(mapped,30,'mapping')
        self.mode='MAPPING';return {'mode':self.mode}

    def _mode_stop_mapping(self, value):
        self._parked()
        if not self.processes.running('mapping'):
            raise ValueError('没有由网页网关管理的建图进程')
        self._stop_owned('mapping')
        # A process exit precedes the telemetry graph refresh. Do not report
        # stop complete while the next localization request would still see
        # our departed mapper as a foreign TF publisher.
        self._wait(lambda:not (MAPPING_NODES & {n.get('name') for n in self.cache.snapshot().get('nodes',[])}),8)
        self.mode='IDLE';return {'mode':self.mode}

    def _mode_localization(self, value):
        identity=self._identity(value)
        if (self.resolved and all(self.resolved[k] == v for k,v in identity.items())
                and self.processes.running('localization')):
            return {'mode':self.mode,'active_map':identity,'already_loaded':True,
                    'localization_confirmation_retained':bool(self.localization.get('operator_confirmed'))}
        resolved=resolve_map(self.store,identity['map_id'],identity['map_revision'])
        self._parked();snap=self._ensure_inputs()
        if not self.processes.running('mapping'):
            self._no_foreign_nodes(snap,CARTOGRAPHER_NODES)
        self._clear_modes()
        self._wait(lambda:not ({n.get('name') for n in self.cache.snapshot().get('nodes',[])} &
                               ({'slam_toolbox','amcl','map_server','bt_navigator'}|CARTOGRAPHER_NODES)),8)
        self._no_foreign_nodes(self._ensure_inputs(), {'slam_toolbox','amcl','map_server','bt_navigator'}|CARTOGRAPHER_NODES)
        self.mode='LOADING_MAP';self.processes.start('localization',[resolved['yaml_path']])
        def loaded():
            snap=self.cache.snapshot(); from .h7_gateway_core import ros_map_matches
            pubs=snap.get('publishers',{}).get('/map',[])
            return (ros_map_matches(resolved,snap.get('map')) and len(pubs)==1 and pubs[0].get('node')=='map_server' and
                    all(snap.get('lifecycle',{}).get(n,{}).get('label')=='active' for n in ('amcl','map_server')))
        self._wait(loaded,35,'localization')
        self.resolved=resolved;self.ros.clear_localization();self.localization=self._new_localization()
        self.mode='LOCALIZING';return {'mode':self.mode,'active_map':identity}

    def _mode_navigation(self,value):
        self._same_map(value);self._parked();snap=self._ensure_inputs()
        self._no_foreign_nodes(snap,CARTOGRAPHER_NODES)
        if not self.status()['readiness']['map_loaded'] or not snap.get('data_ready'):
            raise ValueError('需要已加载的地图和有效地图位姿')
        if self.processes.running('navigation'):return {'mode':self.mode}
        self._no_foreign_nodes(snap,{'slam_toolbox','controller_server','planner_server','bt_navigator','velocity_smoother'})
        self.mode='STARTING_NAVIGATION';self.processes.start('navigation')
        self._wait(lambda:self.status()['readiness']['navigation_nodes_active'],45,'navigation')
        self.mode='NAVIGATION_READY';return {'mode':self.mode}

    def _worker(self, job_id, op, value):
        tracked=('driver','fusion','scan','mapping','localization','navigation')
        before={name:self.processes.identity(name) for name in tracked}
        previous_mode=self.mode
        try:
            self.jobs.update(job_id,'RUNNING')
            result={'inputs_start':self._prepare_inputs,'inputs_stop':self._stop_inputs,'modes_stop':self._stop_modes,'mapping_start':self._mode_mapping,'mapping_stop':self._mode_stop_mapping,
                    'localization_start':self._mode_localization,'navigation_start':self._mode_navigation,
                    'initial_pose':self._initial_pose,'global_localization':self._global_localization,
                    'preview':self._preview}[op](value)
            self.jobs.update(job_id,'SUCCEEDED',result=result)
        except Exception as error:
            cleanup_errors=[]
            for name in reversed(tracked):
                current=self.processes.identity(name)
                if current is not None and current!=before[name]:
                    try:self.processes.stop(name)
                    except Exception:cleanup_errors.append(name)
            if op=='localization_start':self.resolved=None;self.localization=self._new_localization();self.confirmed_pose=None
            if cleanup_errors:error=RuntimeError(str(error)+'；以下受管理进程清理失败：'+', '.join(cleanup_errors))
            self.mode=previous_mode if op in ('preview','initial_pose','global_localization') else 'ERROR'
            self.jobs.update(job_id,'FAILED',reason=str(error))
        finally:
            with self.lock:
                if self.operation_job==job_id:self.operation_job=None

    def _submit(self, op, value):
        with self.lock:
            if self.closed:raise ValueError('网关已关闭')
            job,created=self.jobs.create(op,value.get('request_id'),value)
            if not created:return job
            if self.active_job or self.operation_job:
                return self.jobs.update(job['job_id'],'REJECTED',reason='当前已有任务或模式切换')
            self.operation_job=job['job_id']
            self.pool.submit(self._worker,job['job_id'],op,dict(value))
            return job

    def _initial_pose(self,value):
        self._same_map(value);self._parked();pose=validate_pose(value.get('pose'))
        require_free(self.resolved['metadata'],self.resolved['pixels'],pose)
        std=value.get('std',{'x_m':.25,'y_m':.25,'yaw_rad':.2})
        if not isinstance(std,dict) or set(std)!={'x_m','y_m','yaw_rad'}:raise ValueError('初始位姿标准差格式无效')
        std={k:number(v,k) for k,v in std.items()}
        if any(not .01<=v<=2 for v in std.values()):raise ValueError('初始位姿标准差需在 0.01 至 2 之间')
        if not self.status()['readiness']['map_loaded']:raise ValueError('定位地图尚未就绪')
        self.localization=self._new_localization();self.poses.clear()
        self.confirmed_pose=None
        self.ros.initial_pose(pose,std);self.localization['method']='initial_pose';self.mode='INITIAL_POSE_SET'
        return {'accepted':True}

    def _global_localization(self,value):
        self._same_map(value);self._parked()
        if not self.status()['readiness']['map_loaded']:raise ValueError('定位地图尚未就绪')
        self.localization=self._new_localization();self.poses.clear()
        self.confirmed_pose=None
        self.ros.global_localization();self.localization['method']='global';self.mode='GLOBAL_SEARCHING'
        return {'accepted':True}

    def _confirm_localization(self,value):
        self._same_map(value);self._parked();status=self.status();loc=status['localization']
        if not (loc['initialized'] and loc['covariance_ok'] and loc['stable'] and loc['scan_alignment']['passes']
                and status['readiness']['map_loaded'] and self.cache.snapshot().get('data_ready')):
            raise ValueError('需先完成定位初始化、稳定与扫描贴合检查')
        if value.get('observed') is not True:raise ValueError('请先核对实车与地图的位置和朝向')
        process = self.processes.identity('localization')
        if process is None:raise ValueError('定位进程未运行，请重新加载地图')
        self.confirmed_localization_process = process
        self.confirmed_pose=dict(self.cache.snapshot()['pose'])
        self.localization['operator_confirmed']=True;self.mode='LOCALIZATION_READY';return {'confirmed':True}

    def _target(self,value):
        self._same_map(value);raw=value.get('pose');optional=isinstance(raw,dict) and raw.get('yaw_rad') is None
        pose=validate_pose({**raw,'yaw_rad':0.} if optional else raw)
        if optional:
            current=self.cache.snapshot().get('pose') or {};angle=current.get('yaw_rad',0.)
            pose.update(yaw_rad=None,planning_yaw_rad=angle if type(angle) in (int,float) and math.isfinite(angle) else 0.)
        require_free(self.resolved['metadata'],self.resolved['pixels'],pose)
        return pose

    def _preview(self,value):
        target=self._target(value);status=self.status()
        if not (status['readiness']['map_loaded'] and status['readiness']['localization_converged'] and status['readiness']['navigation_nodes_active']):
            raise ValueError('地图、定位或规划服务未就绪')
        result=self.ros.preview(target)
        self._same_map(value)
        return {**result,**self._identity(value)}

    def _start_motion(self,value,targets,loops=1,task=None):
        with self.lock:
            if type(loops) is not int or not 0<=loops<=20 or not 1<=len(targets)<=20:
                raise ValueError('导航任务需要 1 至 20 个点，循环次数为 0 至 20')
            job,created=self.jobs.create('navigate',value.get('request_id'),value)
            if not created:return job
            options=normalize_steps(task['waypoint_ids'],task.get('steps')) if task else [{'waypoint_id':None,'wait_s':0.,'require_continue':False} for _ in targets]
            names=task.get('target_names',[]) if task else []
            arrivals=[{**step,'target_name':names[i] if i<len(names) else '地图目标'} for i,step in enumerate(options)]
            self.jobs.update(job['job_id'],'PENDING',map_id=value['map_id'],map_revision=value['map_revision'],task_id=task.get('id') if task else None,
                task_name=task.get('name') if task else '单点导航',map_name=(self.resolved or {}).get('name'),
                plan=[{**step,'pose':dict(targets[i])} for i,step in enumerate(arrivals)])
            status=self.status()
            if not status['readiness']['can_send_goal']:
                return self.jobs.update(job['job_id'],'REJECTED',reason='；'.join(status['readiness']['reasons']))
            epoch=value.get('control_epoch')
            if type(epoch) is not int or epoch!=status['control_epoch']:
                return self.jobs.update(job['job_id'],'REJECTED',reason='控制状态已变化，请重新发起目标')
            supervision=value.get('supervision_timeout_s',3)
            if type(supervision) not in (int,float) or not math.isfinite(supervision) or not 1<=supervision<=60:
                return self.jobs.update(job['job_id'],'REJECTED',reason='监督超时需为 1 至 60 秒')
            total=value.get('goal_timeout_s',600);progress=value.get('no_progress_timeout_s',120)
            if type(total) not in (int,float) or not math.isfinite(total) or not 30<=total<=3600:
                return self.jobs.update(job['job_id'],'REJECTED',reason='单点最长时间需为 30 至 3600 秒')
            if type(progress) not in (int,float) or not math.isfinite(progress) or not 10<=progress<=600:
                return self.jobs.update(job['job_id'],'REJECTED',reason='无进展超时需为 10 至 600 秒')
            try:self.interlock.reserve(epoch,job['job_id'])
            except ValueError as error:return self.jobs.update(job['job_id'],'REJECTED',reason=str(error))
            self.motion_source_id=status['bridge']['source_id']
            self.active_job=job['job_id'];self.deadline=time.monotonic()+supervision
            self.supervision=float(supervision);self.cancel_event=threading.Event();self.mode='GOAL_PENDING'
            job=self.jobs.update(job['job_id'],'GOAL_PENDING',map_id=value['map_id'],map_revision=value['map_revision'],point_count=len(targets),loops=loops,total_points=len(targets)*loops if loops else None,bridge_source_id=self.motion_source_id)
            self.pool.submit(self._motion_worker,job['job_id'],epoch,targets,float(total),float(progress),loops,arrivals)
            return job

    @staticmethod
    def _control_issue(status,expected_source=None):
        base=status['base_control'];bridge=status['bridge'];age=base.get('feedback_age_s')
        if base.get('state') in ('FAULT','ESTOP','OFFLINE'):
            return 'BASE_'+base['state'], '底盘故障、急停或状态连接中断：'+str(base.get('communication_error') or base.get('reason') or base['state'])
        if base.get('allow_motion') is not True:
            return 'MOTION_DISABLED','底盘当前禁止运动'
        if type(age) not in (int,float) or not 0<=age<=.3:
            return 'BASE_FEEDBACK_STALE','底盘反馈超过 0.3 秒或无有效反馈，导航已停止'
        # Start-up validates the ROS bridge; an accepted run uses the pinned IPC owner.
        if expected_source is None:
            if not status['readiness']['velocity_bridge_ready']:
                return 'VELOCITY_BRIDGE_STALE','底盘 ROS 控制桥状态过期或发布来源异常，导航已停止'
            expected_source=bridge.get('source_id')
        if base.get('owner') is not None and base['owner']!=expected_source:
            return 'FOREIGN_OWNER','底盘控制权被其他来源占用，导航已停止'
        return None

    def _navigation_failure_reason(self, started_wall):
        """Humble NavigateToPose has no error detail; use this managed leg's log."""
        try:
            path=Path(self.processes.log_directory)/'navigation.log'
            with path.open('rb') as stream:
                stream.seek(0,2);size=stream.tell();stream.seek(max(0,size-65536))
                text=stream.read(65536).decode('utf-8',errors='replace')
            messages=[]
            for line in text.splitlines():
                stamp=re.search(r'\[(\d{10}\.\d+)\]',line)
                if stamp and float(stamp[1])>=started_wall and ('[WARN]' in line or '[ERROR]' in line):
                    messages.append(line)
            if any('detected collision ahead' in line for line in messages):
                return '预计运动轨迹与地图障碍物碰撞，导航已停止'
            if any('Failed to make progress' in line for line in messages):
                return '小车在规定时间内未取得足够进展，导航已停止'
            if any('Controller patience exceeded' in line for line in messages):
                return '控制器持续无法生成有效速度，导航已停止'
            if any('Failed to create' in line and 'path' in line.lower() for line in messages):
                return '规划器无法生成有效路径，导航已停止'
        except (OSError,AttributeError,TypeError,ValueError):
            pass
        return 'Nav2 返回任务失败，请检查导航日志'

    def _settle_localization_after_motion(self):
        """Keep approval for this map/localization process across completed motion.

        A missing observation can block readiness, but it does not require the
        operator to repeat initialization when that observation recovers.
        """
        try:
            self._refresh_localization(self.cache.snapshot(), self._base())
        except (OSError, RuntimeError, ValueError, KeyError):
            pass
        return bool(self.localization.get('operator_confirmed'))

    def _arrival_guard(self,job_id,epoch):
        if self.closed:return '网关关闭，等待任务已结束'
        if self.cancel_event.is_set() or self.active_job!=job_id:return '用户已取消任务'
        if time.monotonic()>self.deadline:return '等待期间网页监督超时'
        authority=self.interlock.read()
        if authority.get('mode')!='pending' or authority.get('epoch')!=epoch or authority.get('task_id')!=job_id:return '等待期间控制授权已撤销'
        snap=self.cache.snapshot();state=self.status(snapshot=snap);r=state['readiness'];base=state['base_control'];age=base.get('feedback_age_s')
        if base.get('state') in ('FAULT','ESTOP','OFFLINE') or base.get('allow_motion') is not True:return '等待期间底盘故障、急停或禁止运动'
        if type(age) not in (float,int) or not 0<=age<=.3:return '等待期间底盘反馈过期'
        expected_source=getattr(self,'motion_source_id',None) or state.get('bridge',{}).get('source_id')
        if base.get('owner') not in (None,expected_source):return '等待期间控制权被其他来源占用'
        if not all(r.get(k) for k in ('inputs_ready','map_loaded','localization_converged','navigation_nodes_active')) or not snap.get('data_ready'):return '等待期间定位、传感器或导航数据失效'
        return None

    def _wait_after_arrival(self,job_id,epoch,step,fields):
        seconds=step['wait_s'];manual=step['require_continue']
        # Every leg needs a stopped handoff, including zero-dwell waypoints.
        # hold() has revoked velocity permission; let the bridge consume that
        # transition before activating the next leg.
        self.mode='WAITING_ARRIVAL'
        self.jobs.update(job_id,'SETTLING',**fields,reason='已到达，等待底盘停稳并释放控制权',wait_s=seconds,wait_token=None)
        settle_until=time.monotonic()+5
        still_samples=0;last_stamp=None
        while True:
            issue=self._arrival_guard(job_id,epoch)
            if issue:return issue
            base=self._base()
            age=base.get('feedback_age_s');stamp=base.get('feedback_stamp_ns')
            wheels=base.get('physical_feedback_rpm');targets=base.get('physical_target_rpm')
            stopped=(base.get('state')=='DISABLED' and base.get('owner') is None and
                     type(age) in (int,float) and 0<=age<=.3 and
                     type(stamp) is int and stamp>0 and
                     all(isinstance(v,(list,tuple)) and len(v)==2 and
                         all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=.2 for x in v)
                         for v in (wheels,targets)))
            if not stopped:still_samples=0;last_stamp=None
            elif last_stamp is not None and stamp<last_stamp:
                still_samples=1;last_stamp=stamp
            elif stamp!=last_stamp:
                still_samples+=1;last_stamp=stamp
            if still_samples>=3:break
            if time.monotonic()>settle_until:return '到点后5秒内未确认停止'
            self.cancel_event.wait(.05)
        if seconds:
            end=time.monotonic()+seconds;last=None
            while True:
                issue=self._arrival_guard(job_id,epoch)
                if issue:return issue
                remaining=max(0,end-time.monotonic());whole=math.ceil(remaining)
                if whole!=last:
                    self.jobs.update(job_id,'WAITING_TIME',**fields,reason='到点定时停留',wait_s=seconds,wait_remaining_s=remaining,wait_token=None);last=whole
                if remaining<=0:break
                self.cancel_event.wait(min(.1,remaining))
        if manual:
            token=uuid.uuid4().hex;waiting={'job_id':job_id,'token':token,'event':threading.Event()}
            with self.lock:
                self.arrival_wait=waiting
                self.jobs.update(job_id,'WAITING_OPERATOR',**fields,reason='已到达，等待人工继续',wait_token=token,wait_remaining_s=0)
            try:
                while True:
                    issue=self._arrival_guard(job_id,epoch)
                    if issue:return issue
                    if waiting['event'].wait(.1):
                        return self._arrival_guard(job_id,epoch)
            finally:
                with self.lock:
                    if self.arrival_wait is waiting:self.arrival_wait=None
        return self._arrival_guard(job_id,epoch)

    def _continue_task(self,value):
        job_id=value.get('job_id');token=value.get('wait_token')
        if not isinstance(token,str) or not re.fullmatch('[a-f0-9]{32}',token):raise ValueError('当前步骤的继续令牌无效')
        with self.lock:
            key=(job_id,token)
            if key in self.continued_waits:return {'accepted':True,'duplicate':True}
            waiting=self.arrival_wait
            if self.active_job!=job_id or not waiting or waiting['job_id']!=job_id or waiting['token']!=token:raise ValueError('该等待步骤已结束或当前尚未等待人工继续')
            authority=self.interlock.read();issue=self._arrival_guard(job_id,authority.get('epoch'))
            if issue:raise ValueError(issue)
            self.continued_waits.append(key)
            self.jobs.update(job_id,'CONTINUING',reason='已人工放行当前点',wait_token=None,wait_remaining_s=0)
            waiting['event'].set();return {'accepted':True,'duplicate':False}

    def _navigation_log(self):
        try:
            path=Path(self.processes.log_directory)/'navigation.log'
            if path.is_symlink():raise ValueError('日志路径无效')
            with path.open('rb') as stream:
                stream.seek(0,2);size=stream.tell();stream.seek(max(0,size-65536));text=stream.read(65536).decode('utf-8',errors='replace')
            text=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',text)
            text=re.sub(r'(?im)^.*(?:password|authorization|cookie|token)\s*[:=].*$', '[REDACTED sensitive log line]',text)
            lines=text.splitlines()
            return {'available':True,'source':'navigation.log','text':'\n'.join(lines[-200:]),'truncated':size>65536 or len(lines)>200,'updated_at_s':path.stat().st_mtime}
        except (OSError,ValueError,AttributeError):return {'available':False,'source':'navigation.log','text':'尚无可读取的 Nav2 运行日志；任务事件与停止原因仍可查看。','truncated':False}

    def _motion_worker(self,job_id,epoch,targets,goal_timeout,no_progress_timeout,loops=1,arrivals=None):
        terminal='ABORTED';reason='导航未完成';stop_context={}
        expected_source=getattr(self,'motion_source_id',None)
        try:
            arrivals=arrivals or [{'wait_s':0.,'require_continue':False,'target_name':'地图目标'} for _ in targets]
            route=cycle(targets)
            if loops:route=islice(route,len(targets)*loops)
            for index,target in enumerate(route):
                if self.cancel_event.is_set():terminal='CANCELED';reason='目标已取消';break
                fields={'point_index':index%len(targets)+1,'point_count':len(targets),'lap':index//len(targets)+1,'loops':loops,'completed_points':index}
                fields.update(target_name=arrivals[index%len(targets)]['target_name'])
                self.active_leg=(job_id,index)
                self.jobs.update(job_id,'GOAL_PENDING',**fields,reason='提交导航目标',wait_token=None,wait_remaining_s=0)
                self.mode='GOAL_PENDING'
                watchdog=ProgressWatchdog(goal_timeout,no_progress_timeout);stop_reason=[];leg_started=time.time()
                saw_bridge_owner=[False]
                def supervise():
                    if self.cancel_event.is_set():stop_reason[:]=['用户已请求取消'];return False
                    if time.monotonic()>self.deadline:stop_reason[:]=['网页监督超时'];return False
                    snap=self.cache.snapshot();status=self.status(snapshot=snap);r=status['readiness'];base=status['base_control'];bridge=status['bridge']
                    age=base.get('feedback_age_s');owner=base.get('owner');bridge_id=expected_source or bridge.get('source_id')
                    control_issue=self._control_issue(status,expected_source)
                    if control_issue:
                        if not stop_context:
                            stop_context.update(code=control_issue[0],base=dict(base),bridge=dict(bridge),expected_control_source=expected_source,wall_time=time.time())
                            stop_reason[:]=[control_issue[1]]
                        return False
                    if owner==bridge_id:saw_bridge_owner[0]=True
                    elif saw_bridge_owner[0] and base.get('reason') not in ('零速指令',):
                        stop_context.update(code='BASE_OWNER_LOST',wall_time=time.time(),base=dict(base),
                            bridge=dict(bridge),expected_control_source=bridge_id,point_index=fields['point_index'])
                        stop_reason[:]=['底盘控制权已中断'];return False
                    if not (r['inputs_ready'] and r['map_loaded'] and r['navigation_nodes_active'] and snap.get('data_ready')):
                        failed=[str(row.get('label') or row.get('id')) for row in snap.get('checks',[]) if not row.get('ok') and not row.get('optional') and row.get('id') in ('bridge','odom','odom_tf','localization','map','scan','fusion','valid_odom_source')]
                        if not snap.get('available'):
                            # Missing telemetry cannot establish that every ROS
                            # node has failed. Preserve the exact cache error.
                            failed=['ROS 状态快照不可用或过期']
                        else:
                            for key,label in (('inputs_ready','扫描、里程计或 TF'),('map_loaded','地图或定位节点'),('navigation_nodes_active','导航节点或动作服务')):
                                if not r.get(key) and label not in failed and (key!='inputs_ready' or not failed):failed.append(label)
                            if not snap.get('data_ready') and not failed:failed.append('地图位姿或扫描数据')
                        stop_context.update(code='NAVIGATION_INPUT_UNREADY',wall_time=time.time(),
                            readiness={k:r.get(k) for k in ('inputs_ready','map_loaded','navigation_nodes_active')},
                            available=snap.get('available'),data_ready=snap.get('data_ready'),bridge_age_s=snap.get('bridge_age_s'),
                            snapshot_error=copy.deepcopy(snap.get('snapshot_error')),error=snap.get('error'),
                            checks=copy.deepcopy([row for row in snap.get('checks',[]) if row.get('id') not in ('execution','calibration')]),
                            input_timing=copy.deepcopy(snap.get('input_timing',{})),snapshot_timing=copy.deepcopy(snap.get('snapshot_timing')),
                            inputs=copy.deepcopy(snap.get('inputs',{})),pose=copy.deepcopy(snap.get('pose')),
                            lifecycle=copy.deepcopy(snap.get('lifecycle',{})),actions=copy.deepcopy(snap.get('actions',{})),
                            lidar_diagnostics=copy.deepcopy(snap.get('lidar_diagnostics')),base=dict(base),bridge=dict(bridge))
                        stop_reason[:]=['定位、传感器或导航状态失效：'+('、'.join(failed) if failed else '详情见任务记录')];return False
                    watchdog.observe_rotation((snap.get('pose') or {}).get('yaw_rad'))
                    issue=watchdog.reason()
                    if issue:stop_reason[:]=[issue];return False
                    pending=self.interlock.read()
                    if pending.get('mode')=='pending':return pending.get('epoch')==epoch and pending.get('task_id')==job_id
                    return self.interlock.heartbeat(epoch,job_id)
                def feedback(info,leg=(job_id,index),progress=fields,guard=watchdog):
                    if self.cancel_event.is_set() or self.active_leg!=leg:return
                    guard.observe(info.get('distance_remaining_m'))
                    self.jobs.update(job_id,'EXECUTING',**progress,feedback=info)
                def accepted(goal_uuid,leg=(job_id,index),progress=fields):
                    if self.cancel_event.is_set() or self.active_leg!=leg:return
                    self.mode='EXECUTING'
                    self.jobs.update(job_id,'EXECUTING',**progress,reason='导航执行中',goal_uuid=goal_uuid)
                result=self.ros.navigate(target,feedback,supervise,lambda:self.interlock.activate(epoch,job_id),accepted)
                if result!='SUCCEEDED':
                    terminal=result if result in TERMINAL else 'ABORTED'
                    reason=stop_reason[0] if stop_reason else (self._navigation_failure_reason(leg_started) if terminal=='ABORTED' else '导航被取消或未完成')
                    break
                if self.cancel_event.is_set():terminal='CANCELED';reason='用户已请求取消';break
                if not self.interlock.hold(epoch,job_id):terminal='CANCELED';reason='导航控制授权已撤销';break
                self.active_leg=None
                arrived={**fields,'completed_points':index+1}
                self.jobs.update(job_id,'ARRIVED',**arrived,reason='目标已到达')
                issue=self._wait_after_arrival(job_id,epoch,arrivals[index%len(targets)],arrived)
                if issue:terminal='CANCELED';reason=issue;break
            else:terminal='SUCCEEDED';reason='已完成全部目标'
        except Exception as error:reason=str(error)
        finally:
            try:self.interlock.stop(reason)
            except (OSError,RuntimeError):pass
            with self.lock:
                self.active_leg=None
                retained=self._settle_localization_after_motion()
                if self.active_job==job_id:self.active_job=None;self.motion_source_id=None
                self.mode='NAVIGATION_READY' if self.processes.running('navigation') else 'IDLE'
            self.jobs.update(job_id,terminal,wait_token=None,wait_remaining_s=0,reason=reason,stop_context=stop_context,
                             localization_confirmation_retained=retained)

    def dispatch(self,op,value):
        if op=='status':return self.status()
        if op=='run_history':return self.jobs.history(value.get('limit',20),value.get('cursor'),value.get('map_id'))
        if op=='run_detail':return self.jobs.detail(value.get('job_id'))
        if op=='navigation_log':return self._navigation_log()
        if op=='continue_task':return self._continue_task(value)
        if op=='activity':
            with self.lock:return {'active_job':self.active_job,'operation_job':self.operation_job,'unresolved':self.ros.unresolved()}
        if op=='manual_control':
            with self.lock:
                if self.active_job or self.operation_job or self.ros.unresolved():
                    raise ValueError('导航任务或模式切换尚未结束')
                return {'accepted':True,'localization_confirmation_retained':bool(self.localization.get('operator_confirmed'))}
        if op=='job':return self.jobs.get(value.get('job_id'))
        if op in ('inputs_start','inputs_stop','modes_stop','mapping_start','mapping_stop','localization_start','navigation_start','initial_pose','global_localization','preview'):return self._submit(op,value)
        if op=='cancel':
            with self.lock:
                self.interlock.stop('用户停止或取消')
                self.cancel_event.set()
                if self.active_job:self.jobs.update(self.active_job,'CANCELING',reason='已请求取消，等待导航终态')
                self.ros.cancel()
                return {'requested':True,'active_job':self.active_job}
        if op=='heartbeat':
            with self.lock:
                if value.get('job_id')!=self.active_job or self.cancel_event.is_set():raise ValueError('任务已结束或取消')
                self.deadline=time.monotonic()+self.supervision;return {'accepted':True}
        with self.lock:
            # Let identical motion requests reach the persistent idempotency
            # table even while that same job is still executing.
            if op=='goal':return self._start_motion(value,[self._target(value)])
            if op=='task':
                identity=self._same_map(value);tasks=self.store.tasks(identity['map_id'])
                task=next((t for t in tasks if t['id']==value.get('task_id')),None)
                if not task or task['needs_review'] or task['map_revision']!=identity['map_revision']:raise ValueError('任务不存在或地图版本需要复核')
                if type(task['loops']) is not int or not 0<=task['loops']<=20:raise ValueError('地图导航任务循环次数需在 0 至 20 之间')
                points={p['id']:p for p in self.store.waypoints(identity['map_id'])};targets=[]
                for point_id in task['waypoint_ids']:
                    p=points.get(point_id)
                    if not p:raise ValueError('任务点已不存在')
                    targets.append(self._target({**identity,'pose':{'x_m':p['x'],'y_m':p['y'],'yaw_rad':p['yaw']}}))
                return self._start_motion(value,targets,task['loops'],{**task,'target_names':[points[i]['name'] for i in task['waypoint_ids']]})
            if self.active_job or self.operation_job:raise ValueError('当前已有任务或模式切换')
            if op=='confirm_localization':return self._confirm_localization(value)
            if op=='nomotion_update':
                self._same_map(value);self._parked()
                if time.monotonic()-self.last_nomotion<2:raise ValueError('静止更新请求过于频繁')
                self.ros.nomotion_update();self.last_nomotion=time.monotonic();return {'accepted':True}
            raise ValueError('未知网关操作')

    def close(self):
        self.closed=True;self.cancel_event.set()
        try:self.interlock.stop('网关关闭')
        except (OSError,RuntimeError):pass
        self.ros.cancel();self.pool.shutdown(wait=True);self.processes.close();self.jobs.close()
