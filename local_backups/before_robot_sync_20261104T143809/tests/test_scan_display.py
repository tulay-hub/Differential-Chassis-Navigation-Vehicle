import json
import math
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as S
import unittest
from car_base.navigation_data import sample_scan_points,NavigationCache


class ScanDisplayTests(unittest.TestCase):
    def scan(self,ranges):return S(ranges=ranges,angle_min=0.,angle_increment=math.pi/2,range_min=.5,range_max=3.)

    def test_invalid_ranges_do_not_shift_the_valid_beam_angles(self):
        points=sample_scan_points(self.scan([1.,float('inf'),float('nan'),.2,4.,2.]),2000)
        self.assertEqual(points,[[1.,0.,0.],[0.,2.,0.]])

    def test_downsample_limit_and_full_extrinsic_rotation(self):
        transform=S(rotation=S(x=0.,y=math.sqrt(.5),z=0.,w=math.sqrt(.5)),translation=S(x=1.,y=2.,z=3.))
        self.assertEqual(sample_scan_points(self.scan([1.,1.]),1,transform),[[1.,2.,2.]])

    def test_invalid_scan_metadata_rejected(self):
        scan=self.scan([1.,1.]);scan.angle_increment=0
        with self.assertRaises(ValueError):sample_scan_points(scan,2000)
        with self.assertRaises(ValueError):sample_scan_points(self.scan([1.]),0)

    def test_empty_received_scan_is_distinct_from_missing_or_stale_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'cloud.json';data={'generated_mono_s':time.monotonic(),'age_s':.01,'points':[],'kind':'laser_scan_2d','beam_count':720,'sources':['/scan_merged']}
            path.write_text(json.dumps(data));cache=NavigationCache(directory);self.assertTrue(cache.pointcloud()['available'])
            data['generated_mono_s']-=2;path.write_text(json.dumps(data));self.assertFalse(cache.pointcloud()['available'])


if __name__=='__main__':unittest.main()
