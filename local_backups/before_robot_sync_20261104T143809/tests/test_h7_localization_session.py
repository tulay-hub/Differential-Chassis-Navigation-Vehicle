"""Localization approval lifecycle; isolated local and deployed-platform candidates."""
import copy
import importlib
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from car_base import h7_gateway_runtime as local_runtime
from car_base.h7_gateway_core import JobRegistry, resolve_map
from car_base.h7_motion_interlock import MotionInterlock
from car_base.map_store import MapStore
from car_base.navigation_data import map_resource

ROOT=Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'diagnostics/2026-11-03/localization_session_v1'
package=types.ModuleType('localization_platform_candidate')
package.__path__=[str(ARTIFACT/'candidate/home/norco/algorithm_ws/build/h7_web_gateway/h7_web_gateway'),
                  str(ARTIFACT/'baseline/home/norco/algorithm_ws/build/h7_web_gateway/h7_web_gateway')]
sys.modules[package.__name__]=package
platform_runtime=importlib.import_module(package.__name__+'.h7_gateway_runtime')

class Processes:
    def __init__(self):self.ids={'localization':101,'navigation':102};self.stops=[]
    def identity(self,n):return self.ids.get(n)
    def running(self,n):return self.identity(n) is not None
    def stop(self,n):self.stops.append(n);self.ids.pop(n,None)
    def close(self):pass

class Ros:
    def __init__(self):self.evidence={'initialized':True,'covariance_ok':True};self.next_result='SUCCEEDED';self.initials=[]
    def localization_evidence(self):return dict(self.evidence)
    def bridge_identity(self):return {'source_id':'bridge','age_s':.01}
    def unresolved(self):return False
    def cancel(self):pass
    def clear_unresolved(self):pass
    def initial_pose(self,*args):self.initials.append(args)
    def global_localization(self):self.initials.append('global')
    def navigate(self,target,feedback,supervise,activate,accepted):
        if not supervise() or not activate():return 'CANCELED'
        accepted('a'*32);feedback({'distance_remaining_m':0.});return self.next_result

