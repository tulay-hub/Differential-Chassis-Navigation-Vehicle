"""Test the actual ROS adapter method without requiring a ROS installation."""
import ast,json,threading,types,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
FOLDER=ROOT/'diagnostics/2026-11-03/bridge_status_1s'
class BridgeStatusAgeTests(unittest.TestCase):
 def adapters(self,age,source='bridge-source'):
  for path in [ROOT/'car_base/h7_ros_adapter.py',FOLDER/'candidate/h7_ros_adapter.py']:
   tree=ast.parse(path.read_text());cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='H7RosAdapter');method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='bridge_identity')
   namespace={'time':types.SimpleNamespace(monotonic=lambda:age)};exec(compile(ast.Module(body=[method],type_ignores=[]),str(path),'exec'),namespace)
   bridge=types.SimpleNamespace(guard=threading.RLock(),bridge_received=0.,bridge_source=source)
   yield path,namespace['bridge_identity'](bridge)
 def test_previous_half_second_failures_are_within_new_window(self):
  for age in [.500001,.5026682660027291,.5259262549989216]:
   for path,value in self.adapters(age):
    with self.subTest(path=str(path),age=age):self.assertEqual(value['source_id'],'bridge-source');self.assertEqual(value['age_s'],age)
 def test_one_second_is_inclusive(self):
  for age in [0.,.1,.999999,1.]:
   for path,value in self.adapters(age):
    with self.subTest(path=str(path),age=age):self.assertEqual(value['source_id'],'bridge-source')
 def test_expired_bridge_is_still_rejected(self):
  for age in [1.000001,1.5,5.]:
   for path,value in self.adapters(age):
    with self.subTest(path=str(path),age=age):self.assertIsNone(value['source_id']);self.assertEqual(value['age_s'],age)
 def test_missing_bridge_is_never_enabled(self):
  for path,value in self.adapters(.1,None):
   with self.subTest(path=str(path)):self.assertIsNone(value['source_id']);self.assertIsNone(value['age_s'])
 def test_production_candidate_only_changes_requested_threshold(self):
  baseline=json.loads((FOLDER/'baseline.json').read_text());text=next(iter(baseline['files'].values()))['text'];expected=text.replace("'source_id':self.bridge_source if age<=.5 else None","'source_id':self.bridge_source if age<=1.0 else None",1)
  self.assertEqual((FOLDER/'candidate/h7_ros_adapter.py').read_text(),expected)
if __name__=='__main__':unittest.main()
