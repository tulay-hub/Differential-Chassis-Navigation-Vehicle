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
from car_base.map_store import MapStore,MapWorkspaceAPI
from car_base.navigation_data import map_resource

ROOT=Path(__file__).resolve().parents[1]
JOB='job-'+'a'*32

class Gateway:
    def __init__(self,interlock):self.interlock=interlock;self.calls=[];self.active=None;self.available=True
    def call(self,op,value=None):
        self.calls.append(op)
        if not self.available:raise GatewayUnavailable('offline')
        if op=='activity':return {'active_job':self.active,'operation_job':None,'unresolved':False}
        if op=='status':return {'mode':'IDLE','active_map':getattr(self,'active_map',None),'active_job':self.active,'readiness':{'can_send_goal':False,'reasons':['not ready']}}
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
    def test_navigation_log_history_and_continue_are_authenticated_and_owned(self):
        for path in ['/api/v1/navigation/runs','/api/v1/navigation/log','/api/v1/navigation/runs/'+JOB]:
            self.assertEqual(self.call(path)[0],401)
        csrf,cookie=self.login();other,other_cookie=self.login()
        payload={'csrf':csrf,'request_id':'continue_owner_test','control_epoch':0,'map_id':'a'*32,'map_revision':1,'pose':{'x_m':1,'y_m':2,'yaw_rad':0}}
        self.assertEqual(self.call('/api/v1/navigation/goals',payload,cookie)[0],202)
        path='/api/v1/navigation/tasks/'+JOB+'/continue'
        self.assertEqual(self.call(path,{'csrf':'wrong','wait_token':'a'*32},cookie)[0],403)
        self.assertEqual(self.call(path,{'csrf':other,'wait_token':'a'*32},other_cookie)[0],409)
        self.assertEqual(self.call(path,{'csrf':csrf,'wait_token':'a'*32},cookie)[0],200)
        for path in ['/api/v1/navigation/runs','/api/v1/navigation/log','/api/v1/navigation/runs/'+JOB]:
            self.assertEqual(self.call(path,cookie=cookie)[0],200)
        self.assertIn('run_history',self.app.gateway.calls);self.assertIn('run_detail',self.app.gateway.calls);self.assertIn('navigation_log',self.app.gateway.calls)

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

    def test_compact_status_query_does_not_transfer_duplicate_scan_points(self):
        import time
        from car_base.navigation_data import NavigationCache
        folder=Path(self.temp.name)/'navigation';folder.mkdir()
        snapshot={'schema_version':1,'generated_mono_s':time.monotonic(),'scan':{'age_s':0,'points':[[1,2]]}}
        (folder/'status.json').write_text(json.dumps(snapshot));self.app.navigation=NavigationCache(folder)
        _,cookie=self.login()
        status,value,_=self.call('/api/v1/navigation/status?scan_points=0',cookie=cookie)
        self.assertEqual(status,200);self.assertNotIn('points',value['scan']);self.assertEqual(value['scan']['point_count'],1)
        self.assertEqual(self.call('/api/v1/navigation/status',cookie=cookie)[1]['scan']['points'],[[1,2]])

    def workspace(self):
        self.app.maps=MapStore(Path(self.temp.name)/'maps');self.app.map_api=MapWorkspaceAPI(self.app.maps,self.app.navigation)
        meta,png=map_resource(20,20,.1,[0,0,0],'map',[0]*400)
        return self.app.maps.save_snapshot('地图',meta,png)

    def test_mapping_capture_is_authenticated_and_stop_captures_before_gateway(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        meta,png=map_resource(20,20,.1,[0,0,0],'map',[0]*400)
        self.app.navigation=SimpleNamespace(snapshot=lambda:{'map':meta},image=lambda version:png)
        self.app.maps=MapStore(Path(self.temp.name)/'captures_workspace')
        self.app.map_api=MapWorkspaceAPI(self.app.maps,self.app.navigation)
        self.assertEqual(self.call('/api/v1/mapping/captures/latest')[0],401)
        self.assertEqual(self.call('/api/v1/mapping/capture',{})[0],401)
        csrf,cookie=self.login()
        self.assertEqual(self.call('/api/v1/mapping/capture',{'csrf':'wrong'},cookie)[0],403)
        original=self.app.gateway.call
        def gateway(op,value=None):
            if op=='status':return {'managed_processes':{'mapping':True},'operation_job':None}
            if op=='mapping_stop':
                self.assertIsNotNone(self.app.map_api.captures.latest())
                return {'job_id':JOB,'state':'PENDING'}
            return original(op,value)
        with patch.object(self.app.gateway,'call',side_effect=gateway):
            code,value,_=self.call('/api/v1/mapping/stop',{'csrf':csrf,'request_id':'stop_capture_01'},cookie)
        self.assertEqual(code,202);self.assertIn('mapping_capture',value)
        capture=value['mapping_capture'];self.assertEqual(self.app.map_api.captures.read(capture['id'])[1],png)

    def test_map_archive_is_authenticated_recoverable_and_blocked_for_loaded_map(self):
        saved=self.workspace();path='/api/v1/maps/'+saved['id']+'/archive';csrf,cookie=self.login()
        self.assertEqual(self.call(path,{'expected_revision':1})[0],401)
        self.assertEqual(self.call(path,{'csrf':'wrong','expected_revision':1},cookie)[0],403)
        self.app.gateway.active_map={'map_id':saved['id'],'map_revision':1};self.app.invalidate_gateway_status()
        self.assertEqual(self.call(path,{'csrf':csrf,'expected_revision':1},cookie)[0],400)
        self.app.gateway.active_map=None;self.app.invalidate_gateway_status()
        self.assertEqual(self.call(path,{'csrf':csrf,'expected_revision':1},cookie)[0],200)
        self.assertEqual(self.call('/api/v1/maps',cookie=cookie)[1]['maps'],[])
        self.assertEqual(self.call('/api/v1/maps/archived',cookie=cookie)[1]['maps'][0]['id'],saved['id'])
        self.assertEqual(self.call('/api/v1/maps/'+saved['id']+'/restore',{'csrf':csrf,'name':'恢复地图'},cookie)[0],200)
        self.assertEqual(self.app.maps.get(saved['id'])['name'],'恢复地图')
        self.assertEqual(self.app.observer.observed,[])

    def test_task_delete_and_normalized_names_cannot_bypass_active_navigation(self):
        saved=self.workspace();csrf,cookie=self.login();point=self.app.maps.save_waypoint({'map_id':saved['id'],'map_revision':1,'name':'点','x_m':.5,'y_m':.5})
        value={'csrf':csrf,'map_id':saved['id'],'map_revision':1,'name':'任务','waypoint_ids':[point['id']]}
        status,result,_=self.call('/api/v1/tasks',value,cookie);self.assertEqual(status,200)
        self.assertEqual(self.call('/api/v1/tasks',{**value,'name':' 任务 '},cookie)[0],409)
        path='/api/v1/tasks/'+result['task_id']+'/archive';self.app.gateway.active=JOB;self.app.invalidate_gateway_status()
        self.assertEqual(self.call(path,{'csrf':csrf,'map_id':saved['id']},cookie)[0],400)
        self.app.gateway.active=None;self.app.invalidate_gateway_status()
        self.assertEqual(self.call(path,{'csrf':csrf,'map_id':saved['id']},cookie)[0],200)
        self.assertEqual(self.app.maps.tasks(saved['id']),[])
        self.assertEqual(self.app.maps.tasks(saved['id'],True)[0]['id'],result['task_id'])

if __name__=='__main__':unittest.main()
