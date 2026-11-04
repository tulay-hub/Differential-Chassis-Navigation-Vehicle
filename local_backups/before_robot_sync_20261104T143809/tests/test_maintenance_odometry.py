import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest

from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.ipc import restore_maintenance_odometry
from car_base.model import Geometry,load_config

class MaintenanceOdometryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cfg=load_config(Path(__file__).resolve().parents[1]/'config/base_controller.json')
        self.cfg['socket']=self.tmp.name+'/base.sock'
        self.hw=SimulatedHardware(self.cfg,Geometry.from_config(self.cfg))
        self.c=BaseController(self.cfg,self.hw,True);self.c.tick(time.monotonic())
        self.path=Path(self.cfg['socket']+'.maintenance-odom.json')
        self.state=self.c.snapshot(time.monotonic())
        self.state['odometry'].update(x_m=2,y_m=3,yaw_rad=.4,unwrapped_yaw_rad=.4,distance_total_m=43)

    def write(self):
        self.path.write_text(json.dumps({'config_sha256':hashlib.sha256(json.dumps(self.cfg,sort_keys=True).encode()).hexdigest(),'status':self.state}))
        self.path.chmod(0o600)

    def test_pose_only_restored_once_without_motion_or_enable(self):
        self.write();self.assertTrue(restore_maintenance_odometry(self.c,self.cfg))
        self.assertEqual(self.c.odom.x,2);self.assertEqual(self.c.odom.distance_total,43)
        self.assertFalse(self.c.enabled);self.assertIsNone(self.c.owner)
        self.assertEqual(self.hw.enable_calls,0);self.assertFalse(self.path.exists())
        self.assertFalse(restore_maintenance_odometry(self.c,self.cfg))

    def test_changed_encoder_rejects_pose_restoration(self):
        self.state['feedback']['encoder_left_counts']+=1;self.write()
        with self.assertRaisesRegex(ValueError,'编码器'):restore_maintenance_odometry(self.c,self.cfg)
        self.assertEqual(self.c.odom.x,0);self.assertFalse(self.c.enabled)

    def test_running_snapshot_and_public_permissions_rejected(self):
        self.state['state']='RUNNING';self.write()
        with self.assertRaisesRegex(ValueError,'停稳'):restore_maintenance_odometry(self.c,self.cfg)
        self.state['state']='DISABLED';self.write();self.path.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'权限'):restore_maintenance_odometry(self.c,self.cfg)
