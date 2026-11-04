import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from car_base.model import load_config
from car_base.web_server import WebApp


class SupervisionTests(unittest.TestCase):
    def setUp(self):
        self.app=WebApp(load_config(ROOT/'config/base_controller.json'),{})
        self.status={'allow_motion':True,'motion_profile':None,'feedback_age_s':.01,
                     'state':'DISABLED','owner':None,'odometry':{'x_m':0,'y_m':0,'yaw_rad':0}}
        self.app.read_status=Mock(return_value=self.status)
        self.app.latest=copy.deepcopy(self.status);self.app.updated=100
        self.target={'x_m':.4,'y_m':0}

    def test_invalid_timeout_is_rejected_before_any_base_access(self):
        for value in (0,.1,31,True,'3',float('nan'),float('inf')):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.app.acquire('test',target=self.target,supervision_timeout_s=value)
        self.app.read_status.assert_not_called()

    def test_manual_control_cannot_change_task_supervision(self):
        with self.assertRaisesRegex(ValueError,'仅适用于'):
            self.app.acquire('test',supervision_timeout_s=5)
        self.app.read_status.assert_not_called()

    def test_default_and_metadata_are_five_seconds(self):
        with patch('car_base.web_server.Client'):
            grant=self.app.acquire('test',target=self.target)
        self.assertEqual(grant['supervision_timeout_s'],5)
        self.assertEqual(self.app.lease['supervision_timeout_s'],5)
        self.assertEqual(self.app.metadata()['point_supervision_timeout_max_s'],30)

    def test_web_point_limit_is_five_metres_without_changing_base_limit(self):
        self.assertEqual(self.app.metadata()['max_point_distance_m'],5)
        self.assertEqual(self.app.cfg['limits']['distance_m'],1)
        with patch('car_base.web_server.Client'):
            self.app.acquire('test',target={'x_m':5,'y_m':0})
        self.app.lease=None
        with self.assertRaisesRegex(ValueError,'不能超过5'):
            self.app.acquire('test',target={'x_m':5.001,'y_m':0})

    def test_route_closure_limit_is_five_metres(self):
        with patch('car_base.web_server.Client'):
            self.app.acquire('test',route=[{'x_m':0,'y_m':0},{'x_m':5,'y_m':0}],loops=2)
        self.app.lease=None
        with self.assertRaisesRegex(ValueError,'闭合.*5'):
            self.app.acquire('test',route=[{'x_m':0,'y_m':0},{'x_m':4,'y_m':0},{'x_m':8,'y_m':0}],loops=2)

    def test_selected_timeout_belongs_to_the_task_and_duplicates_do_not_renew(self):
        with patch('car_base.web_server.Client'),patch('car_base.web_server.time.monotonic',return_value=100):
            grant=self.app.acquire('test',target=self.target,supervision_timeout_s=3)
        request={**grant,'sequence':0,'linear_mps':.02,'angular_radps':.08,
                 'linear_accel_mps2':.12,'angular_accel_radps2':.4}
        with patch('car_base.web_server.time.monotonic',return_value=100.2):
            self.app.point_request('test',request,start=True)
        self.assertAlmostEqual(self.app.lease['deadline'],103.2)
        with patch('car_base.web_server.time.monotonic',return_value=101.5):
            self.app.point_request('test',request)
        self.assertAlmostEqual(self.app.lease['deadline'],103.2)
        with patch('car_base.web_server.time.monotonic',return_value=101.6):
            self.app.point_request('test',{**request,'sequence':1,'supervision_timeout_s':30})
        self.assertAlmostEqual(self.app.lease['deadline'],104.6)
        self.assertEqual(self.app.lease['supervision_timeout_s'],3)


if __name__=='__main__':unittest.main()
