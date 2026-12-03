"""Versioned single-robot map workspace. No ROS calls and no motion commands."""
from io import BytesIO
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import struct
import threading
import tempfile
import time
import uuid
import unicodedata
import zipfile
import zlib
from .task_steps import normalize_steps

DEFAULT_STORE=Path(__file__).resolve().parents[1]/'data/map_workspace'


class MapConflict(ValueError):pass


def name_text(value):
    if not isinstance(value,str) or not value.strip() or len(value.strip())>80:
        raise ValueError('名称需为1～80个字符')
    return value.strip()


def name_key(value):return ' '.join(unicodedata.normalize('NFKC',name_text(value)).split()).casefold()


def numeric(value):
    if type(value) not in (int,float) or not math.isfinite(value):raise ValueError('坐标或角度不是有限数值')
    return value


def read_gray_png(data):
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('地图图像不是PNG')
    offset=8;compressed=bytearray();width=height=0
    while offset+12<=len(data):
        length=struct.unpack('!I',data[offset:offset+4])[0];kind=data[offset+4:offset+8]
        chunk=data[offset+8:offset+8+length]
        if len(chunk)!=length:raise ValueError('地图图像不完整')
        if kind==b'IHDR':
            width,height,depth,color,compression,filtering,interlace=struct.unpack('!2I5B',chunk)
            if not (0<width*height<=4000000 and depth==8 and color==0 and interlace==0):raise ValueError('地图图像格式不支持')
        elif kind==b'IDAT':compressed.extend(chunk)
        offset+=length+12
    expected=(width+1)*height
    decoder=zlib.decompressobj();raw=decoder.decompress(bytes(compressed),expected+1)
    if len(raw)!=expected or not decoder.eof:raise ValueError('地图图像长度无效')
    pixels=bytearray()
    for row in range(height):
        part=raw[row*(width+1):(row+1)*(width+1)]
        if part[0]!=0:raise ValueError('仅接受本系统保存的栅格地图')
        pixels.extend(part[1:])
    return width,height,pixels


def gray_png(width,height,pixels):
    def chunk(kind,data):return struct.pack('!I',len(data))+kind+data+struct.pack('!I',zlib.crc32(kind+data)&0xffffffff)
    raw=b''.join(b'\0'+pixels[y*width:(y+1)*width] for y in range(height))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',width,height,8,0,0,0,0))+chunk(b'IDAT',zlib.compress(raw,3))+chunk(b'IEND',b'')


