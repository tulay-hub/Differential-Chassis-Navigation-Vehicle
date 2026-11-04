from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import tempfile
import unittest

from car_base.h7_gateway_core import JobRegistry, ProgressWatchdog, cell_value, map_identity, occupancy, require_free, resolve_map, ros_map_matches, validate_pose, readiness, scan_alignment, stable_pose
from car_base.map_store import MapConflict, MapStore
from car_base.navigation_data import map_resource


class GatewayCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='h7_gateway_core_');self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name);self.store=MapStore(root/'db',root/'maps')
        self.meta,self.png=map_resource(3,2,.5,[1,2,math.pi/2],'map',[0,100,-1,50,0,100])
        self.saved=self.store.save_snapshot('模拟地图',self.meta,self.png,'test_map_123')

    def test_resolve_verified_map_uses_trinary_ros_semantics(self):
        result=resolve_map(self.store,self.saved['id'],1)
        expected,_=map_resource(3,2,.5,[1,2,math.pi/2],'map',[0,100,-1,-1,0,100])
        self.assertEqual(result['expected_grid_digest'],expected['occupancy_digest'])
        noisy={**expected,'resolution_m':expected['resolution_m']+7e-10,'origin':{**expected['origin'],'yaw_rad':expected['origin']['yaw_rad']-1e-12}}
        self.assertTrue(ros_map_matches(result,noisy))
        self.assertFalse(ros_map_matches(result,{**noisy,'occupancy_digest':'0'*64}))
        self.assertFalse(ros_map_matches(result,{**noisy,'origin':{**noisy['origin'],'x_m':noisy['origin']['x_m']+.01}}))
        self.assertTrue(Path(result['yaml_path']).is_file())

    def test_rotated_map_click_and_unknown_are_checked(self):
        result=resolve_map(self.store,self.saved['id'],1);meta,pixels=result['metadata'],result['pixels']
        self.assertEqual(occupancy(cell_value(meta,pixels,.75,2.25)),0)
        self.assertEqual(occupancy(cell_value(meta,pixels,.75,2.75)),100)
        self.assertEqual(occupancy(cell_value(meta,pixels,.75,3.25)),-1)
        require_free(meta,pixels,{'x_m':.75,'y_m':2.25})
        with self.assertRaisesRegex(ValueError,'未知或占据'):require_free(meta,pixels,{'x_m':.75,'y_m':2.75})
        with self.assertRaisesRegex(ValueError,'范围之外'):cell_value(meta,pixels,9,9)

    def test_changed_or_symlinked_map_file_is_not_trusted(self):
        paths=self.store.artifact_paths(self.saved['id'],1);yaml=Path(paths['yaml']);yaml.write_text('image: other.pgm\n')
        with self.assertRaisesRegex(MapConflict,'不一致'):resolve_map(self.store,self.saved['id'],1)
        yaml.unlink();yaml.symlink_to(Path(paths['pgm']))
        with self.assertRaisesRegex(MapConflict,'不一致'):resolve_map(self.store,self.saved['id'],1)

    def test_pose_and_identity_validation_reject_nonfinite_and_paths(self):
        for value in ({'x_m':float('nan'),'y_m':0,'yaw_rad':0},{'x_m':0,'y_m':0,'yaw_rad':4},
                      {'x_m':True,'y_m':0,'yaw_rad':0},{'x_m':0,'y_m':0}):
            with self.subTest(value=value),self.assertRaises(ValueError):validate_pose(value)
        for identity,revision in [('../etc/passwd',1),(self.saved['id'],True),(self.saved['id'],0)]:
            with self.subTest(identity=identity,revision=revision),self.assertRaises(ValueError):map_identity(identity,revision)

    def test_idempotent_concurrent_jobs_and_terminal_state(self):
        jobs=JobRegistry();payload={'map_id':self.saved['id'],'map_revision':1}
        with ThreadPoolExecutor(max_workers=8) as pool:
            values=list(pool.map(lambda _:jobs.create('localization','request_same_01',payload),range(20)))
        self.assertEqual(sum(created for _,created in values),1)
        identities={job['job_id'] for job,_ in values};self.assertEqual(len(identities),1)
        identity=identities.pop();jobs.update(identity,'SUCCEEDED');jobs.update(identity,'EXECUTING')
        self.assertEqual(jobs.get(identity)['state'],'SUCCEEDED')
        with self.assertRaises(MapConflict):jobs.create('localization','request_same_01',{'map_id':'different'})
        jobs.close()

    def test_restart_marks_inflight_job_aborted_and_keeps_idempotency(self):
        path=Path(self.temp.name)/'jobs.sqlite3';first=JobRegistry(path)
        job,_=first.create('navigate','navigation_request_01',{'map':'example'})
        first.update(job['job_id'],'EXECUTING');first.close()
        second=JobRegistry(path);self.addCleanup(second.close)
        prior,created=second.create('navigate','navigation_request_01',{'map':'example'})
        self.assertFalse(created);self.assertEqual(prior['job_id'],job['job_id']);self.assertEqual(prior['state'],'ABORTED')

    def test_readiness_requires_map_localization_and_motion_ownership(self):
        resolved=resolve_map(self.store,self.saved['id'],1)
        live,_=map_resource(3,2,.5,[1,2,math.pi/2],'map',[0,100,-1,-1,0,100])
        active={n:{'label':'active'} for n in ('map_server','amcl','controller_server','planner_server','bt_navigator','velocity_smoother')}
        snap={'available':True,'data_ready':True,'map':live,'inputs':{n:{'ok':True} for n in ('scan','odom','odom_tf')},
              'publishers':{'/map':[{'node':'map_server'}],'/cmd_vel':[{'node':'velocity_smoother'}]},'nodes':[],'lifecycle':active,
              'actions':{'navigate_to_pose':True,'compute_path_to_pose':True}}
        loc={'initialized':True,'covariance_ok':True,'stable':True,'scan_alignment':{'passes':True},'operator_confirmed':True}
        base={'state':'DISABLED','owner':None,'allow_motion':True,'feedback_age_s':.1}
        def check(s=snap,l=loc,b=base,owned=True,job=None,localization_owned=True):return readiness(s,resolved,l,localization_owned,owned,b,{'mode':'stopped'},job)
        self.assertTrue(check()['can_send_goal'])
        self.assertFalse(check(l={**loc,'operator_confirmed':False})['can_send_goal'])
        self.assertFalse(check(s={**snap,'nodes':[{'name':'slam_toolbox'}]})['map_loaded'])
        self.assertFalse(check(s={**snap,'publishers':{'/map':[{'node':'wrong'}]}})['can_send_goal'])
        self.assertFalse(check(s={**snap,'publishers':{**snap['publishers'],'/cmd_vel':[{'node':'velocity_smoother'},{'node':'foreign'}]}})['navigation_nodes_active'])
        self.assertFalse(check(b={**base,'owner':'another'})['can_send_goal'])
        self.assertFalse(check(owned=False)['navigation_nodes_active'])
        self.assertFalse(check(localization_owned=False)['map_loaded'])
        self.assertFalse(check(job='job-active')['motion_owner_available'])

    def test_scan_alignment_and_stability_do_not_claim_convergence_alone(self):
        resolved=resolve_map(self.store,self.saved['id'],1)
        score=scan_alignment(resolved,{'points':[[.75,2.75]]*25},.2)
        self.assertEqual(score['samples'],25);self.assertTrue(score['passes'])
        self.assertFalse(scan_alignment(resolved,{'points':[[20,20]]*25},.2)['passes'])
        p={'x_m':0.,'y_m':0.,'yaw_rad':0.}
        self.assertTrue(stable_pose([(0,p),(1,p),(2.1,p)]))
        self.assertFalse(stable_pose([(0,p),(1,p),(2.1,{**p,'x_m':.5})]))

    def test_progress_watchdog_accepts_real_progress_and_expires_without_it(self):
        watch=ProgressWatchdog(100,20,now=0)
        watch.observe(3,1);watch.observe(2.99,10)
        self.assertIsNone(watch.reason(20));self.assertEqual(watch.reason(22),'导航长时间没有进展')
        watch.observe(2.95,22);self.assertIsNone(watch.reason(23))
        self.assertEqual(watch.reason(101),'导航单点运行超时')


if __name__=='__main__':unittest.main()
