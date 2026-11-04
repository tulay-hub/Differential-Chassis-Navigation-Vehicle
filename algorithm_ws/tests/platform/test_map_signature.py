from array import array
from types import SimpleNamespace as NS
import unittest
from h7_telemetry.view import map_signature

class SignatureTests(unittest.TestCase):
    def message(self):
        return NS(header=NS(frame_id='map'), data=array('b', [-1, 0, 100, 0]),
                  info=NS(width=2,height=2,resolution=.05,
                          origin=NS(position=NS(x=0.,y=0.),orientation=NS(x=0.,y=0.,z=0.,w=1.))))
    def test_equal_maps_share_signature_without_storing_grid_copy(self):
        signature=map_signature(self.message(),'publisher-a')
        self.assertEqual(signature,map_signature(self.message(),'publisher-a'))
        self.assertEqual(len(signature[-1]),32)
    def test_cell_changes_invalidate_cached_map(self):
        a=self.message();b=self.message();b.data[1]=100
        self.assertNotEqual(map_signature(a,'a'),map_signature(b,'a'))
    def test_publisher_and_frame_changes_invalidate_cache(self):
        a=self.message();b=self.message();b.header.frame_id='other'
        self.assertNotEqual(map_signature(a,'a'),map_signature(a,'b'))
        self.assertNotEqual(map_signature(a,'a'),map_signature(b,'a'))

if __name__=='__main__':unittest.main()

