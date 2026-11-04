import math
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from car_base.h7_gateway_core import JobRegistry
from car_base.h7_gateway_runtime import GatewayRuntime
from car_base.h7_motion_interlock import MotionInterlock
from car_base.map_store import MapStore
from car_base.navigation_data import map_resource


class FakeCache:
    def snapshot(self):return {'available':True,'data_ready':True,'inputs':{k:{'ok':True} for k in ('scan','odom','odom_tf')}}

class FakeProcesses:
    def running(self,name):return name=='navigation'
    def identity(self,name):return 1 if self.running(name) else None
    def close(self):pass

class FakeRos:
    def __init__(self):self.started=threading.Event();self.canceled=False
    def localization_evidence(self):return {'initialized':True,'covariance_ok':True}
    def bridge_identity(self):return {'source_id':'bridge','age_s':.01}
    def navigate(self,target,feedback,supervise,activate,accepted):
        self.started.set()
        if not supervise() or not activate():return 'CANCELED'
        accepted('a'*32)
        while supervise():
            feedback({'distance_remaining':1.0});time.sleep(.02)
        return 'CANCELED'
    def cancel(self):self.canceled=True
    def unresolved(self):return False
    def clear_unresolved(self):pass

class InputRos(FakeRos):
    def __init__(self):
        super().__init__();self.topics={};self.nodes=set()
    def publishers_for(self,topic):return [{'node':n} for n in self.topics.get(topic,[])]
    def node_names(self):return set(self.nodes)

class InputServices:
    def __init__(self,ros):self.ros=ros;self.started=[];self.fusion=False
    def active(self,name):return self.fusion if name=='car-encoder-imu-fusion.service' else False
    def start(self,name):
        self.started.append(name)
        if name=='car-raw-encoder-odom.service':self.ros.topics['/odom']=['raw_encoder_odom']

