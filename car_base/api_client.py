"""Small stdlib HTTP client. Never retries motion or reconnects an old lease."""
import http.cookiejar
import json
import time
import urllib.error
import urllib.parse
import urllib.request


class ApiError(RuntimeError):
    def __init__(self,status,message):
        super().__init__(message);self.status=status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class CarClient:
    def __init__(self,url,timeout=1.5):
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
            raise ValueError('url must be an HTTP(S) server origin without credentials or a path')
        self.url=url.rstrip('/');self.timeout=timeout;self.csrf=None;self.lease=None;self.token=None
        self.http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(self,path,body=None):
        if not path.startswith('/api/v1/') or '..' in path:raise ValueError('expected a v1 API path')
        headers={};data=None
        if body is not None:
            headers['Content-Type']='application/json'
            data=json.dumps({'csrf':self.csrf,**body},allow_nan=False).encode()
        try:
            with self.http.open(urllib.request.Request(self.url+path,data=data,headers=headers),timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            try:message=json.load(error).get('error',str(error.code))
            except (ValueError,AttributeError):message=str(error.code)
            raise ApiError(error.code,message) from None

    def login(self,username,password):
        value=self.request('/api/v1/login',{'username':username,'password':password})
        self.csrf=value['csrf'];return value['metadata']

    def status(self,since=0):return self.request('/api/v1/status?since='+str(int(since)))
    def health(self):return self.request('/api/v1/health')
    def capabilities(self):return self.request('/api/v1/capabilities')

    def diagnostics(self):
        return self.request('/api/v1/diagnostics/status')

    def ultrasonic(self):
        return self.request('/api/v1/ultrasonic')

    def navigation_log(self):
        return self.request('/api/v1/navigation/log')

    def acquire(self,**options):
        if self.lease:raise ValueError('release the existing lease first')
        value=self.request('/api/v1/control/acquire',options)
        if not value.get('waiting'):self.lease,self.token=value['lease'],value['token']
        return value

    def command(self,action,linear_mps,angular_radps,linear_accel_mps2,angular_accel_radps2):
        if not self.lease or not self.token:raise ValueError('no active command lease')
        token,self.token=self.token,None
        value=self.request('/api/v1/control/command',{'lease':self.lease,'token':token,'action':action,
            'linear_mps':linear_mps,'angular_radps':angular_radps,
            'linear_accel_mps2':linear_accel_mps2,'angular_accel_radps2':angular_accel_radps2})
        self.token=value['token'];return value

    def release(self):
        lease,self.lease=self.lease,None;self.token=None
        if lease:return self.request('/api/v1/control/release',{'lease':lease})
        return {}

    def stop(self):
        self.lease=self.token=None
        return self.request('/api/v1/control/stop',{})

    def jog(self,action,seconds,**profile):
        if not .2<=seconds<=10:raise ValueError('seconds must be within 0.2..10')
        if self.acquire(duration_s=seconds).get('waiting'):raise ApiError(409,'底盘尚未停稳，请重新检查后操作')
        end=time.monotonic()+seconds
        try:
            while time.monotonic()<end:
                start=time.monotonic();self.command(action,**profile)
                time.sleep(max(0,min(end-time.monotonic(),.07-(time.monotonic()-start))))
        finally:
            self.release()

    def close(self):
        try:self.release()
        finally:
            if self.csrf:
                try:self.request('/api/v1/logout',{})
                finally:self.csrf=None
