"""Durability and concurrent clients, using independent SQLite connections."""
import concurrent.futures
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
import uuid
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from car_base.map_store import MapStore,MapConflict
from car_base.navigation_data import map_resource

class WaypointConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=MapStore(self.temp.name)
        meta,png=map_resource(30,30,.1,[0,0,0],'map',[0]*900)
        self.map=self.store.save_snapshot('并发地图',meta,png)
        self.request={'map_id':self.map['id'],'map_revision':1,'name':'A','x_m':1.,'y_m':1.,'yaw_rad':None}
    def test_saved_point_and_token_survive_new_store(self):
        p=self.store.save_waypoint(self.request)
        self.assertEqual(MapStore(self.temp.name).waypoints(self.map['id']),[p])
        self.assertEqual(len(p['edit_token']),64)
    def race(self,automatic):
        stores=[MapStore(self.temp.name),MapStore(self.temp.name)];barrier=threading.Barrier(2)
        def submit(store):
            barrier.wait()
            try:return store.save_waypoint({**self.request,'id':uuid.uuid4().hex,'name':' Ａ ','auto_name':automatic})
            except MapConflict as error:return str(error)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(submit,stores))
    def test_explicit_names_are_unique_across_process_connections(self):
        result=self.race(False)
        self.assertEqual(sum(isinstance(x,dict) for x in result),1)
        self.assertTrue(any(isinstance(x,str) and '名称已存在' in x for x in result))
        self.assertEqual(len(self.store.waypoints(self.map['id'])),1)
        with self.assertRaises(MapConflict):self.store.save_waypoint(self.request)
    def test_automatic_names_are_allocated_atomically(self):
        result=self.race(True)
        self.assertEqual({x['name'] for x in result},{'任务点 1','任务点 2'})
    def test_stale_client_cannot_overwrite_or_resurrect(self):
        p=self.store.save_waypoint(self.request);request={**self.request,'id':p['id'],'expected_edit_token':p['edit_token'],'x_m':1.2}
        newer=self.store.save_waypoint(request)
        with self.assertRaisesRegex(MapConflict,'其他客户端'):self.store.save_waypoint({**request,'x_m':1.4})
        self.assertEqual(self.store.waypoints(self.map['id'])[0]['x'],1.2)
        self.assertEqual(self.store.save_waypoint(request),newer) # lost-response retry
        self.store.archive_waypoint(self.map['id'],p['id'])
        with self.assertRaisesRegex(MapConflict,'已被移除'):self.store.save_waypoint(request)
    def test_legacy_client_cannot_change_existing_point_without_token(self):
        p=self.store.save_waypoint(self.request)
        with self.assertRaises(MapConflict):self.store.save_waypoint({**self.request,'id':p['id'],'x_m':1.3})
        self.assertEqual(self.store.save_waypoint({**self.request,'id':p['id']}),p)
    def test_automatic_create_retry_reuses_id(self):
        req={**self.request,'id':uuid.uuid4().hex,'auto_name':True,'create_only':True}
        p=self.store.save_waypoint(req);self.assertEqual(self.store.save_waypoint(req),p)
        self.assertEqual(len(self.store.waypoints(self.map['id'])),1)
        with self.assertRaises(MapConflict):self.store.save_waypoint({**req,'x_m':2.})
    def test_existing_duplicates_remain_editable_by_id_and_can_be_renamed(self):
        p=self.store.save_waypoint(self.request);other=uuid.uuid4().hex
        with self.store.db() as db:db.execute('INSERT INTO waypoints VALUES(?,?,?,?,?,?,?,0)',(other,self.map['id'],'A',1.5,1.5,None,'navigation'))
        result=self.store.save_waypoint({**self.request,'id':p['id'],'expected_edit_token':p['edit_token'],'x_m':1.2})
        self.assertEqual(result['id'],p['id'])
        result=self.store.save_waypoint({**self.request,'id':p['id'],'name':'A 重新命名','expected_edit_token':result['edit_token']})
        self.assertEqual(result['name'],'A 重新命名');self.assertEqual(len(self.store.waypoints(self.map['id'])),2)
    def test_duplicate_name_allowed_on_another_map(self):
        self.store.save_waypoint(self.request)
        meta,png=map_resource(30,30,.1,[0,0,0],'map',[0]*900)
        other=self.store.save_snapshot('第二地图',meta,png)
        self.assertEqual(self.store.save_waypoint({**self.request,'map_id':other['id']})['name'],'A')

if __name__=='__main__':unittest.main()
