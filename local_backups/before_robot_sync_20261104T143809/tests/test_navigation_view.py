import importlib.util
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import time
from types import SimpleNamespace as S
import unittest
from unittest.mock import patch
import zlib

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from car_base.navigation_data import NavigationCache,map_resource,project_xy,sample_pointcloud,diagnostic_level,summarize_diagnostics


def sample(now):
    return {'schema_version':1,'generated_mono_s':now,'map':{'version':'a'*64},
            'pose':{'x_m':1,'y_m':2,'yaw_rad':.5,'age_s':.02},
            'scan':{'points':[[1,2]],'age_s':.04},
            'checks':[{'id':key,'label':key,'ok':True,**({'age_s':.02} if key!='map' else {})}
                      for key in ['fusion','odom','odom_tf','localization','map','scan']]}


class NavigationViewTests(unittest.TestCase):
    def test_humble_byte_diagnostic_levels_are_normalized(self):
        for value,expected in [(b'\x00',0),(b'\x01',1),(b'\x02',2),(b'\x03',3),(0,0),(1,1),(3,3)]:
            self.assertEqual(diagnostic_level(value),expected)
        msg=S(status=[S(name='lidar',level=b'\x01',message='warn',values=[S(key='age',value='0.1')])])
        self.assertEqual(summarize_diagnostics(msg)['statuses'][0]['level'],1)
        for value in (b'',b'\x00\x01',b'\x04',True,1.0,'1'):
            with self.assertRaises(ValueError):diagnostic_level(value)

    def test_pointcloud_preserves_xyz_and_respects_row_padding(self):
        fields=[S(name=name,offset=i*4,datatype=7) for i,name in enumerate(['x','y','z'])]
        data=struct.pack('>fff',1,2,3)+b'padding!'+struct.pack('>fff',4,5,6)+b'padding!'
        msg=S(fields=fields,width=1,height=2,point_step=12,row_step=20,is_bigendian=True,data=data)
        self.assertEqual(sample_pointcloud(msg,10),[[1,2,3],[4,5,6]])
        self.assertEqual(len(sample_pointcloud(msg,1)),1)

    def test_pointcloud_transform_and_invalid_data(self):
        fields=[S(name=name,offset=i*4,datatype=7) for i,name in enumerate(['x','y','z'])]
        msg=S(fields=fields,width=2,height=1,point_step=12,row_step=24,is_bigendian=False,data=struct.pack('<6f',1,0,2,float('nan'),0,0))
        t=S(translation=S(x=2,y=3,z=4),rotation=S(x=0,y=0,z=math.sqrt(.5),w=math.sqrt(.5)))
        self.assertEqual(sample_pointcloud(msg,10,t),[[2,4,6]])
        msg.data=b'bad'
        with self.assertRaises(ValueError):sample_pointcloud(msg,10)

    def test_image_row_direction_and_unknown_cells(self):
        meta,png=map_resource(2,2,.05,[1,2,math.pi/2],'map',[-1,0,100,50])
        data=b'';offset=8
        while offset<len(png):
            length=struct.unpack('!I',png[offset:offset+4])[0];kind=png[offset+4:offset+8]
            if kind==b'IDAT':data+=png[offset+8:offset+8+length]
            offset+=length+12
        self.assertEqual(zlib.decompress(data),bytes([0,0,128,0,205,255]))
        self.assertEqual(meta['origin']['yaw_rad'],math.pi/2)
        other,_=map_resource(2,2,.05,[1,2,0],'map',[-1,0,100,50])
        self.assertNotEqual(meta['version'],other['version'])

    def test_invalid_grid_rejected(self):
        for width,height,res,origin,cells in [(0,1,.1,[0,0,0],[]),(1,1,0,[0,0,0],[0]),
                (1,1,.1,[float('nan'),0,0],[0]),(1,1,.1,[0,0,0],[101]),(2,2,.1,[0,0,0],[0])]:
            with self.assertRaises(ValueError):map_resource(width,height,res,origin,'map',cells)

    def test_scan_uses_rigid_transform(self):
        t=S(translation=S(x=1,y=2,z=0),rotation=S(x=0,y=0,z=math.sqrt(.5),w=math.sqrt(.5)))
        x,y=project_xy(2,0,t);self.assertAlmostEqual(x,1);self.assertAlmostEqual(y,4)

    def test_fresh_cache_is_read_only_even_when_data_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,'status.json').write_text(json.dumps(sample(100)))
            value=NavigationCache(folder).snapshot(True,now=100.1)
            self.assertTrue(value['data_ready']);self.assertFalse(value['navigation_ready'])
            self.assertFalse(value['execution_enabled']);self.assertAlmostEqual(value['pose']['age_s'],.12)

    def test_expired_pose_removed_but_map_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,'status.json').write_text(json.dumps(sample(100)))
            value=NavigationCache(folder).snapshot(now=102)
            self.assertFalse(value['available']);self.assertIsNone(value['pose']);self.assertIsNone(value['scan'])
            self.assertIsNotNone(value['map']);self.assertFalse(value['data_ready'])

    def test_atomic_update_during_read_does_not_reject_fresh_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder,'status.json');path.write_text(json.dumps(sample(99.9)))
            clock=[100.0];read_text=Path.read_text
            def update_during_read(target,*args,**kwargs):
                if target==path:
                    replacement=Path(folder,'next.json')
                    replacement.write_text(json.dumps(sample(100.001)))
                    replacement.replace(path);clock[0]=100.002
                return read_text(target,*args,**kwargs)
            with patch.object(Path,'read_text',update_during_read),patch('car_base.navigation_data.time.monotonic',side_effect=lambda:clock[0]):
                result=NavigationCache(folder).snapshot()
            self.assertTrue(result['available']);self.assertTrue(result['data_ready'])
            self.assertAlmostEqual(result['bridge_age_s'],.001)

    def test_read_time_staleness_and_future_snapshots_remain_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder,'status.json')
            for generated,completed in [(100,102),(102,100)]:
                path.write_text(json.dumps(sample(generated)))
                with patch('car_base.navigation_data.time.monotonic',return_value=completed):
                    result=NavigationCache(folder).snapshot()
                self.assertFalse(result['available']);self.assertFalse(result['data_ready'])

    def test_explicit_time_is_preserved_and_read_error_is_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder,'status.json');path.write_text(json.dumps(sample(100)))
            with patch('car_base.navigation_data.time.monotonic',side_effect=AssertionError('explicit clock must be used')):
                self.assertTrue(NavigationCache(folder).snapshot(now=100.1)['data_ready'])
            path.write_text('invalid-json')
            result=NavigationCache(folder).snapshot()
            self.assertFalse(result['available']);self.assertIn('JSONDecodeError',result['error'])

    def test_compact_scan_preserves_freshness_and_default_api(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder,'status.json');path.write_text(json.dumps(sample(100)))
            cache=NavigationCache(folder)
            compact=cache.snapshot(now=100.1,include_scan_points=False)
            self.assertNotIn('points',compact['scan']);self.assertEqual(compact['scan']['point_count'],1)
            self.assertTrue(compact['data_ready'])
            self.assertEqual(cache.snapshot(now=100.1)['scan']['points'],[[1,2]])
            self.assertIsNone(cache.snapshot(now=101,include_scan_points=False)['scan'])

    def test_individual_feedback_expiry_blocks_readiness(self):
        with tempfile.TemporaryDirectory() as folder:
            v=sample(100);v['checks'][0]['age_s']=.8;v['checks'][0]['max_age_s']=1.5
            Path(folder,'status.json').write_text(json.dumps(v))
            self.assertTrue(NavigationCache(folder).snapshot(now=100.1)['data_ready'])
            v['pose']['age_s']=.6;Path(folder,'status.json').write_text(json.dumps(v))
            self.assertIsNone(NavigationCache(folder).snapshot(now=100.1)['pose'])
            v=sample(100);v['scan']=None;Path(folder,'status.json').write_text(json.dumps(v))
            self.assertFalse(NavigationCache(folder).snapshot(now=100.1)['data_ready'])

    def test_raw_encoder_does_not_require_old_imu_fusion(self):
        with tempfile.TemporaryDirectory() as folder:
            v=sample(100);v['odom_source']='raw_encoder';v['checks'][0]['ok']=False
            Path(folder,'status.json').write_text(json.dumps(v))
            value=NavigationCache(folder).snapshot(now=100.1)
            self.assertTrue(value['data_ready']);self.assertTrue(value['checks'][1]['optional'])
            self.assertNotIn('fusion未就绪',value['reasons'])
            self.assertFalse(value['navigation_ready']);self.assertFalse(value['execution_enabled'])

    def test_one_hz_lidar_diagnostic_has_independent_freshness_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            v=sample(100);v['checks'].append({'id':'lidar_diagnostics','label':'雷达诊断','ok':True,'optional':True,'age_s':.7,'max_age_s':3.0})
            Path(folder,'status.json').write_text(json.dumps(v));cache=NavigationCache(folder)
            self.assertTrue(next(r for r in cache.snapshot(now=100.2)['checks'] if r['id']=='lidar_diagnostics')['ok'])
            self.assertFalse(next(r for r in cache.snapshot(now=103)['checks'] if r['id']=='lidar_diagnostics')['ok'])

    def test_wrong_or_duplicate_odom_source_blocks_raw_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            v=sample(100);v['odom_source']='raw_encoder'
            next(r for r in v['checks'] if r['id']=='odom')['ok']=False
            Path(folder,'status.json').write_text(json.dumps(v))
            self.assertFalse(NavigationCache(folder).snapshot(now=100.1)['data_ready'])
            v['odom_source']='unexpected';Path(folder,'status.json').write_text(json.dumps(v))
            self.assertFalse(NavigationCache(folder).snapshot(now=100.1)['data_ready'])

    def test_future_localization_tf_and_stale_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            v=sample(100);v['odom_source']='raw_encoder'
            tf=next(r for r in v['checks'] if r['id']=='localization');tf.update(age_s=-.3,max_future_s=.5)
            v['lifecycle']={'amcl':{'id':3,'label':'active','age_s':.1}}
            v['actions']={'navigate_to_pose':True}
            Path(folder,'status.json').write_text(json.dumps(v));cache=NavigationCache(folder)
            self.assertTrue(cache.snapshot(now=100.1)['data_ready'])
            stale=cache.snapshot(now=102);self.assertEqual(stale['lifecycle'],{});self.assertEqual(stale['actions'],{})

    def test_input_readiness_expires_even_without_a_map(self):
        with tempfile.TemporaryDirectory() as folder:
            v=sample(100);v['map']=None;v['pose']=None;v['scan']=None;v['odom_source']='raw_encoder'
            v['inputs']={name:{'ok':True,'age_s':.05} for name in ('odom','odom_tf','scan')}
            Path(folder,'status.json').write_text(json.dumps(v));cache=NavigationCache(folder)
            self.assertTrue(all(item['ok'] for item in cache.snapshot(now=100.1)['inputs'].values()))
            self.assertFalse(any(item['ok'] for item in cache.snapshot(now=101)['inputs'].values()))

    def test_invalid_cache_and_path_are_not_trusted(self):
        with tempfile.TemporaryDirectory() as folder:
            cache=NavigationCache(folder)
            for text in ['{"generated_mono_s":NaN,"schema_version":1}','{}','not-json']:
                Path(folder,'status.json').write_text(text);self.assertFalse(cache.snapshot()['available'])
            with self.assertRaises(ValueError):cache.image('../status.json')
            Path(folder,'status.json').write_text(json.dumps(sample(100)))
            self.assertFalse(cache.snapshot(now=1)['available'])


class FusionWatchdogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location('fusion_watchdog',ROOT/'integration/encoder_imu_fusion/scripts/fusion_watchdog.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);cls.Watchdog=module.InputWatchdog

    def test_fresh_inputs_allow_output_and_short_staleness_blocks_it(self):
        w=self.Watchdog();self.assertFalse(w.state(0)['healthy'])
        w.observe('wheel',0);w.observe('imu',0);self.assertTrue(w.state(.1)['healthy'])
        w.mark_output();self.assertFalse(w.state(.3)['healthy']);self.assertFalse(w.state(.3)['restart_required'])

    def test_gap_cannot_be_hidden_by_callback_recovery(self):
        w=self.Watchdog();w.observe('wheel',0);w.observe('imu',0);w.mark_output()
        w.observe('wheel',2.1);w.observe('imu',2.1)
        self.assertTrue(w.state(2.1)['restart_required']);self.assertFalse(w.state(2.1)['healthy'])

    def test_watchdog_latches_even_without_callbacks_and_never_auto_clears(self):
        w=self.Watchdog();w.observe('wheel',0);w.observe('imu',0);w.mark_output()
        self.assertTrue(w.state(2.1)['restart_required'])
        for i in range(10):w.observe('wheel',3+i*.01);w.observe('imu',3+i*.01)
        self.assertFalse(w.state(3.1)['healthy'])


if __name__=='__main__':unittest.main()