class MapStore:
    def __init__(self,folder=DEFAULT_STORE,export_directory=None):
        self.folder=Path(folder);self.lock=threading.RLock();self.initialized=False
        self.export_directory=Path(export_directory) if export_directory is not None else None

    def artifact_paths(self,identity,revision):
        if self.export_directory is None:return None
        if not re.fullmatch('[a-f0-9]{32}',identity) or type(revision) is not int or revision<1:raise ValueError('地图文件标识无效')
        prefix='webmap_'+identity+'_r'+str(revision).zfill(4)
        return {'directory':str(self.export_directory),**{kind:str(self.export_directory/(prefix+'.'+kind)) for kind in ('pgm','png','yaml')}}

    def _publish_artifacts(self,meta,row):
        paths=self.artifact_paths(meta['id'],meta['revision'])
        if paths is None:return []
        self.export_directory.mkdir(parents=True,exist_ok=True)
        pixels=zlib.decompress(row['pixels']);w,h=meta['width'],meta['height']
        if len(pixels)!=w*h:raise ValueError('栅格文件尺寸不一致')
        o=meta['origin'];yaml='image: '+json.dumps(Path(paths['pgm']).name)+'\nresolution: '+str(meta['resolution_m'])+'\norigin: '+json.dumps([o['x_m'],o['y_m'],o['yaw_rad']])+'\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n'
        files={Path(paths['pgm']):('P5\n'+str(w)+' '+str(h)+'\n255\n').encode()+pixels,
               Path(paths['png']):bytes(row['png']),Path(paths['yaml']):yaml.encode()}
        for target,data in files.items():
            if target.exists() and (not target.is_file() or target.read_bytes()!=data):raise MapConflict('目标地图文件已有不同内容，已保留原文件：'+str(target))
        created=[]
        try:
            for target,data in files.items():
                if target.exists():continue
                temporary=None
                try:
                    with tempfile.NamedTemporaryFile(dir=self.export_directory,prefix='.webmap_',suffix='.tmp',delete=False) as stream:
                        temporary=Path(stream.name);stream.write(data);stream.flush();os.fsync(stream.fileno())
                    os.chmod(temporary,0o644)
                    try:os.link(temporary,target);created.append(str(target))
                    except FileExistsError:
                        if not target.is_file() or target.read_bytes()!=data:raise MapConflict('地图文件被其他程序占用，未覆盖：'+str(target))
                finally:
                    if temporary is not None:temporary.unlink(missing_ok=True)
        except BaseException:
            for name in reversed(created):
                target=Path(name)
                if target.is_file() and target.read_bytes()==files[target]:target.unlink()
            raise
        return created

    def sync_artifacts(self):
        if self.export_directory is None:raise ValueError('未配置地图文件保存目录')
        created=[];count=0
        with self.lock,self.db() as db:
            for item in db.execute('SELECT map_id,revision FROM versions ORDER BY map_id,revision'):
                meta,row=self._map(db,item['map_id'],item['revision']);created.extend(self._publish_artifacts(meta,row));count+=1
        return {'versions':count,'created_files':created,'directory':str(self.export_directory)}

    @contextmanager
    def db(self):
        self.folder.mkdir(parents=True,exist_ok=True,mode=0o750)
        db=sqlite3.connect(self.folder/'workspace.sqlite3',timeout=5);db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        if not self.initialized:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS maps(id TEXT PRIMARY KEY,name TEXT NOT NULL,revision INTEGER NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,request_id TEXT UNIQUE);
              CREATE TABLE IF NOT EXISTS map_archives(map_id TEXT PRIMARY KEY,archived_at REAL NOT NULL,FOREIGN KEY(map_id) REFERENCES maps(id));
              CREATE TABLE IF NOT EXISTS versions(map_id TEXT NOT NULL,revision INTEGER NOT NULL,meta TEXT NOT NULL,png BLOB NOT NULL,pixels BLOB NOT NULL,PRIMARY KEY(map_id,revision),FOREIGN KEY(map_id) REFERENCES maps(id));
              CREATE TABLE IF NOT EXISTS waypoints(id TEXT PRIMARY KEY,map_id TEXT NOT NULL,name TEXT NOT NULL,x REAL NOT NULL,y REAL NOT NULL,yaw REAL,kind TEXT NOT NULL,archived INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(map_id) REFERENCES maps(id));
              CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,map_id TEXT NOT NULL,name TEXT NOT NULL,points TEXT NOT NULL,loops INTEGER NOT NULL,map_revision INTEGER NOT NULL,archived INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(map_id) REFERENCES maps(id));
              CREATE TABLE IF NOT EXISTS task_step_options(task_id TEXT NOT NULL,step_index INTEGER NOT NULL,wait_s REAL NOT NULL DEFAULT 0,require_continue INTEGER NOT NULL DEFAULT 0,waypoint_id TEXT NOT NULL,PRIMARY KEY(task_id,step_index),FOREIGN KEY(task_id) REFERENCES tasks(id));
            ''')
            columns={r[1] for r in db.execute('PRAGMA table_info(task_step_options)')}
            if 'waypoint_id' not in columns:
                db.execute('ALTER TABLE task_step_options ADD COLUMN waypoint_id TEXT')
                for row in db.execute('SELECT o.task_id,o.step_index,t.points FROM task_step_options o JOIN tasks t ON t.id=o.task_id').fetchall():
                    ids=json.loads(row['points'])
                    if 0<=row['step_index']<len(ids):db.execute('UPDATE task_step_options SET waypoint_id=? WHERE task_id=? AND step_index=?',(ids[row['step_index']],row['task_id'],row['step_index']))
            db.commit();self.initialized=True
        try:
            with db:yield db
        finally:db.close()

    def _map(self,db,identity,revision=None):
        if not isinstance(identity,str) or not re.fullmatch('[a-f0-9]{32}',identity):raise ValueError('地图ID无效')
        row=db.execute('SELECT * FROM maps WHERE id=?',(identity,)).fetchone()
        if not row:raise ValueError('地图不存在')
        revision=row['revision'] if revision is None else int(revision)
        version=db.execute('SELECT * FROM versions WHERE map_id=? AND revision=?',(identity,revision)).fetchone()
        if not version:raise ValueError('地图版本不存在')
        meta=json.loads(version['meta']);meta.update(id=identity,name=row['name'],revision=revision,latest_revision=row['revision'],
            version=hashlib.sha256(version['png']).hexdigest(),image_url='/api/v1/maps/'+identity+'/image?revision='+str(revision))
        meta['archived']=db.execute('SELECT 1 FROM map_archives WHERE map_id=?',(identity,)).fetchone() is not None
        paths=self.artifact_paths(identity,revision)
        if paths is not None:meta['files']=dict(paths,available=all(Path(paths[k]).is_file() for k in ('pgm','png','yaml')))
        return meta,version

    def _active_map(self,db,identity,revision=None):
        meta,row=self._map(db,identity,revision)
        if meta['archived']:raise ValueError('地图已移入回收站，请先恢复')
        return meta,row

    def _unique_name(self,db,name,kind,identity=None,map_id=None):
        if kind=='map':rows=db.execute('SELECT id,name FROM maps WHERE id NOT IN (SELECT map_id FROM map_archives)')
        else:rows=db.execute('SELECT id,name FROM tasks WHERE map_id=? AND archived=0',(map_id,))
        key=name_key(name)
        if any(row['id']!=identity and name_key(row['name'])==key for row in rows):raise MapConflict(('地图' if kind=='map' else '本地图的任务')+'名称已存在，请使用其他名称')

    def list(self,archived=False):
        with self.lock,self.db() as db:
            return [self._map(db,row['id'])[0] for row in db.execute('SELECT id FROM maps WHERE EXISTS (SELECT 1 FROM map_archives WHERE map_id=maps.id)=? ORDER BY updated DESC LIMIT 100',(int(archived),))]

    def get(self,identity,revision=None):
        with self.lock,self.db() as db:return self._active_map(db,identity,revision)[0]

    def image(self,identity,revision=None):
        with self.lock,self.db() as db:return bytes(self._active_map(db,identity,revision)[1]['png'])

    def save_snapshot(self,name,meta,png,request_id=None):
        name=name_text(name)
        if not isinstance(meta,dict) or meta.get('frame_id')!='map':raise ValueError('没有可保存的map坐标地图')
        width,height,pixels=read_gray_png(png)
        if (width,height)!=(meta['width'],meta['height']):raise ValueError('地图图像与元数据不一致')
        if request_id is not None and (not isinstance(request_id,str) or not re.fullmatch('[a-zA-Z0-9_-]{8,80}',request_id)):raise ValueError('保存请求ID无效')
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if request_id:
                prior=db.execute('SELECT id FROM maps WHERE request_id=?',(request_id,)).fetchone()
                if prior:
                    meta,row=self._map(db,prior['id']);self._publish_artifacts(meta,row);return self._map(db,prior['id'])[0]
            self._unique_name(db,name,'map')
            if db.execute('SELECT count(*) FROM maps WHERE id NOT IN (SELECT map_id FROM map_archives)').fetchone()[0]>=100:raise ValueError('地图数量已达到100张上限')
            identity=uuid.uuid4().hex;now=time.time();saved=dict(meta,source_version=meta['version'],saved_at_s=now)
            saved.pop('files',None)
            saved.pop('archived',None)
            db.execute('INSERT INTO maps VALUES(?,?,?,?,?,?)',(identity,name,1,now,now,request_id))
            db.execute('INSERT INTO versions VALUES(?,?,?,?,?)',(identity,1,json.dumps(saved),png,zlib.compress(pixels)))
            result,row=self._map(db,identity);self._publish_artifacts(result,row)
            return self._map(db,identity)[0]

    def rename(self,identity,name):
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE');meta,_=self._active_map(db,identity)
            if name_key(name)!=name_key(meta['name']):self._unique_name(db,name,'map',identity)
            db.execute('UPDATE maps SET name=?,updated=? WHERE id=?',(name_text(name),time.time(),identity))
            return self._map(db,identity)[0]

    def archive_map(self,identity,revision):
        if type(revision) is not int or revision<1:raise ValueError('删除地图需要有效版本号')
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE');meta,_=self._map(db,identity)
            if revision!=meta['revision']:raise MapConflict('地图已更新，请刷新后再删除')
            db.execute('INSERT OR IGNORE INTO map_archives VALUES(?,?)',(identity,time.time()))
            return {'id':identity,'archived':True,'recoverable':True}

    def restore_map(self,identity,name=None):
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE');meta,_=self._map(db,identity);name=name_text(name if name is not None else meta['name'])
            self._unique_name(db,name,'map',identity)
            db.execute('UPDATE maps SET name=?,updated=? WHERE id=?',(name,time.time(),identity));db.execute('DELETE FROM map_archives WHERE map_id=?',(identity,))
            return self._map(db,identity)[0]

    def edit(self,identity,expected_revision,strokes):
        if type(expected_revision) is not int or not isinstance(strokes,list) or not 1<=len(strokes)<=100:raise ValueError('编辑请求或版本无效；一次最多100笔')
        with self.lock,self.db() as db:
            meta,row=self._active_map(db,identity)
            if meta['revision']!=expected_revision:raise MapConflict('地图已更新，请重新打开后编辑')
            if expected_revision>=100:raise ValueError('地图版本已达到100版上限，请另存副本')
            pixels=bytearray(zlib.decompress(row['pixels']));w,h=meta['width'],meta['height'];r=meta['resolution_m'];o=meta['origin']
            for stroke in strokes:
                x,y=numeric(stroke['x_m'])-o['x_m'],numeric(stroke['y_m'])-o['y_m'];radius=numeric(stroke['radius_m'])
                if not .01<=radius<=1:raise ValueError('画笔半径需为0.01～1米')
                colors={'occupied':0,'free':255,'unknown':205}
                if stroke.get('kind') not in colors:raise ValueError('未知画笔类型')
                a=o['yaw_rad'];u=(math.cos(a)*x+math.sin(a)*y)/r;v=(-math.sin(a)*x+math.cos(a)*y)/r
                if not 0<=u<w or not 0<=v<h:raise ValueError('画笔中心超出地图范围')
                distance=radius/r
                for iy in range(max(0,math.floor(v-distance)),min(h,math.ceil(v+distance)+1)):
                    for ix in range(max(0,math.floor(u-distance)),min(w,math.ceil(u+distance)+1)):
                        if math.hypot(ix+.5-u,iy+.5-v)<=distance:pixels[(h-1-iy)*w+ix]=colors[stroke['kind']]
            revision=expected_revision+1;meta.update(edited=True,edited_at_s=time.time())
            for key in ('id','name','revision','latest_revision','image_url','files'):meta.pop(key,None)
            db.execute('INSERT INTO versions VALUES(?,?,?,?,?)',(identity,revision,json.dumps(meta),gray_png(w,h,pixels),zlib.compress(pixels)))
            db.execute('UPDATE maps SET revision=?,updated=? WHERE id=?',(revision,time.time(),identity))
            result,row=self._map(db,identity);self._publish_artifacts(result,row)
            return self._map(db,identity)[0]

    def waypoints(self,identity):
        with self.lock,self.db() as db:
            self._active_map(db,identity)
            return [self._point_value(row) for row in db.execute('SELECT * FROM waypoints WHERE map_id=? AND archived=0 ORDER BY rowid',(identity,))]

    @staticmethod
    def _point_value(row):
        value=dict(row)
        value['edit_token']=hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        return value

    def save_waypoint(self,value):
        identity=value['map_id'];x,y=numeric(value['x_m']),numeric(value['y_m']);angle=value.get('yaw_rad')
        if angle is not None:angle=numeric(angle)
        if angle is not None and not -math.pi<=angle<=math.pi:raise ValueError('朝向需在-π～π之间')
        kind=value.get('kind','navigation')
        if kind not in ('navigation','station','charge'):raise ValueError('点位类型无效')
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            meta,_=self._active_map(db,identity)
            if value.get('map_revision')!=meta['revision']:raise MapConflict('地图已更新，请刷新点位编辑器')
            o=meta['origin'];dx,dy=x-o['x_m'],y-o['y_m'];a=o['yaw_rad'];u=(math.cos(a)*dx+math.sin(a)*dy)/meta['resolution_m'];v=(-math.sin(a)*dx+math.cos(a)*dy)/meta['resolution_m']
            if not 0<=u<meta['width'] or not 0<=v<meta['height']:raise ValueError('点位超出地图范围')
            point_id=value.get('id') or uuid.uuid4().hex
            if not isinstance(point_id,str) or not re.fullmatch('[a-f0-9]{32}',point_id):raise ValueError('点位ID无效')
            prior=db.execute('SELECT * FROM waypoints WHERE id=?',(point_id,)).fetchone()
            if prior and prior['map_id']!=identity:raise ValueError('不能将其他地图的点位移入当前地图')
            if prior and prior['archived']:raise MapConflict('此点位已被移除，请刷新点位库；不会自动恢复旧点位')
            automatic=value.get('auto_name',False)
            if not isinstance(automatic,bool):raise ValueError('auto_name 必须为布尔值')
            names=[dict(row) for row in db.execute('SELECT id,name FROM waypoints WHERE map_id=? AND archived=0',(identity,))]
            if automatic:
                if prior:name=prior['name']
                else:
                    occupied={name_key(row['name']) for row in names};number=1
                    while name_key('任务点 '+str(number)) in occupied:number+=1
                    name='任务点 '+str(number)
            else:name=name_text(value['name'])
            same=prior and all(prior[k]==v for k,v in {'name':name,'x':x,'y':y,'yaw':angle,'kind':kind}.items())
            if prior and not same:
                if value.get('create_only'):raise MapConflict('点位已存在，请刷新后编辑')
                if value.get('expected_edit_token')!=self._point_value(prior)['edit_token']:raise MapConflict('点位已被其他客户端修改，或页面版本过旧；请刷新点位库后重新编辑')
            # Keep legacy duplicate names editable without rewriting IDs or task references.
            if not prior or name!=prior['name']:
                if any(row['id']!=point_id and name_key(row['name'])==name_key(name) for row in names):raise MapConflict('本地图的点位名称已存在，请使用其他名称')
            if not prior and db.execute('SELECT count(*) FROM waypoints WHERE map_id=? AND archived=0',(identity,)).fetchone()[0]>=200:raise ValueError('一张地图最多200个点位')
            db.execute('INSERT INTO waypoints VALUES(?,?,?,?,?,?,?,0) ON CONFLICT(id) DO UPDATE SET name=excluded.name,x=excluded.x,y=excluded.y,yaw=excluded.yaw,kind=excluded.kind,archived=0',
                       (point_id,identity,name,x,y,angle,kind))
            return self._point_value(db.execute('SELECT * FROM waypoints WHERE id=?',(point_id,)).fetchone())

    def archive_waypoint(self,identity,point_id):
        with self.lock,self.db() as db:
            self._map(db,identity);db.execute('UPDATE waypoints SET archived=1 WHERE id=? AND map_id=?',(point_id,identity))

    def tasks(self,identity,archived=False):
        with self.lock,self.db() as db:
            meta,_=self._active_map(db,identity);result=[]
            valid={r['id'] for r in db.execute('SELECT id FROM waypoints WHERE map_id=? AND archived=0',(identity,))}
            for row in db.execute('SELECT * FROM tasks WHERE map_id=? AND archived=? ORDER BY rowid',(identity,int(archived))):
                task=dict(row);task['waypoint_ids']=json.loads(task.pop('points'))
                options={r['step_index']:r for r in db.execute('SELECT * FROM task_step_options WHERE task_id=?',(task['id'],)) if 0<=r['step_index']<len(task['waypoint_ids']) and r['waypoint_id']==task['waypoint_ids'][r['step_index']]}
                task['steps']=normalize_steps(task['waypoint_ids'],[{'waypoint_id':identity,'wait_s':options[i]['wait_s'] if i in options else 0,'require_continue':bool(options[i]['require_continue']) if i in options else False} for i,identity in enumerate(task['waypoint_ids'])])
                missing=not set(task['waypoint_ids'])<=valid
                if task['map_revision']!=meta['revision']:
                    # Waypoints belong to the map frame. A brush edit changes cells,
                    # so a task can use the new revision if its geometry is identical.
                    previous=db.execute('SELECT meta FROM versions WHERE map_id=? AND revision=?',
                                        (identity,task['map_revision'])).fetchone()
                    if previous is not None:
                        earlier=json.loads(previous['meta'])
                        geometry=('frame_id','origin','resolution_m','width','height')
                        if all(key in earlier and earlier[key]==meta[key] for key in geometry):
                            task['map_revision']=meta['revision']
                task['needs_review']=missing or task['map_revision']!=meta['revision']
                task['review_reason']='missing_waypoints' if missing else 'map_geometry' if task['needs_review'] else None
                task['execution_enabled']=False
                result.append(task)
            return result

    def save_task(self,value):
        points=value['waypoint_ids'];loops=value.get('loops',1)
        if not isinstance(points,list) or not 1<=len(points)<=20 or not all(isinstance(p,str) for p in points):raise ValueError('任务需包含1～20个点位')
        if type(loops) is not int or not 0<=loops<=20:raise ValueError('循环次数需为0～20的整数')
        steps=normalize_steps(points,value.get('steps'))
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE');meta,_=self._active_map(db,value['map_id'])
            if value.get('map_revision')!=meta['revision']:raise MapConflict('地图已更新，请刷新任务编辑器')
            valid={r['id'] for r in db.execute('SELECT id FROM waypoints WHERE map_id=? AND archived=0',(value['map_id'],))}
            if not set(points)<=valid:raise ValueError('任务包含其他地图或已移除的点位')
            task_id=value.get('id') or uuid.uuid4().hex
            if not isinstance(task_id,str) or not re.fullmatch('[a-f0-9]{32}',task_id):raise ValueError('任务ID无效')
            prior=db.execute('SELECT map_id,name,archived,points FROM tasks WHERE id=?',(task_id,)).fetchone()
            if prior and prior['map_id']!=value['map_id']:raise ValueError('任务地图不匹配')
            if prior and prior['archived']:raise ValueError('任务已移入回收站，请先恢复')
            if prior and 'steps' not in value:
                previous=json.loads(prior['points']);stored={r['step_index']:r for r in db.execute('SELECT * FROM task_step_options WHERE task_id=?',(task_id,))}
                if previous==points:
                    steps=normalize_steps(points,[{'waypoint_id':identity,'wait_s':stored[i]['wait_s'] if i in stored and stored[i]['waypoint_id']==identity else 0,'require_continue':bool(stored[i]['require_continue']) if i in stored and stored[i]['waypoint_id']==identity else False} for i,identity in enumerate(points)])
                elif any(r['wait_s'] or r['require_continue'] for r in stored.values()):
                    raise MapConflict('此任务含到点等待规则，请刷新新版网页后再调整步骤')
            if not prior or name_key(prior['name'])!=name_key(value['name']):self._unique_name(db,value['name'],'task',task_id,value['map_id'])
            db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,0) ON CONFLICT(id) DO UPDATE SET name=excluded.name,points=excluded.points,loops=excluded.loops,map_revision=excluded.map_revision',
                       (task_id,value['map_id'],name_text(value['name']),json.dumps(points),loops,meta['revision']))
            db.execute('DELETE FROM task_step_options WHERE task_id=?',(task_id,))
            db.executemany('INSERT INTO task_step_options VALUES(?,?,?,?,?)',[(task_id,i,step['wait_s'],int(step['require_continue']),step['waypoint_id']) for i,step in enumerate(steps)])
            return task_id

    def archive_task(self,identity,task_id):
        with self.lock,self.db() as db:
            self._active_map(db,identity)
            if not db.execute('SELECT 1 FROM tasks WHERE id=? AND map_id=?',(task_id,identity)).fetchone():raise ValueError('任务不存在或地图不匹配')
            db.execute('UPDATE tasks SET archived=1 WHERE id=? AND map_id=?',(task_id,identity))
            return {'id':task_id,'archived':True,'recoverable':True}

    def restore_task(self,identity,task_id,name=None):
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE');self._active_map(db,identity)
            row=db.execute('SELECT name FROM tasks WHERE id=? AND map_id=?',(task_id,identity)).fetchone()
            if not row:raise ValueError('任务不存在或地图不匹配')
            name=name_text(name if name is not None else row['name']);self._unique_name(db,name,'task',task_id,identity)
            db.execute('UPDATE tasks SET archived=0,name=? WHERE id=? AND map_id=?',(name,task_id,identity));return {'id':task_id,'restored':True}

    def export(self,identity):
        with self.lock,self.db() as db:
            meta,row=self._active_map(db,identity);image=bytes(row['png'])
        o=meta['origin'];yaml='image: map.png\nresolution: '+str(meta['resolution_m'])+'\norigin: '+json.dumps([o['x_m'],o['y_m'],o['yaw_rad']])+'\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n'
        output=BytesIO()
        with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('map.png',image);bundle.writestr('map.yaml',yaml)
            bundle.writestr('workspace.json',json.dumps({'map':meta,'waypoints':self.waypoints(identity),'tasks':self.tasks(identity)},ensure_ascii=False,indent=2))
        return output.getvalue()


class MapWorkspaceAPI:
    def __init__(self,store,navigation):
        from .mapping_capture import MappingCaptures
        self.store,self.navigation=store,navigation
        self.captures=MappingCaptures(store.folder/'mapping_captures')

    def capture_current(self):
        meta=self.navigation.snapshot().get('map')
        if not meta:raise ValueError('尚未收到可保留的真实建图结果')
        return self.captures.capture(meta,self.navigation.image(meta['version']))

    def read(self,path,query):
        if path=='/api/v1/mapping/captures/latest':return 200,{'capture':self.captures.latest()}
        capture=re.fullmatch(r'/api/v1/mapping/captures/([a-f0-9]{32})/image',path)
        if capture:return 200,self.captures.read(capture.group(1))[1],'image/png'
        if path=='/api/v1/maps':return 200,{'maps':self.store.list()}
        if path=='/api/v1/maps/archived':return 200,{'maps':self.store.list(archived=True)}
        if path=='/api/v1/navigation/pointcloud':return 200,self.navigation.pointcloud()
        if path=='/api/v1/mapping/status':
            nav=self.navigation.snapshot()
            return 200,{'running':bool(nav.get('mapping',{}).get('running')),'data_ready':nav['data_ready'],
                        'reasons':nav['reasons'],'managed_start':False}
        match=re.fullmatch(r'/api/v1/maps/([a-f0-9]{32})(?:/(image|export|waypoints|tasks))?',path)
        if not match:return None
        identity,resource=match.groups();revision=query.get('revision',[None])[0]
        if resource=='image':return 200,self.store.image(identity,revision),'image/png'
        if resource=='export':return 200,self.store.export(identity),'application/zip'
        if resource=='waypoints':return 200,{'waypoints':self.store.waypoints(identity)}
        if resource=='tasks':return 200,{'tasks':self.store.tasks(identity,archived=query.get('archived',['0'])[0]=='1')}
        return 200,{'map':self.store.get(identity,revision)}

    def write(self,path,value):
        if path=='/api/v1/mapping/capture':return 200,{'capture':self.capture_current()}
        match=re.fullmatch(r'/api/v1/maps/([a-f0-9]{32})/(archive|restore)',path)
        if match:
            identity,operation=match.groups()
            return (200,self.store.archive_map(identity,value.get('expected_revision'))) if operation=='archive' else (200,{'map':self.store.restore_map(identity,value.get('name'))})
        match=re.fullmatch(r'/api/v1/tasks/([a-f0-9]{32})/(archive|restore)',path)
        if match:
            task_id,operation=match.groups()
            return (200,self.store.archive_task(value['map_id'],task_id)) if operation=='archive' else (200,self.store.restore_task(value['map_id'],task_id,value.get('name')))
        if path=='/api/v1/maps':
            if value.get('source_capture_id'):
                if value.get('source_map_id'):raise ValueError('保存来源只能选择一种')
                capture,image=self.captures.read(value['source_capture_id']);meta=capture['map']
            elif value.get('source_map_id'):
                meta=self.store.get(value['source_map_id']);image=self.store.image(value['source_map_id'],meta['revision'])
            else:
                meta=self.navigation.snapshot().get('map')
                if not meta:raise ValueError('尚未收到可保存的真实地图')
                image=self.navigation.image(meta['version'])
            if value.get('source_version')!=meta['version']:raise MapConflict('地图已更新，请刷新后重新保存')
            saved=self.store.save_snapshot(value.get('name'),meta,image,value.get('request_id'))
            if value.get('source_capture_id'):
                try:self.captures.mark_saved(value['source_capture_id'],saved['id'])
                except OSError:return 200,{'map':saved,'warning':'地图已保存，但待命名快照状态未更新'}
            return 200,{'map':saved}
        match=re.fullmatch(r'/api/v1/maps/([a-f0-9]{32})/(edits|rename)',path)
        if match:
            identity,operation=match.groups()
            result=self.store.edit(identity,value.get('expected_revision'),value.get('strokes')) if operation=='edits' else self.store.rename(identity,value.get('name'))
            return 200,{'map':result}
        if path=='/api/v1/waypoints':return 200,{'waypoint':self.store.save_waypoint(value)}
        if path=='/api/v1/tasks':return 200,{'task_id':self.store.save_task(value),'execution_enabled':False}
        match=re.fullmatch(r'/api/v1/waypoints/([a-f0-9]{32})/archive',path)
        if match:self.store.archive_waypoint(value['map_id'],match.group(1));return 200,{'archived':True}
        return 404,{'error':'地图管理接口不存在'}
