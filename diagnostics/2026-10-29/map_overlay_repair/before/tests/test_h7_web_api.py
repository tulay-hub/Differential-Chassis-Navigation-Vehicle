import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from car_base.h7_gateway_client import GatewayUnavailable
from car_base.h7_motion_interlock import MotionInterlock
from car_base.model import load_config
from car_base.web_server import WebApp,Server,password_record

ROOT=Path(__file__).resolve().parents[1]
JOB='job-'+'a'*32

class Gateway:
    def __init__(self,interlock):self.interlock=interlock;self.calls=[];self.active=None;self.available=True
    def call(self,op,value=None):
        self.calls.append(op)
        if not self.available:raise GatewayUnavailable('offline')
        if op=='activity':return {'active_job':self.active,'operation_job':None,'unresolved':False}
        if op=='status':return {'mode':'IDLE','active_map':None,'readiness':{'can_send_goal':False,'reasons':['not ready']}}
        if op=='goal':
            self.interlock.reserve(value['control_epoch'],JOB);self.active=JOB
            return {'job_id':JOB,'state':'PENDING'}
        if op=='heartbeat':return {'accepted':True}
        if op=='job':return {'job_id':JOB,'state':'EXECUTING'}
        if op=='cancel':self.active=None;return {'requested':True}
        if op=='manual_control':return {'accepted':True}
        return {'job_id':JOB,'state':'PENDING'}

class Observer:
    def __init__(self,interlock):self.interlock=interlock;self.observed=[]
    def call(self,op):self.observed.append((op,self.interlock.read()['mode']));return {'state':'DISABLED','owner':None}

class H7WebApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=WebApp(load_config(ROOT/'config/base_controller.json'),password_record('simulation-only'))
        self.app.motion_interlock=MotionInterlock(Path(self.temp.name)/'runtime')
        self.app.gateway=Gateway(self.app.motion_interlock)
        self.app.observer=Observer(self.app.motion_interlock)
        self.server=Server(('127.0.0.1',0),self.app);self.worker=threading.Thread(target=self.server.serve_forever,daemon=True);self.worker.start()
        self.addCleanup(self.cleanup_server)
    def cleanup_server(self):self.server.shutdown();self.server.server_close();self.worker.join(timeout=2)
    def call(self,path,value=None,cookie=''):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
        conn.request('GET' if value is None else 'POST',path,None if value is None else json.dumps(value),{'Cookie':cookie,'Content-Type':'application/json'})
        response=conn.getresponse();status=response.status;body=json.loads(response.read());cookie=response.getheader('Set-Cookie','').split(';')[0];conn.close()
        return status,body,cookie
    def login(self):
        status,result,cookie=self.call('/api/v1/login',{'username':'norco','password':'simulation-only'});self.assertEqual(status,200)
        return result['csrf'],cookie
    def test_authenticated_goal_and_exclusive_supervision(self):
        csrf,cookie=self.login();other,other_cookie=self.login()
        self.assertEqual(self.call('/api/v1/navigation/goals',{},cookie)[0],403)
        payload={'csrf':csrf,'request_id':'test_goal_01','control_epoch':0,'map_id':'a'*32,'map_revision':1,'pose':{'x_m':1,'y_m':2,'yaw_rad':0}}
        status,job,_=self.call('/api/v1/navigation/goals',payload,cookie);self.assertEqual(status,202);self.assertEqual(job['job_id'],JOB)
        self.assertEqual(self.app.motion_interlock.read()['mode'],'pending')
        status,_,_=self.call('/api/v1/control/acquire',{'csrf':csrf},cookie);self.assertEqual(status,400)
        self.assertEqual(self.call('/api/v1/navigation/goals/'+JOB+'/heartbeat',{'csrf':other},other_cookie)[0],400)
        self.assertEqual(self.call('/api/v1/navigation/goals/'+JOB+'/heartbeat',{'csrf':csrf},cookie)[0],200)
        status,_,_=self.call('/api/v1/control/stop',{'csrf':csrf},cookie)
        self.assertEqual(status,200);self.assertEqual(self.app.observer.observed[-1],('stop','stopped'))
        self.assertEqual(self.app.gateway.calls[-1],'cancel');self.assertFalse(self.app.motion_interlock.allowed())
    def test_offline_gateway_is_reported_without_creating_interlock(self):
        csrf,cookie=self.login();self.app.gateway.available=False
        status,body,_=self.call('/api/v1/mapping/start',{'csrf':csrf,'request_id':'mapping_req_01'},cookie)
        self.assertEqual(status,503);self.assertIn('ROS 网关未连接',body['error'])
        self.assertFalse(self.app.motion_interlock.state_path.exists())
        self.assertEqual(self.call('/api/v1/navigation/readiness',cookie=cookie)[1]['available'],False)
    def test_logout_cancels_the_session_owned_navigation(self):
        csrf,cookie=self.login()
        payload={'csrf':csrf,'request_id':'test_goal_02','control_epoch':0,'map_id':'a'*32,'map_revision':1,'pose':{'x_m':1,'y_m':2,'yaw_rad':0}}
        self.assertEqual(self.call('/api/v1/navigation/goals',payload,cookie)[0],202)
        self.assertEqual(self.call('/api/logout',{'csrf':csrf},cookie)[0],200)
        self.assertEqual(self.app.observer.observed[-1],('stop','stopped'))
        self.assertIsNone(self.app.gateway.active);self.assertFalse(self.app.motion_interlock.allowed())
    def test_no_auth_or_csrf_cannot_call_gateway(self):
        self.assertEqual(self.call('/api/v1/navigation/readiness')[0],401)
        csrf,cookie=self.login()
        self.assertEqual(self.call('/api/v1/navigation/preview',{'csrf':'bad'},cookie)[0],403)
        self.assertEqual(self.app.gateway.calls,[])

if __name__=='__main__':unittest.main()
