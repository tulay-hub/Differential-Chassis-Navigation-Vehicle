"""Immutable mapping results awaiting a name; independent of live ROS and map DB."""
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid


class MappingCaptures:
    def __init__(self,folder):
        self.folder=Path(folder);self.lock=threading.RLock()

    def _paths(self,identity):
        if not isinstance(identity,str) or not re.fullmatch('[a-f0-9]{32}',identity):
            raise ValueError('建图快照标识无效')
        return self.folder/(identity+'.json'),self.folder/(identity+'.png')

    def capture(self,meta,png):
        from .map_store import read_gray_png,numeric
        if not isinstance(meta,dict) or meta.get('frame_id')!='map' or not re.fullmatch('[a-f0-9]{64}',str(meta.get('version',''))):
            raise ValueError('尚无可保留的真实建图结果')
        w,h,_=read_gray_png(png)
        if (w,h)!=(meta['width'],meta['height']) or numeric(meta['resolution_m'])<=0:
            raise ValueError('建图快照图像与元数据不一致')
        for key in ('x_m','y_m','yaw_rad'):numeric(meta['origin'][key])
        with self.lock:
            self.folder.mkdir(parents=True,exist_ok=True)
            if len([p for p in self.folder.glob('*.json') if not (self.folder/(p.stem+'.saved')).exists()])>=100:
                raise ValueError('待命名建图快照已达100份，请先保存或整理快照')
            identity=uuid.uuid4().hex;data={'id':identity,'captured_at_s':time.time(),'map':dict(meta),
                'png_sha256':hashlib.sha256(png).hexdigest()}
            header,image=self._paths(identity)
            with image.open('xb') as stream:stream.write(png);stream.flush();os.fsync(stream.fileno())
            image.chmod(0o600)
            with header.open('xb') as stream:stream.write(json.dumps(data,ensure_ascii=False,allow_nan=False).encode());stream.flush();os.fsync(stream.fileno())
            header.chmod(0o600)
            return self.public(data)

    @staticmethod
    def public(data):
        return {k:data[k] for k in ('id','captured_at_s','map')} | {'image_url':'/api/v1/mapping/captures/'+data['id']+'/image'}

    def read(self,identity):
        header,image=self._paths(identity)
        if header.stat().st_size>65536 or image.stat().st_size>5000000:raise ValueError('建图快照大小无效')
        data=json.loads(header.read_text());png=image.read_bytes()
        if data.get('id')!=identity or hashlib.sha256(png).hexdigest()!=data.get('png_sha256'):
            raise ValueError('建图快照校验失败，未保存')
        return data,png

    def latest(self):
        if not self.folder.exists():return None
        for path in sorted(self.folder.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
            if (self.folder/(path.stem+'.saved')).exists():continue
            try:data,_=self.read(path.stem);return self.public(data)
            except (OSError,ValueError,KeyError):continue
        return None

    def mark_saved(self,identity,map_id):
        header,_=self._paths(identity)
        if not header.is_file():raise ValueError('建图快照不存在')
        try:
            with (self.folder/(identity+'.saved')).open('x') as stream:stream.write(map_id)
        except FileExistsError:pass
