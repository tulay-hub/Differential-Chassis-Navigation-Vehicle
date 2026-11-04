"""ROS-independent contracts for map identity, goal validation and job tracking."""
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from car_base.map_store import MapConflict, read_gray_png
from car_base.navigation_data import map_resource

REQUEST_ID=re.compile(r'^[A-Za-z0-9_-]{8,80}$')
TERMINAL={'SUCCEEDED','CANCELED','ABORTED','FAILED','REJECTED'}
CARTOGRAPHER_NODES=frozenset({'h7_cartographer','h7_cartographer_grid',
                            'cartographer_node','cartographer_occupancy_grid_node'})
MAPPING_NODES=CARTOGRAPHER_NODES | {'slam_toolbox'}


def number(value,name):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError(name+'必须是有限数字')
    return float(value)


def request_id(value):
    if not isinstance(value,str) or not REQUEST_ID.fullmatch(value):
        raise ValueError('request_id 必须为 8～80 位字母、数字、下划线或横线')
    return value


def map_identity(identity,revision):
    if not isinstance(identity,str) or not re.fullmatch('[a-f0-9]{32}',identity):raise ValueError('地图 ID 无效')
    if type(revision) is not int or revision<1:raise ValueError('地图版本无效')
    return {'map_id':identity,'map_revision':revision}


def validate_pose(value):
    if not isinstance(value,dict) or set(value)!={'x_m','y_m','yaw_rad'}:raise ValueError('位姿需要 x_m、y_m 和 yaw_rad')
    pose={name:number(value[name],name) for name in ('x_m','y_m','yaw_rad')}
    if abs(pose['yaw_rad'])>math.pi+1e-9:raise ValueError('朝向需在 -π 至 π 弧度之间')
    return pose


def cell_value(meta,pixels,x,y):
    """Read a map-frame point from top-down grayscale pixels, honoring origin yaw."""
    x,y=number(x,'x_m'),number(y,'y_m');origin=meta['origin'];a=origin['yaw_rad'];r=meta['resolution_m']
    dx,dy=x-origin['x_m'],y-origin['y_m'];c,s=math.cos(a),math.sin(a)
    col=math.floor((c*dx+s*dy)/r);row=math.floor((-s*dx+c*dy)/r)
    w,h=meta['width'],meta['height']
    if not 0<=col<w or not 0<=row<h:raise ValueError('位置在地图范围之外')
    return pixels[(h-1-row)*w+col]


def occupancy(gray):
    probability=(255-gray)/255.0
    return 100 if probability>.65 else 0 if probability<.196 else -1


def require_free(meta,pixels,pose):
    value=occupancy(cell_value(meta,pixels,pose['x_m'],pose['y_m']))
    if value!=0:raise ValueError('目标位于未知或占据区域')


def resolve_map(store,identity,revision):
    """Resolve only a registered immutable revision and verify every exported byte."""
    ident=map_identity(identity,revision);meta=store.get(identity,revision)
    if meta['frame_id']!='map':raise ValueError('地图坐标系必须为 map')
    paths=store.artifact_paths(identity,revision)
    if paths is None:raise ValueError('尚未配置 ROS 地图目录')
    image=store.image(identity,revision);width,height,pixels=read_gray_png(image)
    if (width,height)!=(meta['width'],meta['height']):raise ValueError('地图尺寸与数据库不一致')
    origin=meta['origin'];pgm=('P5\n'+str(width)+' '+str(height)+'\n255\n').encode()+pixels
    yaml=('image: '+json.dumps(Path(paths['pgm']).name)+'\nresolution: '+str(meta['resolution_m'])+
          '\norigin: '+json.dumps([origin['x_m'],origin['y_m'],origin['yaw_rad']])+
          '\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n').encode()
    expected={'yaml':yaml,'pgm':pgm,'png':image}
    directory=Path(paths['directory']).resolve(strict=True)
    for kind,data in expected.items():
        target=Path(paths[kind])
        if target.is_symlink() or target.resolve(strict=True).parent!=directory or target.read_bytes()!=data:
            raise MapConflict('地图文件与所选数据库版本不一致：'+kind)
    # nav2_map_server defaults to trinary mode; its loaded grid can differ from
    # the continuous SLAM snapshot even when this is the same map revision.
    cells=[occupancy(v) for row in range(height-1,-1,-1) for v in pixels[row*width:(row+1)*width]]
    live_meta,_=map_resource(width,height,meta['resolution_m'],
        [origin['x_m'],origin['y_m'],origin['yaw_rad']],'map',cells)
    return {**ident,'name':meta['name'],'yaml_path':paths['yaml'],'yaml_sha256':hashlib.sha256(yaml).hexdigest(),
            'pgm_sha256':hashlib.sha256(pgm).hexdigest(),'expected_grid_digest':live_meta['occupancy_digest'],
            'metadata':meta,'pixels':pixels}


