"""File-based Nav2 velocity authorization shared by gateway, web and ROS bridge."""
from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import tempfile
import time

DEFAULT_DIRECTORY=Path('/run/h7-web-gateway')
MAX_LEASE_S=.6


class MotionInterlock:
    def __init__(self,directory=DEFAULT_DIRECTORY):
        self.directory=Path(directory);self.state_path=self.directory/'velocity_authority.json'

    @contextmanager
    def locked(self):
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o750)
        fd=os.open(self.directory/'authority.lock',os.O_CREAT|os.O_RDWR,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX);yield
        finally:
            fcntl.flock(fd,fcntl.LOCK_UN);os.close(fd)

    def read(self):
        try:
            stat=self.state_path.lstat()
            if self.state_path.is_symlink() or stat.st_size>4096:raise ValueError('invalid file')
            value=json.loads(self.state_path.read_text(),parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite')))
            if value.get('schema')!=1 or type(value.get('epoch')) is not int or value['epoch']<0:raise ValueError('invalid')
            if value.get('mode') not in ('stopped','pending','nav'):raise ValueError('invalid mode')
            return value
        except FileNotFoundError:return {'mode':'legacy','epoch':0}
        except (OSError,ValueError,TypeError,AttributeError):return {'mode':'invalid','epoch':None}

    def _write(self,value):
        data=json.dumps(value,ensure_ascii=False,allow_nan=False).encode();tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory,prefix='.authority-',delete=False) as f:
                tmp=Path(f.name);f.write(data);f.flush();os.fsync(f.fileno())
            os.chmod(tmp,0o600);os.replace(tmp,self.state_path)
        finally:
            if tmp is not None:tmp.unlink(missing_ok=True)

    def stop(self,reason='停止请求'):
        with self.locked():
            previous=self.read();epoch=previous.get('epoch')
            if type(epoch) is not int:raise RuntimeError('导航控制互锁状态损坏')
            value={'schema':1,'mode':'stopped','epoch':epoch+1,'reason':str(reason)[:200]}
            self._write(value);return value

    def arm(self,expected_epoch,task_id,now=None):
        now=time.monotonic() if now is None else now
        if type(expected_epoch) is not int or not isinstance(task_id,str) or not task_id.startswith('job-'):
            raise ValueError('导航控制授权参数无效')
        with self.locked():
            previous=self.read()
            if previous.get('epoch')!=expected_epoch or previous.get('mode') not in ('legacy','stopped'):
                raise ValueError('控制状态已改变，请重新发起目标')
            value={'schema':1,'mode':'nav','epoch':expected_epoch,'task_id':task_id,'issued_mono_s':now,'expires_mono_s':now+MAX_LEASE_S}
            self._write(value);return value

    def reserve(self,expected_epoch,task_id):
        if type(expected_epoch) is not int or not isinstance(task_id,str) or not task_id.startswith('job-'):
            raise ValueError('导航控制授权参数无效')
        with self.locked():
            previous=self.read()
            if previous.get('epoch')!=expected_epoch or previous.get('mode') not in ('legacy','stopped'):
                raise ValueError('控制状态已改变，请重新发起目标')
            value={'schema':1,'mode':'pending','epoch':expected_epoch,'task_id':task_id}
            self._write(value);return value

    def activate(self,expected_epoch,task_id,now=None):
        now=time.monotonic() if now is None else now
        with self.locked():
            value=self.read()
            if value.get('epoch')!=expected_epoch or value.get('task_id')!=task_id:return False
            if value.get('mode')=='nav':return self.allowed(now,value)
            if value.get('mode')!='pending':return False
            value.update(mode='nav',issued_mono_s=now,expires_mono_s=now+MAX_LEASE_S)
            self._write(value);return True

    def hold(self,expected_epoch,task_id,now=None):
        now=time.monotonic() if now is None else now
        with self.locked():
            value=self.read()
            if value.get('epoch')!=expected_epoch or value.get('task_id')!=task_id:return False
            if value.get('mode')=='pending':return True
            if value.get('mode')!='nav' or not self.allowed(now,value):return False
            self._write({'schema':1,'mode':'pending','epoch':expected_epoch,'task_id':task_id});return True

    def heartbeat(self,epoch,task_id,now=None):
        now=time.monotonic() if now is None else now
        with self.locked():
            value=self.read()
            if value.get('mode')!='nav' or value.get('epoch')!=epoch or value.get('task_id')!=task_id:return False
            if not self.allowed(now,value):return False
            value.update(issued_mono_s=now,expires_mono_s=now+MAX_LEASE_S);self._write(value);return True

    def allowed(self,now=None,value=None):
        now=time.monotonic() if now is None else now;value=self.read() if value is None else value
        if value.get('mode')=='legacy':return True
        if value.get('mode')!='nav':return False
        issued,expires=value.get('issued_mono_s'),value.get('expires_mono_s')
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (now,issued,expires)):return False
        return issued<=now<=expires and 0<expires-issued<=MAX_LEASE_S+1e-9
