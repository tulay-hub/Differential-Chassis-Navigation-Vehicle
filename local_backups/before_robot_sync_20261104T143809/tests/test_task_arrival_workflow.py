"""Task waits and logs with simulated ROS, encoders and temporary databases only."""
import importlib,sys,types,unittest,time,json,math,tempfile
from pathlib import Path
from car_base import h7_gateway_runtime as local_runtime
from car_base.h7_gateway_core import JobRegistry
from car_base.map_store import MapStore
from car_base.navigation_data import map_resource
from car_base.task_steps import normalize_steps
from test_h7_localization_session import SessionCases
ROOT=Path(__file__).resolve().parents[1];ART=ROOT/'diagnostics/2026-11-03/task_arrival_workflow'
pkg=types.ModuleType('task_arrival_platform_candidate');pkg.__path__=[str(ART/'platform_candidate'),str(ROOT/'diagnostics/2026-11-03/localization_session_v1/baseline/home/norco/algorithm_ws/build/h7_web_gateway/h7_web_gateway')];sys.modules[pkg.__name__]=pkg
platform=importlib.import_module(pkg.__name__+'.h7_gateway_runtime')

class StepStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);p=Path(self.tmp.name);self.store=MapStore(p/'db',p/'maps')
        meta,png=map_resource(10,10,.1,[0,0,0],'map',[0]*100);m=self.store.save_snapshot('map',meta,png);self.map={'map_id':m['id'],'map_revision':1}
        self.point=self.store.save_waypoint({**self.map,'name':'A','x_m':.3,'y_m':.3})['id']
    def test_old_task_defaults_to_immediate_continue(self):
        self.store.save_task({**self.map,'name':'old','waypoint_ids':[self.point]})
        self.assertEqual(self.store.tasks(self.map['map_id'])[0]['steps'],[{'waypoint_id':self.point,'wait_s':0.,'require_continue':False}])
    def test_repeated_point_keeps_independent_steps_across_restart(self):
        steps=[{'waypoint_id':self.point,'wait_s':.5},{'waypoint_id':self.point,'require_continue':True}]
        identity=self.store.save_task({**self.map,'name':'repeat','waypoint_ids':[self.point,self.point],'steps':steps})
        reopened=MapStore(self.store.folder,self.store.export_directory);task=reopened.tasks(self.map['map_id'])[0]
        self.assertEqual(task['id'],identity);self.assertEqual(task['steps'][0]['wait_s'],.5);self.assertTrue(task['steps'][1]['require_continue'])
        self.store.save_task({**self.map,'id':identity,'name':'repeat','waypoint_ids':[self.point],'steps':[{'waypoint_id':self.point}]})
        self.assertEqual(len(self.store.tasks(self.map['map_id'])[0]['steps']),1)
    def test_old_editor_reorder_does_not_apply_options_to_another_point(self):
        other=self.store.save_waypoint({**self.map,'name':'B','x_m':.6,'y_m':.6})['id']
        task=self.store.save_task({**self.map,'name':'ordered','waypoint_ids':[self.point,other],'steps':[{'waypoint_id':self.point,'wait_s':5},{'waypoint_id':other,'require_continue':True}]})
        with self.store.db() as db:db.execute('UPDATE tasks SET points=? WHERE id=?',(json.dumps([other,self.point]),task))
        steps=self.store.tasks(self.map['map_id'])[0]['steps']
        self.assertEqual([s['wait_s'] for s in steps],[0.,0.]);self.assertFalse(any(s['require_continue'] for s in steps))

    def test_legacy_save_preserves_wait_rules_or_refuses_ambiguous_reorder(self):
        task=self.store.save_task({**self.map,'name':'legacy','waypoint_ids':[self.point],'steps':[{'waypoint_id':self.point,'wait_s':5,'require_continue':True}]})
        self.store.save_task({**self.map,'id':task,'name':'legacy','waypoint_ids':[self.point],'loops':2})
        row=self.store.tasks(self.map['map_id'])[0];self.assertEqual(row['steps'][0]['wait_s'],5);self.assertTrue(row['steps'][0]['require_continue'])
        with self.assertRaisesRegex(ValueError,'刷新新版'):self.store.save_task({**self.map,'id':task,'name':'legacy','waypoint_ids':[self.point,self.point]})

    def test_invalid_steps_are_rejected_without_changing_task(self):
        for step in [{'waypoint_id':'wrong'},{'waypoint_id':self.point,'wait_s':True},{'waypoint_id':self.point,'wait_s':float('nan')},{'waypoint_id':self.point,'wait_s':3601},{'waypoint_id':self.point,'require_continue':'true'}]:
            with self.subTest(step=step),self.assertRaises(ValueError):normalize_steps([self.point],[step])
        self.assertEqual(self.store.tasks(self.map['map_id']),[])