def ros_map_matches(resolved,live):
    """Compare trinary cells exactly and allow only ROS float representation noise."""
    if not isinstance(live,dict):return False
    meta=resolved['metadata'];a=meta['origin'];b=live.get('origin') or {}
    try:
        if (live.get('frame_id')!='map' or live['width']!=meta['width'] or live['height']!=meta['height'] or
            live.get('occupancy_digest')!=resolved['expected_grid_digest']):return False
        if abs(number(live['resolution_m'],'resolution')-meta['resolution_m'])>1e-6:return False
        if any(abs(number(b[k],k)-a[k])>1e-5 for k in ('x_m','y_m')):return False
        delta=number(b['yaw_rad'],'yaw')-a['yaw_rad']
        return abs(math.atan2(math.sin(delta),math.cos(delta)))<=1e-5
    except (KeyError,TypeError,ValueError):return False


def scan_alignment(resolved,scan,distance_m=.18):
    """Estimate whether map-frame scan endpoints are near occupied map cells.

    A numeric score helps flag an obviously wrong pose; it does not establish
    localization correctness in repeated or symmetric environments.
    """
    points=(scan or {}).get('points') or [];meta=resolved['metadata'];pixels=resolved['pixels']
    resolution=meta['resolution_m'];radius=min(8,max(1,math.ceil(distance_m/resolution)))
    hit=considered=0
    for point in points[::max(1,math.ceil(len(points)/300))]:
        if not isinstance(point,(tuple,list)) or len(point)<2:continue
        try:
            x,y=number(point[0],'x'),number(point[1],'y');considered+=1
            matched=False
            for iy in range(-radius,radius+1):
                if matched:break
                for ix in range(-radius,radius+1):
                    if math.hypot(ix,iy)*resolution>distance_m:continue
                    try:matched=occupancy(cell_value(meta,pixels,x+ix*resolution,y+iy*resolution))==100
                    except ValueError:continue
                    if matched:break
            if matched:hit+=1
        except ValueError:continue
    return {'samples':considered,'matched':hit,'ratio':hit/considered if considered else 0.0,
            'passes':considered>=20 and hit/considered>=.55}


def stable_pose(samples,seconds=2.0,position_m=.08,yaw_rad=.12):
    """Require a window of map poses, while tolerating an unchanged stationary pose."""
    if len(samples)<3 or samples[-1][0]-samples[0][0]<seconds:return False
    first=samples[0][1]
    for _,pose in samples:
        if math.hypot(pose['x_m']-first['x_m'],pose['y_m']-first['y_m'])>position_m:return False
        delta=pose['yaw_rad']-first['yaw_rad']
        if abs(math.atan2(math.sin(delta),math.cos(delta)))>yaw_rad:return False
    return True


