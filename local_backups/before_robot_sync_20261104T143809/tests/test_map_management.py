from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from car_base.map_store import MapStore,MapConflict
from car_base.navigation_data import map_resource


class MapManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=MapStore(self.temp.name);self.meta,self.png=map_resource(20,20,.1,[0,0,0],'map',[0]*400)
        self.map=self.store.save_snapshot('车间',self.meta,self.png)

    def task(self,name='巡检'):
        points=self.store.waypoints(self.map['id'])
        p=points[0] if points else self.store.save_waypoint({'map_id':self.map['id'],'map_revision':1,'name':'点','x_m':.5,'y_m':.5,'yaw_rad':None})
        return self.store.save_task({'map_id':self.map['id'],'map_revision':1,'name':name,'waypoint_ids':[p['id']]})

    def test_archive_restore_keeps_versions_points_tasks_and_image(self):
        tid=self.task();identity=self.map['id'];self.store.archive_map(identity,1)
        self.assertEqual(self.store.list(),[]);self.assertEqual(self.store.list(True)[0]['id'],identity)
        with self.assertRaisesRegex(ValueError,'回收站'):self.store.get(identity)
        self.store.restore_map(identity)
        self.assertEqual(self.store.image(identity),self.png);self.assertEqual(self.store.tasks(identity)[0]['id'],tid)
        self.assertEqual(len(self.store.waypoints(identity)),1)

    def test_normalized_map_names_and_restore_conflicts(self):
        self.store.save_snapshot('ＡＧＶ  A',self.meta,self.png)
        for name in ['agv a',' AGV   A ']:
            with self.assertRaises(MapConflict):self.store.save_snapshot(name,self.meta,self.png)
        self.store.archive_map(self.map['id'],1);self.store.save_snapshot('车间',self.meta,self.png)
        with self.assertRaises(MapConflict):self.store.restore_map(self.map['id'])
        self.assertEqual(self.store.restore_map(self.map['id'],'车间旧版')['name'],'车间旧版')

    def test_task_names_are_map_scoped_and_restore_is_explicit(self):
        tid=self.task()
        with self.assertRaises(MapConflict):self.task(' 巡检 ')
        self.store.archive_task(self.map['id'],tid);self.assertEqual(self.store.tasks(self.map['id']),[])
        self.assertEqual(self.store.tasks(self.map['id'],True)[0]['id'],tid)
        self.task('巡检')
        with self.assertRaises(MapConflict):self.store.restore_task(self.map['id'],tid)
        self.store.restore_task(self.map['id'],tid,'巡检旧版');self.assertEqual(len(self.store.tasks(self.map['id'])),2)

    def test_stale_archive_does_not_hide_a_new_map_revision(self):
        self.store.edit(self.map['id'],1,[{'x_m':.5,'y_m':.5,'radius_m':.1,'kind':'occupied'}])
        with self.assertRaises(MapConflict):self.store.archive_map(self.map['id'],1)
        self.assertEqual(self.store.list()[0]['revision'],2)

    def test_separate_writers_cannot_create_duplicate_names(self):
        def save(name):
            try:return MapStore(self.temp.name).save_snapshot(name,self.meta,self.png)['id']
            except MapConflict:return None
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(save,['A G V','Ａ  Ｇ Ｖ']))
        self.assertEqual(sum(value is not None for value in results),1)

    def test_additive_schema_preserves_legacy_map_columns(self):
        path=Path(self.temp.name)/'workspace.sqlite3'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('DROP TABLE map_archives')
        restored=MapStore(self.temp.name);self.assertEqual(restored.image(self.map['id']),self.png)
        with closing(sqlite3.connect(path)) as db, db:self.assertEqual(len(db.execute('PRAGMA table_info(maps)').fetchall()),6)

    def test_coordinate_reference_survives_save_copy_and_edit(self):
        meta={**self.meta,'source_reference':'a'*64,'source_topic':'/cartographer/map'}
        saved=self.store.save_snapshot('带来源',meta,self.png)
        edited=self.store.edit(saved['id'],1,[{'x_m':.5,'y_m':.5,'radius_m':.1,'kind':'occupied'}])
        self.assertEqual(edited['source_reference'],'a'*64)
        copy=self.store.save_snapshot('带来源副本',edited,self.store.image(saved['id']))
        self.assertEqual(copy['source_reference'],'a'*64)


if __name__=='__main__':unittest.main()
