"""Bounded local JSON RPC for the separate ROS gateway process."""
import json
from pathlib import Path
import socket

DEFAULT_SOCKET=Path('/run/h7-web-gateway/gateway.sock')
MAX_MESSAGE=1_000_000


class GatewayUnavailable(RuntimeError):pass


class GatewayError(ValueError):
    def __init__(self,message,code='INVALID'):
        super().__init__(message);self.code=code


class GatewayClient:
    def __init__(self,path=DEFAULT_SOCKET,timeout=1.5):self.path=str(path);self.timeout=timeout

    def call(self,op,value=None):
        if not isinstance(op,str) or not op or len(op)>100 or not isinstance(value if value is not None else {},dict):
            raise ValueError('网关请求格式无效')
        data=json.dumps({'op':op,'value':value or {}},ensure_ascii=False,allow_nan=False).encode()+b'\n'
        if len(data)>65536:raise ValueError('网关请求过大')
        try:
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout);sock.connect(self.path);sock.sendall(data)
                with sock.makefile('rb') as stream:line=stream.readline(MAX_MESSAGE+1)
            if not line or len(line)>MAX_MESSAGE:raise ValueError('网关回复无效')
            result=json.loads(line,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite')))
            if not isinstance(result,dict) or type(result.get('ok')) is not bool:raise ValueError('网关回复格式无效')
        except (OSError,ValueError,TypeError,json.JSONDecodeError) as error:
            raise GatewayUnavailable('ROS 网关未连接或回复无效') from error
        if not result['ok']:raise GatewayError(str(result.get('error','网关请求失败')),str(result.get('code','INVALID')))
        return result.get('result',{})
