import json
from pathlib import Path
import tempfile
import unittest

from car_base.map_store import MapStore,read_gray_png
from car_base.ros_map_import import import_ros_map,list_ros_maps,_pgm

class RosMapImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.maps=self.root/'maps';self.maps.mkdir()
        self.store=MapStore(self.root/'db',self.maps)
        self.yaml=self.maps/'test05.yaml';self.image=self.maps/'test05.pgm'
        self.original=b'P5\n2 2\n255\n'+bytes([255,200,140,0]);self.image.write_bytes(self.original)
        self.yaml.write_text('image: test05.pgm\nmode: trinary\nresolution: 0.05\norigin: [-5.99, -6.4, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n')
    def test_import_preserves_original_threshold_semantics_and_files(self):
        self.assertEqual(list_ros_maps(self.maps),['test05.yaml'])
        saved=import_ros_map(self.store,'test05.yaml','原图','ros_import_test_01')
        width,height,pixels=read_gray_png(self.store.image(saved['id'],1))
        self.assertEqual((width,height),(2,2));self.assertEqual(list(pixels),[255,255,205,0])
        self.assertEqual(self.image.read_bytes(),self.original)
        self.assertEqual(saved['origin']['x_m'],-5.99);self.assertTrue(saved['files']['available'])
        self.assertEqual(import_ros_map(self.store,'test05.yaml','原图','ros_import_test_01')['id'],saved['id'])
        self.assertEqual(len(self.store.list()),1)
    def test_rejects_paths_symlinks_and_nontrinary(self):
        with self.assertRaises(ValueError):import_ros_map(self.store,'../test05.yaml','x','ros_import_test_02')
        self.image.unlink();self.image.symlink_to(self.root/'outside.pgm')
        with self.assertRaisesRegex(ValueError,'符号链接'):import_ros_map(self.store,'test05.yaml','x','ros_import_test_03')
        self.image.unlink();self.image.write_bytes(self.original)
        self.yaml.write_text(self.yaml.read_text().replace('mode: trinary','mode: scale'))
        with self.assertRaisesRegex(ValueError,'trinary'):import_ros_map(self.store,'test05.yaml','x','ros_import_test_04')
    def test_binary_first_pixel_whitespace_is_not_skipped(self):
        self.assertEqual(_pgm(b'P5\n2 1\n255\n'+bytes([10,32])),(2,1,bytes([10,32])))

if __name__=='__main__':unittest.main()
