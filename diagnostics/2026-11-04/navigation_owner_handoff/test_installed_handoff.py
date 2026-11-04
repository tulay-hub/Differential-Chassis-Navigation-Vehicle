import ast,math,threading,uuid,unittest,types
from pathlib import Path

source=(Path(__file__).parent/'installed_h7_gateway_runtime.py').read_text()
klass=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name=='GatewayRuntime')
methods=[n for n in klass.body if isinstance(n,ast.FunctionDef) and n.name in ('_wait_after_arrival','_arrival_guard')]
class Clock:
    def __init__(self):self.t=0
    def monotonic(self):return self.t
class Event:
    def __init__(self,clock):self.clock=clock;self.canceled=False
    def is_set(self):return self.canceled
    def wait(self,duration):self.clock.t+=duration;return self.canceled
class Jobs:
    def __init__(self):self.events=[]
    def update(self,*args,**kwargs):self.events.append((args,kwargs))

class HandoffTests(unittest.TestCase):
    def setup_runtime(self,change=None):
        self.clock=Clock();ns={'time':self.clock,'math':math,'threading':threading,'uuid':uuid}
        exec(compile(ast.Module(body=methods,type_ignores=[]),'installed_gateway_handoff','exec'),ns)
        r=types.SimpleNamespace(closed=False,active_job='job-test',deadline=30,motion_source_id='bridge',mode='EXECUTING')
        r.cancel_event=Event(self.clock);r.jobs=Jobs()
        r._wait_after_arrival=types.MethodType(ns['_wait_after_arrival'],r);r._arrival_guard=types.MethodType(ns['_arrival_guard'],r)
        self.authority={'mode':'pending','epoch':4,'task_id':'job-test'}
        r.interlock=types.SimpleNamespace(read=lambda:dict(self.authority))
        r.cache=types.SimpleNamespace(snapshot=lambda:{'data_ready':True})
        def base():
            b={'state':'DISABLED','owner':None,'allow_motion':True,'feedback_age_s':.01,'feedback_stamp_ns':int(self.clock.t*20)+1,'physical_feedback_rpm':[0.,0.],'physical_target_rpm':[0.,0.]}
            if change:change(b,self.clock.t)
            return b
        r._base=base
        r.status=lambda **kwargs:{'base_control':base(),'readiness':{k:True for k in ['inputs_ready','map_loaded','localization_converged','navigation_nodes_active']},'bridge':{'source_id':'bridge'}}
        self.runtime=r;return r
    def run_step(self):return self.runtime._wait_after_arrival('job-test',4,{'wait_s':0.,'require_continue':False},{'point_index':1})

    def test_zero_wait_step_waits_for_previous_owner_and_three_samples(self):
        def transition(b,t):
            if t<.15:b.update(state='RUNNING',owner='bridge',physical_feedback_rpm=[1.,1.])
        self.setup_runtime(transition)
        self.assertIsNone(self.run_step());self.assertGreaterEqual(self.clock.t,.25)
        self.assertEqual(self.runtime.jobs.events[0][0][1],'SETTLING')

    def test_duplicate_feedback_does_not_count_as_three_samples(self):
        self.setup_runtime(lambda b,t:b.update(feedback_stamp_ns=1))
        self.assertIn('5秒',self.run_step())

    def test_nonzero_actual_or_target_speed_never_passes(self):
        for field in ['physical_feedback_rpm','physical_target_rpm']:
            self.setup_runtime(lambda b,t,field=field:b.update({field:[.5,0.]}))
            self.assertIn('5秒',self.run_step())

    def test_stale_feedback_still_stops_wait(self):
        self.setup_runtime(lambda b,t:b.update(feedback_age_s=.8))
        self.assertIn('反馈过期',self.run_step())

    def test_foreign_owner_still_stops_wait(self):
        self.setup_runtime(lambda b,t:b.update(owner='other-controller'))
        self.assertIn('其他来源',self.run_step())

    def test_explicit_stop_cannot_be_treated_as_handoff(self):
        self.setup_runtime();self.authority['mode']='stopped'
        self.assertIn('授权已撤销',self.run_step())

    def test_cancel_while_settling_stops_before_next_point(self):
        self.setup_runtime();self.runtime.cancel_event.canceled=True
        self.assertIn('用户已取消',self.run_step())

    def test_emergency_stop_is_not_ignored(self):
        self.setup_runtime(lambda b,t:b.update(state='ESTOP'))
        self.assertIn('急停',self.run_step())

if __name__=='__main__':unittest.main(verbosity=2)
