from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from car_base.map_store import MapStore,MapWorkspaceAPI,MapConflict
from car_base.navigation_data import map_resource

class MappingCaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name);self.store=MapStore(self.folder/'workspace',self.folder/'maps')
        self.meta,self.png=map_resource(20,10,.05,[1,2,.2],'map',[0]*200)
        self.current=self.meta;self.live_image=True
        def image(version):
            if not self.live_image:raise FileNotFoundError('live cache evicted')
            return self.png
        self.navigation=SimpleNamespace(snapshot=lambda:{'map':self.current},image=image)
        self.api=MapWorkspaceAPI(self.store,self.navigation)

    def test_stop_and_refresh_keep_complete_map_without_ros_cache(self):
        capture=self.api.write('/api/v1/mapping/capture',{})[1]['capture']
        self.assertEqual(self.store.list(),[])
        self.current=None;self.live_image=False
        reloaded=MapWorkspaceAPI(MapStore(self.folder/'workspace',self.folder/'maps'),self.navigation)
        self.assertEqual(reloaded.read('/api/v1/mapping/captures/latest',{})[1]['capture']['id'],capture['id'])
        result=reloaded.write('/api/v1/maps',{'name':'停止后保存','source_capture_id':capture['id'],
            'source_version':self.meta['version'],'request_id':'after_stop_save_01'})[1]['map']
        self.assertEqual(reloaded.store.image(result['id']),self.png)
        for kind in ('pgm','png','yaml'):self.assertTrue(Path(reloaded.store.artifact_paths(result['id'],1)[kind]).is_file())
        self.assertIsNone(reloaded.captures.latest())

    def test_new_live_map_does_not_replace_selected_capture(self):
        capture=self.api.capture_current();self.current={**self.meta,'version':'f'*64}
        saved=self.api.write('/api/v1/maps',{'name':'固定旧结果','source_capture_id':capture['id'],'source_version':self.meta['version']})[1]['map']
        self.assertEqual(saved['source_version'],self.meta['version'])
        with self.assertRaises(MapConflict):
            self.api.write('/api/v1/maps',{'name':'错误来源','source_capture_id':capture['id'],'source_version':'f'*64})

    def test_tampered_image_and_invalid_capture_id_are_rejected(self):
        capture=self.api.capture_current();image=self.api.captures.folder/(capture['id']+'.png');image.write_bytes(self.png+b'corrupt')
        with self.assertRaisesRegex(ValueError,'校验失败'):self.api.captures.read(capture['id'])
        self.assertIsNone(self.api.captures.latest())
        for identity in ('../../etc/passwd','x'*32):
            with self.assertRaises(ValueError):self.api.captures.read(identity)

    def test_duplicate_name_retains_pending_result_for_retry(self):
        capture=self.api.capture_current();self.store.save_snapshot('已有地图',self.meta,self.png)
        with self.assertRaises(MapConflict):self.api.write('/api/v1/maps',{'name':'已有地图','source_capture_id':capture['id'],'source_version':self.meta['version']})
        self.assertEqual(self.api.captures.latest()['id'],capture['id'])

    def test_missing_map_does_not_create_a_false_capture(self):
        self.current=None
        with self.assertRaisesRegex(ValueError,'尚未收到'):self.api.capture_current()
        self.assertIsNone(self.api.captures.latest())
