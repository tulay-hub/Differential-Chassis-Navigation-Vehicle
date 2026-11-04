from io import BytesIO
import math
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from car_base.map_store import MapStore,MapConflict,read_gray_png
from car_base.navigation_data import map_resource


class MapStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.store=MapStore(self.temp.name)
        self.meta,self.png=map_resource(20,20,.1,[1,2,math.pi/2],'map',[0]*400)
        self.saved=self.store.save_snapshot('车间A',self.meta,self.png,'request_12345678')

    def test_save_is_persistent_and_idempotent(self):
        again=self.store.save_snapshot('车间A',self.meta,self.png,'request_12345678')
        self.assertEqual(again['id'],self.saved['id']);self.assertEqual(len(self.store.list()),1)
        self.assertEqual(MapStore(self.temp.name).get(self.saved['id'])['name'],'车间A')

    def test_rotated_world_brush_keeps_previous_revision(self):
        changed=self.store.edit(self.saved['id'],1,[{'x_m':.45,'y_m':2.55,'radius_m':.08,'kind':'occupied'}])
        self.assertEqual(changed['revision'],2)
        self.assertEqual(self.store.image(self.saved['id'],1),self.png)
        _,_,pixels=read_gray_png(self.store.image(self.saved['id'],2))
        self.assertEqual(pixels[(20-1-5)*20+5],0)
        with self.assertRaises(MapConflict):self.store.edit(self.saved['id'],1,[{'x_m':0,'y_m':3,'radius_m':.1,'kind':'free'}])

    def test_points_are_bound_to_map_and_tasks_become_review_required(self):
        point=self.store.save_waypoint({'map_id':self.saved['id'],'map_revision':1,'name':'工作站A','x_m':.5,'y_m':2.5,'yaw_rad':None})
        self.store.save_task({'map_id':self.saved['id'],'map_revision':1,'name':'循环巡检','waypoint_ids':[point['id']],'loops':0})
        self.assertFalse(self.store.tasks(self.saved['id'])[0]['execution_enabled'])
        self.assertFalse(self.store.tasks(self.saved['id'])[0]['needs_review'])
        self.store.edit(self.saved['id'],1,[{'x_m':.5,'y_m':2.5,'radius_m':.1,'kind':'unknown'}])
        self.assertTrue(self.store.tasks(self.saved['id'])[0]['needs_review'])

    def test_cross_map_and_nonfinite_coordinates_rejected(self):
        second=self.store.save_snapshot('B',self.meta,self.png)
        point=self.store.save_waypoint({'map_id':self.saved['id'],'map_revision':1,'name':'A','x_m':.5,'y_m':2.5})
        with self.assertRaises(ValueError):self.store.save_task({'map_id':second['id'],'map_revision':1,'name':'错误任务','waypoint_ids':[point['id']]})
        with self.assertRaises(ValueError):self.store.save_waypoint({'map_id':self.saved['id'],'map_revision':1,'name':'错误点','x_m':float('nan'),'y_m':0})

    def test_archive_keeps_task_but_marks_it_for_review(self):
        point=self.store.save_waypoint({'map_id':self.saved['id'],'map_revision':1,'name':'A','x_m':.5,'y_m':2.5})
        self.store.save_task({'map_id':self.saved['id'],'map_revision':1,'name':'任务','waypoint_ids':[point['id']]})
        self.store.archive_waypoint(self.saved['id'],point['id']);self.assertEqual(self.store.waypoints(self.saved['id']),[])
        self.assertTrue(self.store.tasks(self.saved['id'])[0]['needs_review'])

    def test_export_contains_ros_map_and_workspace(self):
        data=self.store.export(self.saved['id'])
        with zipfile.ZipFile(BytesIO(data)) as archive:
            self.assertEqual(set(archive.namelist()),{'map.png','map.yaml','workspace.json'})
            self.assertIn(b'resolution:',archive.read('map.yaml'))
            self.assertEqual(archive.read('map.png'),self.png)


if __name__=='__main__':unittest.main()