class InputProcesses(FakeProcesses):
    def __init__(self,ros):self.ros=ros;self.started=[]
    def running(self,name):return name in self.started and name!='preflight'
    def start(self,name,extra=()):
        self.started.append(name)
        if name=='driver':
            self.ros.topics['/livox/lidar_192_168_1_116']=['livox_lidar_publisher']
            self.ros.topics['/livox/lidar_192_168_1_197']=['livox_lidar_publisher']
        if name=='fusion':self.ros.topics['/points_merged']=['dual_lidar_fusion']
        if name=='scan':self.ros.topics['/scan_merged']=['pointcloud_to_laserscan']
    def wait(self,name,timeout):return 0

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=Path(self.temp.name)
        store=MapStore(root/'db',root/'maps');meta,png=map_resource(4,4,.5,[0,0,0],'map',[0]*16)
        saved=store.save_snapshot('test',meta,png,'map_request_01')
        self.identity={'map_id':saved['id'],'map_revision':1};self.ros=FakeRos();self.interlock=MotionInterlock(root/'run')
        self.runtime=GatewayRuntime(store,FakeCache(),self.ros,FakeProcesses(),self.interlock,JobRegistry(),lambda:{'state':'DISABLED','owner':None,'allow_motion':True,'feedback_age_s':.1})
        from car_base.h7_gateway_core import resolve_map
        self.runtime.resolved=resolve_map(store,**{'identity':saved['id'],'revision':1})
        self.addCleanup(self.runtime.close)
        self.ready={'inputs_ready':True,'map_loaded':True,'navigation_nodes_active':True,'can_send_goal':True,'reasons':[]}
        self.ready['velocity_bridge_ready']=True
        self.test_base={'state':'DISABLED','owner':None,'reason':'零速指令','allow_motion':True,'feedback_age_s':.01}
        self.status_patch=patch.object(self.runtime,'status',side_effect=lambda:{'readiness':self.ready,'control_epoch':self.interlock.read()['epoch'],
            'base_control':dict(self.test_base),'bridge':{'source_id':'bridge'}})
        self.status_patch.start();self.addCleanup(self.status_patch.stop)

    def value(self,request='goal_request_01',timeout=1):
        return {**self.identity,'pose':{'x_m':.25,'y_m':.25,'yaw_rad':0.},'request_id':request,
                'control_epoch':self.interlock.read()['epoch'],'supervision_timeout_s':timeout}

    def wait_terminal(self,job):
        end=time.monotonic()+4
        while time.monotonic()<end:
            result=self.runtime.jobs.get(job)
            if result['state'] in ('SUCCEEDED','CANCELED','ABORTED','FAILED','REJECTED'):return result
            time.sleep(.03)
        self.fail('job did not finish')

    def test_retries_return_same_job_and_supervision_timeout_stops(self):
        value=self.value();job=self.runtime.dispatch('goal',value)
        self.assertTrue(self.ros.started.wait(1));duplicate=self.runtime.dispatch('goal',value)
        self.assertEqual(job['job_id'],duplicate['job_id'])
        result=self.wait_terminal(job['job_id']);self.assertEqual(result['state'],'CANCELED')
        self.assertFalse(self.interlock.allowed());self.assertGreater(self.interlock.read()['epoch'],0)

    def test_stop_rejects_stale_epoch_and_late_heartbeat(self):
        old=self.value();job=self.runtime.dispatch('goal',old);self.assertTrue(self.ros.started.wait(1))
        self.runtime.dispatch('cancel',{})
        with self.assertRaisesRegex(ValueError,'结束或取消'):self.runtime.dispatch('heartbeat',{'job_id':job['job_id']})
        self.wait_terminal(job['job_id'])
        old['request_id']='another_request_01';result=self.runtime.dispatch('goal',old)
        self.assertEqual(result['state'],'REJECTED');self.assertFalse(self.interlock.allowed())

    def test_another_owner_cancels_navigation_without_automatic_resume(self):
        job=self.runtime.dispatch('goal',self.value());self.assertTrue(self.ros.started.wait(1))
        self.test_base.update(state='RUNNING',owner='foreign-source')
        result=self.wait_terminal(job['job_id']);self.assertEqual(result['state'],'CANCELED')
        self.assertIn('控制权被其他来源占用',result['reason']);self.assertFalse(self.interlock.allowed())

    def saved_task(self,loops):
        points=[self.runtime.store.save_waypoint({**self.identity,'name':'p'+str(i),'x_m':x,'y_m':.25,'yaw_rad':0.})['id'] for i,x in enumerate((.25,.75))]
        identity=self.runtime.store.save_task({**self.identity,'name':'route','waypoint_ids':points,'loops':loops})
        value=self.value('task_request_01',3);value.pop('pose');value['task_id']=identity;return value

    def test_finite_navigation_task_visits_map_points_in_loop_order(self):
        class CountRos(FakeRos):
            def __init__(self):super().__init__();self.visits=[]
            def navigate(self,target,feedback,supervise,activate,accepted):
                if not supervise() or not activate():return 'CANCELED'
                accepted('b'*32);self.visits.append(target['x_m']);feedback({'distance_remaining_m':0.});return 'SUCCEEDED'
        ros=CountRos();self.runtime.ros=ros
        job=self.runtime.dispatch('task',self.saved_task(2));result=self.wait_terminal(job['job_id'])
        self.assertEqual(result['state'],'SUCCEEDED');self.assertEqual(ros.visits,[.25,.75,.25,.75])
        self.assertEqual(result['lap'],2);self.assertFalse(self.interlock.allowed())

    def test_continuous_navigation_task_cancels_without_replaying(self):
        class CountRos(FakeRos):
            def __init__(self):super().__init__();self.visits=[];self.fourth=threading.Event()
            def navigate(self,target,feedback,supervise,activate,accepted):
                if not supervise() or not activate():return 'CANCELED'
                accepted('c'*32);self.visits.append(target['x_m'])
                if len(self.visits)<4:return 'SUCCEEDED'
                self.fourth.set()
                while supervise():time.sleep(.01)
                return 'CANCELED'
        ros=CountRos();self.runtime.ros=ros
        job=self.runtime.dispatch('task',self.saved_task(0));self.assertTrue(ros.fourth.wait(1))
        self.runtime.dispatch('cancel',{});result=self.wait_terminal(job['job_id'])
        self.assertEqual(result['state'],'CANCELED');self.assertEqual(ros.visits,[.25,.75,.25,.75]);self.assertFalse(self.interlock.allowed())

    def test_position_only_task_preserves_optional_heading_to_ros(self):
        class CountRos(FakeRos):
            def __init__(self):super().__init__();self.visits=[]
            def navigate(self,target,feedback,supervise,activate,accepted):
                if not supervise() or not activate():return 'CANCELED'
                self.visits.append(dict(target));accepted('e'*32);return 'SUCCEEDED'
        ros=CountRos();self.runtime.ros=ros
        point=self.runtime.store.save_waypoint({**self.identity,'name':'只到位置','x_m':.25,'y_m':.25,'yaw_rad':None})
        task=self.runtime.store.save_task({**self.identity,'name':'位置任务','waypoint_ids':[point['id']]})
        value=self.value('position_only_task');value.pop('pose');value['task_id']=task
        job=self.runtime.dispatch('task',value);self.assertEqual(self.wait_terminal(job['job_id'])['state'],'SUCCEEDED')
        self.assertIsNone(ros.visits[0]['yaw_rad']);self.assertIn('planning_yaw_rad',ros.visits[0])

    def test_unknown_target_and_old_map_never_reach_ros(self):
        value=self.value();value['pose']['x_m']=99
        with self.assertRaisesRegex(ValueError,'范围之外'):self.runtime.dispatch('goal',value)
        self.assertFalse(self.ros.started.is_set())

    def test_prepare_inputs_starts_missing_components_only(self):
        ros=InputRos();services=InputServices(ros);processes=InputProcesses(ros)
        self.runtime.ros=ros;self.runtime.services=services;self.runtime.processes=processes
        self.runtime.base_status=lambda:{'state':'DISABLED','owner':None,'feedback_age_s':.01,'physical_feedback_rpm':[0.,0.]}
        result=self.runtime._prepare_inputs({})
        self.assertEqual(result['scan_topic'],'/scan_merged')
        self.assertEqual(processes.started,['driver','preflight','fusion','scan'])
        self.assertIn('car-raw-encoder-odom.service',services.started)
        processes.started.clear();self.runtime._prepare_inputs({});self.assertEqual(processes.started,[])

    def test_prepare_inputs_never_replaces_other_odom(self):
        ros=InputRos();ros.topics['/odom']=['someone_else']
        services=InputServices(ros);processes=InputProcesses(ros)
        self.runtime.ros=ros;self.runtime.services=services;self.runtime.processes=processes
        self.runtime.base_status=lambda:{'state':'DISABLED','owner':None,'feedback_age_s':.01,'physical_feedback_rpm':[0.,0.]}
        with self.assertRaisesRegex(ValueError,'其他来源'):self.runtime._prepare_inputs({})
        self.assertNotIn('car-raw-encoder-odom.service',services.started);self.assertEqual(processes.started,[])

    def test_external_cartographer_is_rejected_before_any_mode_process_change(self):
        snapshot=self.runtime.cache.snapshot();snapshot['nodes']=[{'name':'h7_cartographer','namespace':'/cartographer'}]
        with patch.object(self.runtime.cache,'snapshot',return_value=snapshot),patch.object(self.runtime,'_clear_modes') as clear,\
             patch.object(self.runtime.processes,'start',create=True) as start,patch.object(self.runtime.processes,'stop',create=True) as stop:
            for method,value in [(self.runtime._mode_mapping,{}),(self.runtime._mode_localization,self.identity),(self.runtime._mode_navigation,self.identity)]:
                with self.subTest(mode=method.__name__),self.assertRaisesRegex(ValueError,'h7_cartographer'):
                    method(value)
            clear.assert_not_called();start.assert_not_called();stop.assert_not_called()

    def test_confirmed_pose_survives_normal_movement_in_same_localization_session(self):
        self.runtime.localization['operator_confirmed']=True
        self.runtime.confirmed_pose={'x_m':0.,'y_m':0.,'yaw_rad':0.}
        self.runtime.confirmed_localization_process=1
        snapshot={'data_ready':True,'pose':{'x_m':.3,'y_m':0.,'yaw_rad':0.},'scan':{'points':[]}}
        with patch.object(self.runtime.processes,'identity',return_value=1):
            self.runtime._refresh_localization(snapshot,{'state':'DISABLED','owner':None,'feedback_age_s':.01})
        self.assertTrue(self.runtime.localization['operator_confirmed'])

    def test_failed_mode_start_cleans_only_new_processes(self):
        class Processes:
            def __init__(self):self.ids={'driver':1};self.stopped=[]
            def identity(self,name):return self.ids.get(name)
            def running(self,name):return name in self.ids
            def stop(self,name):self.stopped.append(name);self.ids.pop(name,None)
            def close(self):pass
        p=Processes();self.runtime.processes=p
        job,_=self.runtime.jobs.create('inputs_start','failure_request_01',{})
        def failing(_):p.ids['fusion']=2;raise RuntimeError('simulated failure')
        with patch.object(self.runtime,'_prepare_inputs',side_effect=failing):self.runtime._worker(job['job_id'],'inputs_start',{})
        self.assertEqual(p.stopped,['fusion']);self.assertEqual(p.ids,{'driver':1})
        self.assertEqual(self.runtime.jobs.get(job['job_id'])['state'],'FAILED')
        value=self.value();value['map_revision']=2
        with self.assertRaisesRegex(ValueError,'不一致'):self.runtime.dispatch('goal',value)
        self.assertFalse(self.ros.started.is_set())


if __name__=='__main__':unittest.main()
