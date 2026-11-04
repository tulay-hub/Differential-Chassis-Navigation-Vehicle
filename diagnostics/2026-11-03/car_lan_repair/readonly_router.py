"""Authorized read-only Tenda session. Password/key/cookies remain in RAM."""
import base64
import getpass
import hashlib
import html
from html.parser import HTMLParser
import http.cookiejar
import json
import os
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives.ciphers import Cipher,algorithms,modes
from cryptography.hazmat.primitives.padding import PKCS7

ROOT=Path(__file__).resolve().parent
ORIGIN='http://10.10.24.67'
IV=b'EU5H62G9ICGRNI43'
SECRET=re.compile(r'pass|pwd|psk|secret|token|cookie|key|stok|sign|auth',re.I)
FORBIDDEN=re.compile(r'set|save|reboot|reset|restore|upgrade|exit|logout|clear|delete|remove',re.I)

class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self,origin=ORIGIN):self.origin=urllib.parse.urlsplit(origin)
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        target=urllib.parse.urlsplit(newurl)
        if (target.scheme,target.netloc)!=(self.origin.scheme,self.origin.netloc):
            raise RuntimeError('Blocked cross-origin redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

class Metadata(HTMLParser):
    def __init__(self):super().__init__();self.scripts=[];self.inputs=[]
    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        if tag=='script' and values.get('src'):self.scripts.append(values['src'])
        if tag=='input':self.inputs.append({k:values[k] for k in ('id','type','name') if k in values})

def redact(value):
    if isinstance(value,dict):return {key:('[REDACTED_SECRET]' if SECRET.search(key) else redact(item)) for key,item in value.items()}
    if isinstance(value,list):return [redact(item) for item in value]
    return value

def private_write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(path.parent,0o700)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'wb') as stream:stream.write(data)
    os.chmod(path,0o600)

class Reader:
    def __init__(self,origin=ORIGIN):
        if origin not in ('http://10.10.24.50','http://10.10.24.67','http://10.10.24.127','http://192.168.0.1','http://192.168.30.1'):raise ValueError('Unauthorized router address')
        self.origin=origin
        self.cookies=http.cookiejar.CookieJar()
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(self.cookies),SameOriginRedirect(origin))
        self.key=None

    def request(self,path,body=None):
        parsed=urllib.parse.urlsplit(path)
        if not path.startswith('/') or path.startswith('//') or parsed.scheme or parsed.netloc or '..' in parsed.path:
            raise ValueError('Only paths on the authorized router are allowed')
        if body is not None and path!='/login/Auth':raise ValueError('Only normal login POST is allowed')
        if body is None and parsed.path.startswith('/goform/'):
            tail=parsed.path.rsplit('/',1)[-1]
            known_reads={'stokCfg','WifiExtraGet','AdvGetLanIp'}
            if FORBIDDEN.search(tail) or not (tail.lower().startswith('get') or tail in known_reads or 'download' in tail.lower()):
                raise ValueError('Not an allowlisted read/download endpoint')
        elif body is None and not parsed.path.endswith(('.html','.js','.css','.cfg')):
            raise ValueError('Not a static page or known read API')
        headers={'Referer':self.origin+('/login.html' if self.key is None else '/main.html'),'Origin':self.origin,
                 'User-Agent':'Mozilla/5.0','X-Requested-With':'XMLHttpRequest'}
        if body is not None:headers['Content-Type']='application/x-www-form-urlencoded'
        with self.opener.open(urllib.request.Request(self.origin+path,data=body,headers=headers),timeout=8) as reply:
            return reply.read(),reply.url,dict(reply.headers)

    def decode(self,data):
        text=data.decode('utf-8').strip()
        try:return json.loads(text)
        except ValueError:pass
        if self.key is None:raise ValueError('No session key for encrypted response')
        decryptor=Cipher(algorithms.AES(self.key),modes.CBC(IV)).decryptor()
        padded=decryptor.update(base64.b64decode(text))+decryptor.finalize()
        unpadder=PKCS7(128).unpadder();plain=unpadder.update(padded)+unpadder.finalize()
        return json.loads(plain.decode('utf-8'))

    def login(self,password,emit=True):
        page,_,_=self.request('/login.html')
        match=re.search(r'<input[^>]*id="username"[^>]*value="([^"]*)"',page.decode())
        if not match:raise RuntimeError('Normal username field not found')
        info,_,_=self.request('/goform/getLoginInfo')
        info=self.decode(info)
        if str(info.get('isLocked'))=='1' or str(info.get('isLimit'))=='1':raise RuntimeError('Router login is locked or at session limit')
        payload=urllib.parse.urlencode({'username':html.unescape(match[1]),'password':hashlib.md5(password.encode()).hexdigest()}).encode()
        body,_,_=self.request('/login/Auth',payload)
        if body.strip() in (b'1',b'2',b'3',b'4'):raise RuntimeError('Login rejected; no automatic retry')
        key,_,_=self.request('/goform/stokCfg');self.key=json.loads(key)['sign'].encode('utf-8')
        page,url,_=self.request('/main.html')
        if '/login' in url:raise RuntimeError('Normal authenticated session not established')
        metadata=Metadata();metadata.feed(page.decode('utf-8','replace'))
        private_write(ROOT/'private'/'authenticated_main.html',page)
        if emit:print(json.dumps({'authenticated':True,'page':url,'scripts':metadata.scripts,'inputs':metadata.inputs},ensure_ascii=False),flush=True)

    def command(self,command):
        kind,path=command['kind'],command['path']
        data,url,headers=self.request(path)
        if kind=='json':
            value=self.decode(data);name=command.get('name','read_result')
            if not re.fullmatch('[a-zA-Z0-9_-]+',name):raise ValueError('Invalid record name')
            private_write(ROOT/'private'/(name+'.json'),json.dumps(redact(value),ensure_ascii=False,indent=2).encode())
            print(json.dumps({'path':path,'data':redact(value)},ensure_ascii=False),flush=True)
        elif kind=='asset':
            relative=urllib.parse.urlsplit(path).path.lstrip('/')
            target=ROOT/'public_ui'/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            metadata=Metadata()
            if relative.endswith('.html'):metadata.feed(data.decode('utf-8','replace'))
            print(json.dumps({'path':path,'bytes':len(data),'saved':str(target),'scripts':metadata.scripts,'inputs':metadata.inputs},ensure_ascii=False),flush=True)
        elif kind=='backup':
            target=ROOT/'private'/'router_configuration_before.cfg';private_write(target,data)
            print(json.dumps({'backup':str(target),'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()},ensure_ascii=False),flush=True)
        else:raise ValueError('Unknown read command')

def main():
    reader=Reader();password=getpass.getpass('Router administrator password (not logged): ')
    reader.login(password);password=None
    while True:
        try:line=input('router-read> ')
        except EOFError:break
        if line.strip()=='quit':break
        try:reader.command(json.loads(line))
        except Exception as error:print(json.dumps({'error_type':type(error).__name__,'error':str(error)[:160]},ensure_ascii=False),flush=True)

if __name__=='__main__':main()
