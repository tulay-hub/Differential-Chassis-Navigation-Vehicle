"""Single-instance, same-user Unix socket endpoint for gateway requests."""
import fcntl
import json
import os
from pathlib import Path
import socket
import socketserver
import stat
import struct

from .h7_gateway_client import GatewayError


class GatewaySocket(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
    daemon_threads=True
    allow_reuse_address=False

    def __init__(self,path,dispatch):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o750)
        self.lock_fd=os.open(self.path.parent/'gateway.lock',os.O_CREAT|os.O_RDWR,0o600)
        try:
            fcntl.flock(self.lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if self.path.exists():
                st=self.path.lstat()
                if not stat.S_ISSOCK(st.st_mode) or st.st_uid!=os.getuid():raise RuntimeError('网关 socket 路径被占用')
                probe=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);probe.settimeout(.2)
                try:probe.connect(str(self.path))
                except ConnectionRefusedError:self.path.unlink()
                else:raise RuntimeError('网关已运行')
                finally:probe.close()
            self.dispatch=dispatch
            super().__init__(str(self.path),GatewayHandler)
            os.chmod(self.path,0o600);self.socket_inode=self.path.stat().st_ino
        except BaseException:
            os.close(self.lock_fd);raise

    def server_close(self):
        super().server_close()
        try:
            if self.path.lstat().st_ino==self.socket_inode:self.path.unlink()
        except FileNotFoundError:pass
        fcntl.flock(self.lock_fd,fcntl.LOCK_UN);os.close(self.lock_fd)


class GatewayHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        try:
            _,uid,_=struct.unpack('3i',self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize('3i')))
            if uid not in (0,os.getuid()):raise GatewayError('网关客户端用户不匹配','FORBIDDEN')
            line=self.rfile.readline(65537)
            if not line or len(line)>65536:raise GatewayError('网关请求长度无效')
            request=json.loads(line,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite')))
            if not isinstance(request,dict) or set(request)!={'op','value'} or not isinstance(request['op'],str) or not isinstance(request['value'],dict):
                raise GatewayError('网关请求格式无效')
            reply={'ok':True,'result':self.server.dispatch(request['op'],request['value'])}
        except GatewayError as error:reply={'ok':False,'error':str(error),'code':error.code}
        except (ValueError,TypeError,KeyError) as error:reply={'ok':False,'error':str(error),'code':'INVALID'}
        except Exception:reply={'ok':False,'error':'网关内部操作失败','code':'INTERNAL'}
        try:self.wfile.write(json.dumps(reply,ensure_ascii=False,allow_nan=False).encode()+b'\n')
        except (BrokenPipeError,ConnectionResetError,OSError):pass