class SessionCases:
    module=None
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);p=Path(self.tmp.name)
        self.store=MapStore(p/'db',p/'maps');meta,png=map_resource(20,20,.1,[0,0,0],'map',[0]*400)
        saved=self.store.save_snapshot('session',meta,png)
        self.identity={'map_id':saved['id'],'map_revision':1};self.processes=Processes();self.ros=Ros()
        active={n:{'label':'active'} for n in ('map_server','amcl','controller_server','planner_server','bt_navigator','velocity_smoother')}
        self.snapshot={'available':True,'data_ready':True,'map':meta,'inputs':{n:{'ok':True} for n in ('scan','odom','odom_tf')},
            'publishers':{'/map':[{'node':'map_server'}],'/cmd_vel':[{'node':'velocity_smoother'}],'/base_controller/status':[{'node':'norco_car_base_bridge'}]},
            'nodes':[],'lifecycle':active,'actions':{'navigate_to_pose':True,'compute_path_to_pose':True},
            'pose':{'x_m':.5,'y_m':.5,'yaw_rad':0.,'frame_id':'map','age_s':.01},'scan':{'points':[]}}
        cache=types.SimpleNamespace(snapshot=lambda:copy.deepcopy(self.snapshot))
        self.base={'state':'DISABLED','owner':None,'allow_motion':True,'feedback_age_s':.01,'reason':'零速指令'}
        self.runtime=self.module.GatewayRuntime(self.store,cache,self.ros,self.processes,MotionInterlock(p/'run'),JobRegistry(),lambda:dict(self.base))
        self.runtime.resolved=resolve_map(self.store,saved['id'],1);self.addCleanup(self.runtime.close)
        self.scan=patch.object(self.module,'scan_alignment',side_effect=lambda *args:{'passes':True,'ratio':.95,'samples':100})
        self.scan.start();self.addCleanup(self.scan.stop)
    def confirm(self):
        now=time.monotonic();self.runtime.poses.extend([(now-2.2,dict(self.snapshot['pose'])),(now-1.,dict(self.snapshot['pose']))])
        self.runtime.dispatch('confirm_localization',{**self.identity,'observed':True})
        self.assertTrue(self.runtime.status()['readiness']['can_send_goal'])
    def motion(self,request):
        v={**self.identity,'request_id':request,'pose':{'x_m':1.,'y_m':1.,'yaw_rad':0.},'control_epoch':self.runtime.interlock.read()['epoch']}
        job=self.runtime.dispatch('goal',v);end=time.monotonic()+2
        while time.monotonic()<end:
            result=self.runtime.jobs.get(job['job_id'])
            if result['state'] in ('SUCCEEDED','CANCELED','ABORTED','FAILED','REJECTED'):return result
            time.sleep(.01)
        self.fail('mock navigation did not terminate')
    def test_initial_confirmation_still_requires_stable_matching_pose(self):
        with self.assertRaisesRegex(ValueError,'稳定'):self.runtime.dispatch('confirm_localization',{**self.identity,'observed':True})
        self.assertFalse(self.runtime.status()['readiness']['can_send_goal'])
    def test_two_consecutive_navigation_goals_need_only_one_confirmation(self):
        self.confirm();self.assertEqual(self.motion('session_goal_first')['state'],'SUCCEEDED')
        self.snapshot['pose'].update(x_m=1.,yaw_rad=1.)
        self.assertEqual(self.motion('session_goal_second')['state'],'SUCCEEDED')
        self.assertTrue(self.runtime.localization['operator_confirmed'])
    def test_normal_manual_motion_and_settling_do_not_clear_approval(self):
        self.confirm();self.runtime.dispatch('manual_control',{})
        self.base.update(state='RUNNING',owner='operator');self.snapshot['pose'].update(x_m=1.4,yaw_rad=2.)
        s=self.runtime.status();self.assertTrue(s['localization']['operator_confirmed']);self.assertFalse(s['readiness']['can_send_goal'])
        self.base.update(state='DISABLED',owner=None);self.assertTrue(self.runtime.status()['readiness']['can_send_goal'])
    def test_navigation_cancel_keeps_map_approval(self):
        self.confirm();self.ros.next_result='CANCELED';self.assertEqual(self.motion('session_canceled_goal')['state'],'CANCELED')
        self.assertTrue(self.runtime.status()['localization']['operator_confirmed'])
    def test_stale_observation_blocks_then_recovers_without_reconfirmation(self):
        self.confirm();pose=self.snapshot.pop('pose');self.snapshot['data_ready']=False;self.ros.evidence['initialized']=False
        s=self.runtime.status();self.assertTrue(s['localization']['operator_confirmed']);self.assertFalse(s['readiness']['can_send_goal'])
        self.snapshot.update(pose=pose,data_ready=True);self.ros.evidence['initialized']=True
        self.assertTrue(self.runtime.status()['readiness']['can_send_goal'])
    def test_covariance_and_scan_failures_block_but_retain_approval(self):
        self.confirm();self.ros.evidence['covariance_ok']=False
        s=self.runtime.status();self.assertTrue(s['localization']['operator_confirmed']);self.assertFalse(s['readiness']['can_send_goal'])
        self.ros.evidence['covariance_ok']=True;self.runtime.localization['scan_alignment']['passes']=False;self.runtime.last_scan_check=time.monotonic()
        self.assertFalse(self.runtime.status()['readiness']['can_send_goal'])
        self.runtime.last_scan_check=0;self.assertTrue(self.runtime.status()['readiness']['can_send_goal'])
    def test_localization_restart_requires_new_confirmation(self):
        self.confirm();self.processes.ids['localization']=202
        s=self.runtime.status();self.assertFalse(s['localization']['operator_confirmed']);self.assertFalse(s['readiness']['can_send_goal'])
    def test_localization_exit_requires_new_confirmation(self):
        self.confirm();self.processes.ids.pop('localization')
        self.assertFalse(self.runtime.status()['localization']['operator_confirmed'])
    def test_same_map_load_does_not_stop_or_reinitialize(self):
        self.confirm();result=self.runtime._mode_localization(self.identity)
        self.assertTrue(result['already_loaded']);self.assertEqual(self.processes.stops,[]);self.assertEqual(self.ros.initials,[])
        self.assertTrue(self.runtime.localization['operator_confirmed'])
    def test_explicit_coarse_relocalization_clears_confirmation(self):
        self.confirm();self.runtime._initial_pose({**self.identity,'pose':{'x_m':1.,'y_m':1.,'yaw_rad':0.},'std':{'x_m':.25,'y_m':.25,'yaw_rad':.2}})
        self.assertFalse(self.runtime.localization['operator_confirmed']);self.assertEqual(len(self.ros.initials),1)
    def test_explicit_global_relocalization_clears_confirmation(self):
        self.confirm();self.runtime._global_localization(self.identity)
        self.assertFalse(self.runtime.localization['operator_confirmed']);self.assertEqual(self.ros.initials,['global'])
    def test_mode_change_clears_localization_session(self):
        self.confirm();self.runtime._wait=lambda *a,**kw:None;self.runtime._clear_modes()
        self.assertFalse(self.runtime.localization['operator_confirmed']);self.assertIsNone(self.runtime.resolved)
    def test_faults_and_other_owners_still_block_navigation(self):
        self.confirm()
        for state,owner in [('FAULT',None),('ESTOP',None),('DISABLED','foreign')]:
            self.base.update(state=state,owner=owner);self.assertFalse(self.runtime.status()['readiness']['can_send_goal'])

class LocalSessionTests(SessionCases,unittest.TestCase):module=local_runtime
class PlatformSessionTests(SessionCases,unittest.TestCase):module=platform_runtime