class RunRecordTests(unittest.TestCase):
    def test_events_persist_and_feedback_does_not_flood_history(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'jobs.db';jobs=JobRegistry(path);job,_=jobs.create('navigate','history_run_01',{})
            jobs.update(job['job_id'],'EXECUTING',task_name='巡检',point_index=1)
            for _ in range(20):jobs.update(job['job_id'],'EXECUTING',feedback={'distance_remaining_m':.5})
            self.assertEqual(len(jobs.detail(job['job_id'])['events']),2)
            jobs.update(job['job_id'],'WAITING_OPERATOR');jobs.close();jobs=JobRegistry(path)
            detail=jobs.detail(job['job_id']);self.assertEqual(detail['job']['state'],'ABORTED');self.assertIn('重启',detail['job']['reason']);jobs.close()
    def test_global_event_retention_removes_the_exact_old_boundary(self):
        jobs=JobRegistry();self.addCleanup(jobs.close);job,_=jobs.create('navigate','global_retention_01',{})
        with jobs.db:jobs.db.execute('INSERT INTO job_events(event_id,job_id,at_s,state,detail) VALUES(100000,?,?,?,?)',(job['job_id'],time.time(),'PENDING','{}'))
        jobs.update(job['job_id'],'EXECUTING')
        self.assertIsNone(jobs.db.execute('SELECT event_id FROM job_events WHERE event_id=1').fetchone())

    def test_history_paginates_navigation_only_and_bounds_events(self):
        jobs=JobRegistry();self.addCleanup(jobs.close);jobs.EVENT_LIMIT=3
        jobs.create('mapping_start','history_map_01',{})
        for i in range(5):
            job,_=jobs.create('navigate','history_nav_'+str(i),{});jobs.update(job['job_id'],'SUCCEEDED',reason='完成')
        a=jobs.history(2);b=jobs.history(2,a['next_cursor']);c=jobs.history(2,b['next_cursor'])
        self.assertEqual(len(a['runs'])+len(b['runs'])+len(c['runs']),5)
        self.assertEqual(len({j['job_id'] for r in [a,b,c] for j in r['runs']}),5)
        job,_=jobs.create('navigate','history_bounded_01',{})
        for state in ['RUNNING','EXECUTING','ARRIVED','WAITING_OPERATOR']:jobs.update(job['job_id'],state)
        self.assertTrue(jobs.detail(job['job_id'])['events_truncated']);self.assertEqual(len(jobs.detail(job['job_id'])['events']),3)
        with self.assertRaises(ValueError):jobs.history(20,'-1')

class ArrivalScenarios:
    setUp=SessionCases.setUp
    confirm=SessionCases.confirm
    def start_task(self,options):
        self.confirm();ids=[]
        for i in range(len(options)):
            ids.append(self.store.save_waypoint({**self.identity,'name':'点'+str(i+1),'x_m':.4+i*.2,'y_m':.5,'yaw_rad':0.})['id'])
        task=self.store.save_task({**self.identity,'name':'到点任务','waypoint_ids':ids,'steps':[{'waypoint_id':identity,**setting} for identity,setting in zip(ids,options)]})
        self.visits=[];navigate=self.ros.navigate
        def visit(target,*args):self.visits.append(time.monotonic());return navigate(target,*args)
        self.ros.navigate=visit
        return self.runtime.dispatch('task',{**self.identity,'request_id':'arrival_workflow_test','task_id':task,'control_epoch':self.runtime.interlock.read()['epoch'],'supervision_timeout_s':3})['job_id']
    def wait_for(self,job_id,predicate):
        end=time.monotonic()+2
        while time.monotonic()<end:
            job=self.runtime.jobs.get(job_id)
            if predicate(job):return job
            time.sleep(.01)
        self.fail('State not reached: '+str(self.runtime.jobs.get(job_id)))
    def terminal(self,identity):return self.wait_for(identity,lambda j:j['state'] in ('SUCCEEDED','CANCELED','ABORTED','FAILED','REJECTED'))
    def test_timed_wait_delays_next_target_and_records_events(self):
        identity=self.start_task([{'wait_s':.12},{}]);job=self.terminal(identity)
        self.assertEqual(job['state'],'SUCCEEDED');self.assertGreaterEqual(self.visits[1]-self.visits[0],.1)
        events=self.runtime.jobs.detail(identity)['events'];self.assertIn('WAITING_TIME',[e['state'] for e in events]);self.assertEqual(job['completed_points'],2)
        self.assertEqual(job['task_name'],'到点任务');self.assertEqual(job['plan'][0]['wait_s'],.12)
    def test_manual_continue_is_per_step_and_duplicate_cannot_skip_next(self):
        identity=self.start_task([{'require_continue':True},{'require_continue':True}])
        a=self.wait_for(identity,lambda j:j['state']=='WAITING_OPERATOR');self.assertEqual(len(self.visits),1);self.assertFalse(self.runtime.interlock.allowed())
        self.runtime.dispatch('continue_task',{'job_id':identity,'wait_token':a['wait_token']})
        b=self.wait_for(identity,lambda j:j['state']=='WAITING_OPERATOR' and j['point_index']==2)
        self.assertNotEqual(a['wait_token'],b['wait_token'])
        self.assertTrue(self.runtime.dispatch('continue_task',{'job_id':identity,'wait_token':a['wait_token']})['duplicate'])
        time.sleep(.03);self.assertEqual(self.runtime.jobs.get(identity)['state'],'WAITING_OPERATOR')
        self.runtime.dispatch('continue_task',{'job_id':identity,'wait_token':b['wait_token']})
        self.assertEqual(self.terminal(identity)['state'],'SUCCEEDED')
    def test_last_point_also_obeys_manual_wait(self):
        identity=self.start_task([{'require_continue':True}]);job=self.wait_for(identity,lambda j:j['state']=='WAITING_OPERATOR')
        self.assertNotIn('finished_at',job)
        self.runtime.dispatch('continue_task',{'job_id':identity,'wait_token':job['wait_token']});self.assertEqual(self.terminal(identity)['state'],'SUCCEEDED')
    def test_cancel_while_waiting_never_visits_next_point(self):
        identity=self.start_task([{'require_continue':True},{}]);self.wait_for(identity,lambda j:j['state']=='WAITING_OPERATOR')
        self.runtime.dispatch('cancel',{});job=self.terminal(identity)
        self.assertEqual(job['state'],'CANCELED');self.assertEqual(len(self.visits),1);self.assertFalse(self.runtime.interlock.allowed())
    def test_expired_supervision_ends_wait_and_records_reason(self):
        identity=self.start_task([{'wait_s':1.},{}]);self.wait_for(identity,lambda j:j['state']=='WAITING_TIME');self.runtime.deadline=0
        job=self.terminal(identity);self.assertEqual(job['state'],'CANCELED');self.assertIn('监督超时',job['reason']);self.assertEqual(len(self.visits),1)
    def test_lost_inputs_cancel_manual_wait(self):
        identity=self.start_task([{'require_continue':True},{}]);self.wait_for(identity,lambda j:j['state']=='WAITING_OPERATOR');self.snapshot['data_ready']=False
        job=self.terminal(identity);self.assertEqual(job['state'],'CANCELED');self.assertIn('数据失效',job['reason'])
    def test_lost_localization_quality_cancels_wait_before_continue(self):
        identity=self.start_task([{'require_continue':True},{}]);self.wait_for(identity,lambda j:j['state']=='WAITING_OPERATOR');self.ros.evidence['covariance_ok']=False
        job=self.terminal(identity);self.assertEqual(job['state'],'CANCELED');self.assertIn('定位',job['reason']);self.assertEqual(len(self.visits),1)

    def test_countdown_cannot_be_released_by_manual_continue(self):
        identity=self.start_task([{'wait_s':.2,'require_continue':True}]);self.wait_for(identity,lambda j:j['state']=='WAITING_TIME')
        with self.assertRaises(ValueError):self.runtime.dispatch('continue_task',{'job_id':identity,'wait_token':'a'*32})
        job=self.wait_for(identity,lambda j:j['state']=='WAITING_OPERATOR');self.runtime.dispatch('continue_task',{'job_id':identity,'wait_token':job['wait_token']})
        self.assertEqual(self.terminal(identity)['state'],'SUCCEEDED')
    def test_raw_log_is_bounded_plain_text_and_sensitive_lines_are_redacted(self):
        folder=Path(self.tmp.name)/'logs';folder.mkdir();self.processes.log_directory=str(folder)
        (folder/'navigation.log').write_text('\n'.join(['old']*220+['Authorization: Bearer private-value','[ERROR] controller failed']))
        log=self.runtime.dispatch('navigation_log',{});self.assertTrue(log['truncated']);self.assertLessEqual(len(log['text'].splitlines()),200)
        self.assertNotIn('private-value',log['text']);self.assertIn('[ERROR]',log['text'])

class LocalArrivalTests(ArrivalScenarios,unittest.TestCase):module=local_runtime
class PlatformArrivalTests(ArrivalScenarios,unittest.TestCase):module=platform

class HttpArrivalIntegrationTests(unittest.TestCase):
    module=platform
    setUp=SessionCases.setUp
    confirm=SessionCases.confirm
    def test_http_save_execute_continue_and_history_with_real_candidate_runtime(self):
        import http.client,threading
        from types import SimpleNamespace
        from car_base.web_server import WebApp,Server,password_record
        from car_base.model import load_config
        from car_base.map_store import MapWorkspaceAPI
        self.confirm();app=WebApp(load_config(ROOT/'config/base_controller.json'),password_record('simulation-only'))
        app.motion_interlock=self.runtime.interlock
        app.gateway=SimpleNamespace(call=lambda op,value=None:self.runtime.dispatch(op,value or {}))
        app.observer=SimpleNamespace(call=lambda op:{'state':'DISABLED','owner':None})
        app.maps=self.store;app.map_api=MapWorkspaceAPI(self.store,self.runtime.cache)
        server=Server(('127.0.0.1',0),app);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def cleanup():server.shutdown();server.server_close();thread.join(2)
        self.addCleanup(cleanup)
        def request(path,body=None,cookie=''):
            connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=2)
            connection.request('GET' if body is None else 'POST',path,None if body is None else json.dumps(body),{'Cookie':cookie,'Content-Type':'application/json'})
            response=connection.getresponse();result=json.loads(response.read());status=response.status;session=response.getheader('Set-Cookie','').split(';')[0];connection.close();return status,result,session
        status,session,cookie=request('/api/v1/login',{'username':'norco','password':'simulation-only'});self.assertEqual(status,200);csrf=session['csrf']
        point=self.store.save_waypoint({**self.identity,'name':'HTTP目标','x_m':.5,'y_m':.5,'yaw_rad':0.})['id']
        status,saved,_=request('/api/v1/tasks',{**self.identity,'csrf':csrf,'name':'HTTP完整流程','waypoint_ids':[point],'steps':[{'waypoint_id':point,'require_continue':True}]},cookie);self.assertEqual(status,200)
        status,job,_=request('/api/v1/navigation/tasks',{**self.identity,'csrf':csrf,'task_id':saved['task_id'],'request_id':'http_arrival_integration','control_epoch':self.runtime.interlock.read()['epoch']},cookie);self.assertEqual(status,202)
        end=time.monotonic()+2
        while time.monotonic()<end:
            status,detail,_=request('/api/v1/navigation/runs/'+job['job_id'],cookie=cookie)
            if detail['job']['state']=='WAITING_OPERATOR':break
            time.sleep(.01)
        self.assertEqual(detail['job']['state'],'WAITING_OPERATOR');self.assertFalse(self.runtime.interlock.allowed())
        token=detail['job']['wait_token'];status,result,_=request('/api/v1/navigation/tasks/'+job['job_id']+'/continue',{'csrf':csrf,'wait_token':token},cookie);self.assertEqual(status,200);self.assertTrue(result['accepted'])
        end=time.monotonic()+2
        while time.monotonic()<end:
            record=self.runtime.jobs.get(job['job_id'])
            if record['state']=='SUCCEEDED':break
            time.sleep(.01)
        self.assertEqual(record['state'],'SUCCEEDED')
        status,history,_=request('/api/v1/navigation/runs',cookie=cookie);self.assertEqual(status,200);self.assertEqual(history['runs'][0]['task_name'],'HTTP完整流程')
        status,detail,_=request('/api/v1/navigation/runs/'+job['job_id'],cookie=cookie);self.assertIn('CONTINUING',[event['state'] for event in detail['events']])
