"""Deployment guard must never start a second odometry/TF publisher."""
import importlib.util
from pathlib import Path
import unittest

path=Path(__file__).resolve().parents[1]/'diagnostics/2026-10-29/map_overlay_repair/deploy_candidate.py'
spec=importlib.util.spec_from_file_location('map_overlay_deployment_guard',path)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class EncoderDeploymentGuardTests(unittest.TestCase):
    def test_inactive_without_publishers_can_be_recovered(self):
        self.assertTrue(module.validate_encoder_publisher('inactive','Publisher count: 0\n'))

    def test_running_unique_encoder_is_preserved(self):
        self.assertFalse(module.validate_encoder_publisher('active','Publisher count: 1\nNode name: raw_encoder_odom\n'))

    def test_conflicting_or_failed_source_is_never_started(self):
        for state,publishers in [('inactive','Publisher count: 1\nNode name: raw_encoder_odom\n'),
                ('active','Publisher count: 1\nNode name: ekf\n'),('active','Publisher count: 2\nNode name: raw_encoder_odom\n'),
                ('failed','Publisher count: 0\n')]:
            with self.subTest(state=state,publishers=publishers):
                with self.assertRaises(RuntimeError):module.validate_encoder_publisher(state,publishers)