def readiness(snapshot,resolved,localization,localization_owned,navigation_owned,base,interlock,active_job=None):
    """Build independent readiness flags; unknown evidence never implies ready."""
    inputs=bool(snapshot.get('available')) and all(snapshot.get('inputs',{}).get(n,{}).get('ok')
                                                     for n in ('scan','odom','odom_tf'))
    nodes={n.get('name') for n in snapshot.get('nodes',[])}
    pubs=snapshot.get('publishers',{}).get('/map',[])
    active=lambda name:snapshot.get('lifecycle',{}).get(name,{}).get('label')=='active'
    map_loaded=(localization_owned and resolved is not None and ros_map_matches(resolved,snapshot.get('map')) and
                len(pubs)==1 and pubs[0].get('node')=='map_server' and
                active('map_server') and active('amcl') and not (MAPPING_NODES & nodes))
    data=bool(snapshot.get('data_ready')) and inputs and map_loaded
    initialized=bool(localization.get('initialized')) and map_loaded
    converged=(initialized and data and bool(localization.get('covariance_ok')) and
               bool(localization.get('scan_alignment',{}).get('passes')) and
               bool(localization.get('operator_confirmed')))
    command_publishers=snapshot.get('publishers',{}).get('/cmd_vel',[])
    nav_nodes=(navigation_owned and len(command_publishers)==1 and command_publishers[0].get('node')=='velocity_smoother' and all(active(n) for n in
                 ('controller_server','planner_server','bt_navigator','velocity_smoother')) and
               all(snapshot.get('actions',{}).get(n) for n in ('navigate_to_pose','compute_path_to_pose')))
    age=base.get('feedback_age_s');base_free=(base.get('state')=='DISABLED' and base.get('owner') is None and
                          base.get('allow_motion') is True and finite_number(age) and 0<=age<=.3)
    motion_available=base_free and active_job is None and interlock.get('mode') in ('legacy','stopped')
    flags={'inputs_ready':inputs,'map_loaded':bool(map_loaded),'localization_initialized':initialized,
           'localization_converged':converged,'navigation_nodes_active':bool(nav_nodes),
           'motion_owner_available':motion_available}
    flags['can_send_goal']=all(flags.values())
    labels={'inputs_ready':'扫描、里程计或 TF 不新鲜','map_loaded':'加载地图与当前版本不一致或定位节点未激活',
            'localization_initialized':'AMCL 尚未初始化','localization_converged':('定位确认已保留，等待当前定位数据与扫描贴合恢复' if localization.get('operator_confirmed') else '请先完成本地图首次定位与实车位姿确认'),
            'navigation_nodes_active':'受管理 Nav2 节点、动作服务或速度发布者未就绪','motion_owner_available':'底盘反馈、停车或控制权未就绪'}
    return {**flags,'reasons':[label for key,label in labels.items() if not flags[key]]}


def finite_number(value):
    return type(value) in (int,float) and math.isfinite(value)


class ProgressWatchdog:
    """Bound one Nav2 leg even when browser supervision remains connected."""
    def __init__(self,goal_timeout_s,no_progress_timeout_s,now=None):
        self.started=time.monotonic() if now is None else now
        self.last_progress=self.started;self.best=None;self.rotation_baseline=None
        self.goal_timeout=float(goal_timeout_s);self.no_progress_timeout=float(no_progress_timeout_s)

    def observe(self,distance,now=None):
        if not finite_number(distance) or distance<0:return
        now=time.monotonic() if now is None else now
        if self.best is None or distance<self.best-.03:
            self.best=float(distance);self.last_progress=now

    def observe_rotation(self,yaw,now=None):
        """Actual rotation counts as progress; fixed headings and jitter do not."""
        if not finite_number(yaw):return
        now=time.monotonic() if now is None else now
        if self.rotation_baseline is None:
            self.rotation_baseline=float(yaw)
            return
        delta=math.atan2(math.sin(yaw-self.rotation_baseline),math.cos(yaw-self.rotation_baseline))
        if abs(delta)>.10:
            self.rotation_baseline=float(yaw);self.last_progress=now

    def reason(self,now=None):
        now=time.monotonic() if now is None else now
        if now-self.started>self.goal_timeout:return '导航单点运行超时'
        if now-self.last_progress>self.no_progress_timeout:return '导航长时间没有进展'
        return None


