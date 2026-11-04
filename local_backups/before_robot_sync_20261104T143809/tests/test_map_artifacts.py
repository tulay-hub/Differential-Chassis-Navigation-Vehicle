from pathlib import Path
import tempfile
import unittest
from car_base.map_store import MapStore,MapConflict
from car_base.navigation_data import map_resource


class MapArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.folder=self.root/'db';self.output=self.root/'maps'
        self.meta,self.png=map_resource(3,2,.1,[1,2,.5],'map',[100,0,-1,0,-1,100])

    def test_ros_files_preserve_pixels_origin_and_relative_image_reference(self):
        store=MapStore(self.folder,self.output);m=store.save_snapshot('车间',self.meta,self.png,'artifact_save_01')
        self.assertTrue(m['files']['available'])
        pgm=Path(m['files']['pgm']);png=Path(m['files']['png']);yaml=Path(m['files']['yaml'])
        self.assertEqual(pgm.read_bytes(),b'P5\n3 2\n255\n'+bytes([255,205,0,0,255,205]))
        self.assertEqual(png.read_bytes(),self.png)
        text=yaml.read_text();self.assertIn('image: "'+pgm.name+'"',text);self.assertIn('origin: [1, 2, 0.5]',text)
        self.assertTrue((self.folder/'workspace.sqlite3').is_file())

    def test_retry_does_not_duplicate_files_or_change_timestamps(self):
        store=MapStore(self.folder,self.output);m=store.save_snapshot('A',self.meta,self.png,'artifact_retry_01')
        before={p.name:p.stat().st_mtime_ns for p in self.output.iterdir()}
        self.assertEqual(store.save_snapshot('A',self.meta,self.png,'artifact_retry_01')['id'],m['id'])
        self.assertEqual(before,{p.name:p.stat().st_mtime_ns for p in self.output.iterdir()})

    def test_edits_keep_old_files_and_rename_keeps_stable_file_paths(self):
        store=MapStore(self.folder,self.output);m=store.save_snapshot('A',self.meta,self.png)
        old=Path(m['files']['pgm']).read_bytes()
        edited=store.edit(m['id'],1,[{'x_m':1.02,'y_m':2.03,'radius_m':.05,'kind':'occupied'}])
        self.assertNotEqual(edited['files']['pgm'],m['files']['pgm']);self.assertEqual(Path(m['files']['pgm']).read_bytes(),old)
        renamed=store.rename(m['id'],'B');self.assertEqual(renamed['files'],edited['files'])
        self.assertEqual(store.sync_artifacts()['created_files'],[])

    def test_backfill_preserves_map_ids_points_tasks_and_existing_user_files(self):
        legacy=MapStore(self.folder);m=legacy.save_snapshot('test01',self.meta,self.png)
        p=legacy.save_waypoint({'map_id':m['id'],'map_revision':1,'name':'站点','x_m':1.02,'y_m':2.03})
        legacy.save_task({'map_id':m['id'],'map_revision':1,'name':'任务','waypoint_ids':[p['id']]})
        points,tasks=legacy.waypoints(m['id']),legacy.tasks(m['id'])
        self.output.mkdir();(self.output/'test01.yaml').write_text('operator map');(self.output/'test01.pgm').write_bytes(b'original image')
        new=MapStore(self.folder,self.output);report=new.sync_artifacts()
        self.assertEqual(report['versions'],1);self.assertEqual(len(report['created_files']),3)
        self.assertEqual(new.get(m['id'])['id'],m['id']);self.assertEqual(new.waypoints(m['id']),points);self.assertEqual(new.tasks(m['id']),tasks)
        self.assertEqual((self.output/'test01.yaml').read_text(),'operator map');self.assertEqual((self.output/'test01.pgm').read_bytes(),b'original image')

    def test_conflicting_generated_path_is_preserved_without_partial_files(self):
        legacy=MapStore(self.folder);m=legacy.save_snapshot('A',self.meta,self.png);store=MapStore(self.folder,self.output)
        paths=store.artifact_paths(m['id'],1);self.output.mkdir();Path(paths['yaml']).write_text('manual changes')
        with self.assertRaises(MapConflict):store.sync_artifacts()
        self.assertEqual(Path(paths['yaml']).read_text(),'manual changes');self.assertFalse(Path(paths['pgm']).exists());self.assertFalse(Path(paths['png']).exists())
        self.assertEqual(legacy.get(m['id'])['revision'],1)

    def test_write_failure_rolls_back_new_database_map(self):
        self.output.write_text('not a directory');store=MapStore(self.folder,self.output)
        with self.assertRaises(OSError):store.save_snapshot('A',self.meta,self.png)
        self.assertEqual(store.list(),[]);self.assertEqual(self.output.read_text(),'not a directory')


if __name__=='__main__':unittest.main()
