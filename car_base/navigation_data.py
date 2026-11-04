"""Read-only ROS view contract; no ROS or chassis dependency in HTTP workers."""
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import time
import zlib

DEFAULT_CACHE = Path('/run/norco-navigation-view')


def map_source_topics(config):
    topics=[config['map_topic'],*config.get('map_fallback_topics',[])]
    if len(topics)>4 or any(not isinstance(t,str) or not re.fullmatch(r'/(?:[A-Za-z_][A-Za-z0-9_]*)(?:/[A-Za-z_][A-Za-z0-9_]*)*',t) for t in topics):
        raise ValueError('地图输入必须是最多四个明确的 ROS 话题')
    return list(dict.fromkeys(topics))


def select_map_source(topics,publishers,frame,available=None):
    """Select a received, unique configured source without mixing generations."""
    for topic in topics:
        values=publishers.get(topic,[])
        if len(values)>1:return None,topic+' 存在多个地图发布者'
        if not values:continue
        publisher=values[0];gid=publisher.get('gid','')
        if not isinstance(gid,str) or not re.fullmatch('[a-fA-F0-9]{48}',gid):return None,topic+' 发布源标识无效'
        if publisher.get('type')!='nav_msgs/msg/OccupancyGrid':return None,topic+' 地图类型不符'
        key={'topic':topic,'frame':frame,'gid':gid.lower()}
        reference=hashlib.sha256(json.dumps(key,sort_keys=True).encode()).hexdigest()
        if available is not None and available.get(topic,{}).get('source_reference')!=reference:continue
        return {'topic':topic,'reference':reference,'publisher':publisher},None
    return None,'没有地图发布者：'+'、'.join(topics)


def diagnostic_level(value):
    """ROS byte fields are bytes in Humble and may be integers elsewhere."""
    if isinstance(value,(bytes,bytearray)) and len(value)==1:value=value[0]
    if type(value) is not int or not 0<=value<=3:raise ValueError('雷达诊断等级格式无效')
    return value


def summarize_diagnostics(msg):
    return {'statuses':[{'name':str(s.name)[:160],'level':diagnostic_level(s.level),'message':str(s.message)[:300],
            'values':{str(v.key)[:100]:str(v.value)[:200] for v in s.values[:40]}} for s in msg.status[:16]]}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def fresh(age, maximum=.5, maximum_future=.25):
    return finite(age) and -maximum_future <= age <= maximum


def yaw(q):
    return math.atan2(2*(q.x*q.y+q.w*q.z), 1-2*(q.y*q.y+q.z*q.z))


def project_xy(x, y, transform):
    """Project a planar scan through its full 3-D rigid transform."""
    q, p = transform.rotation, transform.translation
    return [p.x+(1-2*(q.y*q.y+q.z*q.z))*x+2*(q.x*q.y-q.w*q.z)*y,
            p.y+2*(q.x*q.y+q.w*q.z)*x+(1-2*(q.x*q.x+q.z*q.z))*y]


def sample_scan_points(msg,maximum,transform=None):
    """Bounded LaserScan projection, preserving beam angles and full extrinsics."""
    if type(maximum) is not int or not 1<=maximum<=4000:raise ValueError('扫描显示点数上限无效')
    if not all(finite(v) for v in (msg.angle_min,msg.angle_increment,msg.range_min,msg.range_max)) or msg.range_min<0 or msg.range_max<=msg.range_min:
        raise ValueError('扫描角度或量程无效')
    if len(msg.ranges)>1 and msg.angle_increment<=0:raise ValueError('扫描角增量无效')
    stride=max(1,math.ceil(len(msg.ranges)/maximum));points=[]
    for i in range(0,len(msg.ranges),stride):
        distance=msg.ranges[i]
        if not math.isfinite(distance) or not msg.range_min<=distance<=msg.range_max:continue
        angle=msg.angle_min+i*msg.angle_increment;x=distance*math.cos(angle);y=distance*math.sin(angle);z=0
        if transform:
            px,py=project_xy(x,y,transform);q,p=transform.rotation,transform.translation
            z=p.z+2*(q.x*q.z-q.w*q.y)*x+2*(q.y*q.z+q.w*q.x)*y;x,y=px,py
        if all(math.isfinite(v) for v in (x,y,z)):points.append([round(x,3),round(y,3),round(z,3)])
    return points