class JobRegistry:
    """Persistent jobs plus bounded transition events; no automatic replay."""
    EVENT_LIMIT=5000
    def __init__(self,path=None,limit=10000):
        self.lock=threading.RLock();self.limit=limit
        if path is not None:Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(str(path) if path is not None else ':memory:',timeout=5,check_same_thread=False)
        self.db.executescript('''CREATE TABLE IF NOT EXISTS jobs(
            job_id TEXT PRIMARY KEY,request_id TEXT NOT NULL UNIQUE,fingerprint TEXT NOT NULL,
            state TEXT NOT NULL,record TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS job_events(event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,at_s REAL NOT NULL,state TEXT NOT NULL,detail TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS job_events_job ON job_events(job_id,event_id);''')
        with self.db:
            for identity,state,record in self.db.execute('SELECT job_id,state,record FROM jobs').fetchall():
                if state not in TERMINAL:
                    job=json.loads(record);job.update(state='ABORTED',finished_at=time.time(),reason='网关重启，旧任务不会自动重发')
                    self._event(job)
                    self.db.execute('UPDATE jobs SET state=?,record=? WHERE job_id=?',('ABORTED',json.dumps(job,ensure_ascii=False),identity))

    def _event(self,job):
        detail={k:job[k] for k in ('reason','point_index','point_count','lap','completed_points','target_name','wait_s','wait_remaining_s','task_name') if k in job}
        self.db.execute('INSERT INTO job_events(job_id,at_s,state,detail) VALUES(?,?,?,?)',
                        (job['job_id'],time.time(),job['state'],json.dumps(detail,ensure_ascii=False,allow_nan=False)))
        job['event_count']=job.get('event_count',0)+1
        self.db.execute('DELETE FROM job_events WHERE job_id=? AND event_id < COALESCE((SELECT event_id FROM job_events WHERE job_id=? ORDER BY event_id DESC LIMIT 1 OFFSET ?),0)',(job['job_id'],job['job_id'],self.EVENT_LIMIT-1))
        self.db.execute('DELETE FROM job_events WHERE event_id <= (SELECT COALESCE(MAX(event_id),0)-100000 FROM job_events)')

    def create(self,kind,req_id,payload):
        request_id(req_id)
        fingerprint=hashlib.sha256(json.dumps([kind,payload],sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        with self.lock,self.db:
            prior=self.db.execute('SELECT fingerprint,record FROM jobs WHERE request_id=?',(req_id,)).fetchone()
            if prior:
                if prior[0]!=fingerprint:raise MapConflict('request_id 已用于不同请求')
                return json.loads(prior[1]),False
            if self.db.execute('SELECT count(*) FROM jobs').fetchone()[0]>=self.limit:raise ValueError('任务记录已满')
            identity='job-'+uuid.uuid4().hex
            job={'job_id':identity,'request_id':req_id,'kind':kind,'state':'PENDING','created_at':time.time()}
            self._event(job)
            self.db.execute('INSERT INTO jobs VALUES(?,?,?,?,?)',(identity,req_id,fingerprint,'PENDING',json.dumps(job,ensure_ascii=False)))
            return dict(job),True

    def update(self,identity,state,**fields):
        with self.lock,self.db:
            row=self.db.execute('SELECT record FROM jobs WHERE job_id=?',(identity,)).fetchone()
            if not row:raise ValueError('任务不存在')
            job=json.loads(row[0])
            if job['state'] in TERMINAL:return dict(job)
            transition=state!=job['state'] or any(k in fields and fields[k]!=job.get(k) for k in ('point_index','lap'))
            job.update(state=state,updated_at=time.time(),**fields)
            if state in ('RUNNING','GOAL_PENDING','EXECUTING'):job.setdefault('started_at',time.time())
            if state in TERMINAL:job['finished_at']=time.time()
            if transition:self._event(job)
            self.db.execute('UPDATE jobs SET state=?,record=? WHERE job_id=?',(state,json.dumps(job,ensure_ascii=False,allow_nan=False),identity))
            return dict(job)

    def get(self,identity):
        with self.lock:
            row=self.db.execute('SELECT record FROM jobs WHERE job_id=?',(identity,)).fetchone()
            if not row:raise ValueError('任务不存在')
            return json.loads(row[0])

    def history(self,limit=20,cursor=None,map_id=None):
        if type(limit) is not int or not 1<=limit<=50:raise ValueError('记录条数需为1～50')
        if cursor is not None and (not isinstance(cursor,str) or not cursor.isdigit() or not 0<int(cursor)<2**63):raise ValueError('记录分页游标无效')
        if map_id is not None and (not isinstance(map_id,str) or not re.fullmatch('[a-f0-9]{32}',map_id)):raise ValueError('地图ID无效')
        found=[]
        with self.lock:
            query=self.db.execute('SELECT rowid,record FROM jobs WHERE rowid<? ORDER BY rowid DESC',(int(cursor) if cursor else 2**63-1,))
            for rowid,record in query:
                job=json.loads(record)
                if job.get('kind')!='navigate' or (map_id is not None and job.get('map_id')!=map_id):continue
                summary={k:v for k,v in job.items() if k not in ('plan','feedback','stop_context','wait_token')}
                found.append((rowid,summary))
                if len(found)>limit:break
        return {'runs':[v for _,v in found[:limit]],'next_cursor':str(found[limit-1][0]) if len(found)>limit else None}

    def detail(self,identity):
        with self.lock:
            job=self.get(identity)
            if job.get('kind')!='navigate':raise ValueError('该记录不是导航任务')
            rows=self.db.execute('SELECT event_id,at_s,state,detail FROM job_events WHERE job_id=? ORDER BY event_id DESC LIMIT 200',(identity,)).fetchall()
            events=[{'event_id':i,'at_s':at,'state':state,**json.loads(detail)} for i,at,state,detail in reversed(rows)]
            return {'job':job,'events':events,'events_truncated':job.get('event_count',len(events))>len(events)}

    def close(self):
        with self.lock:self.db.close()