def sample_pointcloud(msg,maximum,transform=None):
    """Bounded XYZ extraction with full rigid transform and row-padding support."""
    fields={f.name:f for f in msg.fields}
    if not all(name in fields and fields[name].datatype==7 for name in ('x','y','z')):raise ValueError('点云缺少float32 XYZ字段')
    if not 1<=maximum<=4000 or msg.width*msg.height<=0:return []
    offsets=[fields[name].offset for name in ('x','y','z')]
    if min(offsets)<0 or max(offsets)+4>msg.point_step:raise ValueError('点云字段偏移无效')
    if msg.row_step<msg.width*msg.point_step or len(msg.data)<msg.height*msg.row_step:raise ValueError('点云数据长度或行跨度无效')
    unpack=struct.Struct(('>' if msg.is_bigendian else '<')+'f').unpack_from
    total=msg.width*msg.height;stride=max(1,math.ceil(total/maximum));points=[];matrix=None
    if transform:
        q=transform.rotation;p=transform.translation
        matrix=((1-2*(q.y*q.y+q.z*q.z),2*(q.x*q.y-q.w*q.z),2*(q.x*q.z+q.w*q.y),p.x),
                (2*(q.x*q.y+q.w*q.z),1-2*(q.x*q.x+q.z*q.z),2*(q.y*q.z-q.w*q.x),p.y),
                (2*(q.x*q.z-q.w*q.y),2*(q.y*q.z+q.w*q.x),1-2*(q.x*q.x+q.y*q.y),p.z))
    for index in range(0,total,stride):
        base=(index//msg.width)*msg.row_step+(index%msg.width)*msg.point_step
        xyz=[unpack(msg.data,base+offset)[0] for offset in offsets]
        if not all(math.isfinite(v) for v in xyz):continue
        if matrix:xyz=[sum(row[i]*xyz[i] for i in range(3))+row[3] for row in matrix]
        points.append([round(v,3) for v in xyz])
    return points


def map_resource(width, height, resolution, origin, frame, cells):
    if not (0 < width <= 8192 and 0 < height <= 8192 and width*height <= 4000000):
        raise ValueError('地图尺寸超出只读视图限制')
    if not finite(resolution) or resolution <= 0 or len(cells) != width*height:
        raise ValueError('地图分辨率或栅格长度无效')
    if not all(finite(v) for v in origin) or len(origin) != 3 or not frame:
        raise ValueError('地图原点或坐标系无效')
    # PNG top row is the map's largest Y row; OccupancyGrid starts at smallest Y.
    palette = bytes(205 if v < 0 else round(255*(1-v/100)) for v in range(-1, 101))
    values = bytearray();occupancy_bytes=bytearray()
    for v in cells:
        if not -1 <= v <= 100:raise ValueError('非法占据概率')
        values.append(palette[v+1])
        occupancy_bytes.append(v+1)
    meta = {'width':width,'height':height,'resolution_m':resolution,
            'origin':{'x_m':origin[0],'y_m':origin[1],'yaw_rad':origin[2]},'frame_id':frame}
    version = hashlib.sha256(json.dumps(meta,sort_keys=True).encode()+bytes(values)).hexdigest()
    def chunk(kind, data):
        return struct.pack('!I',len(data))+kind+data+struct.pack('!I',zlib.crc32(kind+data)&0xffffffff)
    pixels=b''.join(b'\0'+values[y*width:(y+1)*width] for y in range(height-1,-1,-1))
    png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',width,height,8,0,0,0,0))
    png+=chunk(b'IDAT',zlib.compress(pixels,3))+chunk(b'IEND',b'')
    return dict(meta,version=version,occupancy_digest=hashlib.sha256(occupancy_bytes).hexdigest()),png


class NavigationCache:
    def __init__(self, folder=DEFAULT_CACHE):
        self.folder=Path(folder)

    def snapshot(self, geometry_calibrated=False, now=None, include_scan_points=True):
        snapshot_error=None
        try:
            # The writer atomically replaces this file. Read one bounded file
            # generation, then sample the clock: a pre-read clock can precede
            # the new generation and falsely report a negative snapshot age.
            with (self.folder/'status.json').open('rb') as stream:
                raw=stream.read(2000001)
            if len(raw)>2000000:raise ValueError('快照过大')
            value=json.loads(raw,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('非有限值')))
            if not isinstance(value,dict) or value.get('schema_version')!=1:raise ValueError('快照版本不兼容')
            if not include_scan_points and isinstance(value.get('scan'),dict):
                points=value['scan'].pop('points',[])
                value['scan']['point_count']=len(points)
            generated=value['generated_mono_s']
            observed=time.monotonic() if now is None else now
            if not finite(generated) or not finite(observed):raise ValueError('快照计时无效')
            elapsed=observed-generated
            if elapsed<0:raise ValueError('快照不属于当前启动周期')
            result=value  # A private JSON decode; no shared mutable cache to copy.
        except (OSError,ValueError,TypeError,KeyError) as error:
            snapshot_error={'code':'SNAPSHOT_READ_ERROR','detail':str(error)[:200]}
            result={'map':None,'pose':None,'scan':None,'checks':[],
                    'bridge_error':'ROS只读状态快照不可用：'+snapshot_error['detail']}
            elapsed=None
        bridge_ok=fresh(elapsed,1.5)
        odom_source=result.get('odom_source','encoder_imu')
        checks=[{'id':'bridge','label':'ROS 数据连接','ok':bridge_ok,'age_s':elapsed}]
        for row in result.get('checks',[]):
            row=dict(row)
            if row.get('id')=='fusion' and odom_source=='raw_encoder':row['optional']=True
            if finite(row.get('age_s')):row['age_s']+=elapsed or 0
            if 'age_s' in row:row['ok']=bool(row.get('ok')) and fresh(row['age_s'],row.get('max_age_s',.5),row.get('max_future_s',.25))
            row['ok']=bool(row.get('ok')) and bridge_ok
            checks.append(row)
        for name in ('pose','scan'):
            item=result.get(name)
            if item:
                age=item.get('age_s')
                item['age_s']=age+elapsed if finite(age) and elapsed is not None else None
                if not bridge_ok or not fresh(item['age_s']):result[name]=None
        required={'bridge','odom','odom_tf','localization','map','scan'}
        if odom_source=='encoder_imu':required.add('fusion')
        if odom_source not in ('raw_encoder','encoder_imu'):required.add('valid_odom_source')
        good={r['id'] for r in checks if r['ok']}
        data_ready=required<=good and all(result.get(key) is not None for key in ('map','pose','scan'))
        checks.extend([{'id':'calibration','label':'轮径/轮距落地标定','ok':bool(geometry_calibrated)},
                       {'id':'execution','label':'Nav2 与统一运动保护','ok':False,
                        'reason':'本版仅开放真实地图只读查看；导航执行尚未接入'}])
        blocked=[r.get('reason') or r['label']+'未就绪' for r in checks if not r['ok'] and not r.get('optional')]
        if odom_source not in ('raw_encoder','encoder_imu'):blocked.append('里程计来源配置无效')
        lifecycle={}
        if bridge_ok:
            for name,item in result.get('lifecycle',{}).items():
                age=item.get('age_s')
                if finite(age) and elapsed is not None and fresh(age+elapsed,3):
                    lifecycle[name]={**item,'age_s':age+elapsed}
        lidar=result.get('lidar_diagnostics')
        if lidar:
            age=lidar.get('age_s');lidar['age_s']=age+elapsed if finite(age) and elapsed is not None else None
            lidar['available']=bridge_ok and fresh(lidar['age_s'],3)
        inputs={}
        for name,item in result.get('inputs',{}).items():
            age=item.get('age_s');age=age+elapsed if finite(age) and elapsed is not None else None
            inputs[name]={'ok':bool(item.get('ok')) and bridge_ok and fresh(age),'age_s':age}
        input_timing={}
        for name,entry in result.get('input_timing',{}).items():
            if not isinstance(entry,dict):continue
            entry=dict(entry)
            for key in ('receive_age_s','header_age_s'):
                age=entry.get(key)
                entry[key]=age+elapsed if finite(age) and elapsed is not None else None
            input_timing[name]=entry
        return {'available':bridge_ok,'frame_id':'map','map':result.get('map'),
                'pose':result.get('pose'),'scan':result.get('scan'),'checks':checks,
                'data_ready':data_ready,'navigation_ready':False,'execution_enabled':False,
                'reasons':blocked,'bridge_age_s':elapsed,'source':'ros2_read_only',
                'outline':result.get('outline'),'error':result.get('bridge_error'),'snapshot_error':snapshot_error,
                'odom_source':odom_source,'publishers':result.get('publishers',{}),
                'lifecycle':lifecycle,'actions':result.get('actions',{}) if bridge_ok else {},
                'input_timing':input_timing,'snapshot_timing':result.get('snapshot_timing'),
                'lidar_diagnostics':lidar,'inputs':inputs,'nodes':result.get('nodes',[]) if bridge_ok else [],
                'mapping':result.get('mapping',{}) if bridge_ok else {},
                'map_source':result.get('map_source') if bridge_ok else None}

    def pointcloud(self):
        try:
            p=self.folder/'cloud.json'
            if p.stat().st_size>1000000:raise ValueError('点云快照过大')
            value=json.loads(p.read_text());elapsed=time.monotonic()-value['generated_mono_s'];age=value['age_s']+elapsed
            if not fresh(elapsed,1) or not fresh(age,1):raise ValueError('点云已过期')
            points=value.get('points')
            empty_scan=value.get('kind')=='laser_scan_2d' and type(value.get('beam_count')) is int and value['beam_count']>0
            if not isinstance(points,list) or len(points)>4000 or (not points and not empty_scan):raise ValueError('没有有效点云')
            return dict(value,age_s=age,available=True,decimated=True)
        except (OSError,ValueError,TypeError,KeyError):
            return {'available':False,'points':[],'frame_id':'base_footprint','decimated':True,'reason':'尚无有效的新鲜点云'}

    def image(self, version):
        if not isinstance(version,str) or not re.fullmatch('[a-f0-9]{64}',version):
            raise ValueError('地图版本无效')
        p=self.folder/('map-'+version+'.png')
        if p.stat().st_size>5000000:raise ValueError('地图图像过大')
        return p.read_bytes()
