import os
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import demo_mode
from demo_mode import (
    DemoApiError,
    DemoPoi,
    MoveTrackOption,
    PatrolController,
    PatrolPlan,
    Pose2D,
    RelocalizationArea,
    RobotDemoApiClient,
    build_go_home_payload,
    build_move_to_payload,
    build_recover_localization_payload,
    build_short_range_move_payload,
    format_curl_request,
    get_action_id,
    get_action_result,
    get_action_status,
    is_action_failed,
    is_action_success,
    parse_poi,
)
from virtual_track import TrackYawProfile


class DemoModePayloadTests(unittest.TestCase):
    def test_move_to_payload_uses_precise_flag(self):
        poi = DemoPoi(id="poi-a", name="展台A", pose=Pose2D(x=1.0, y=2.0, yaw=0.5))

        payload = build_move_to_payload(poi, mode=0, control_mode=2, speed_ratio=0.5)

        self.assertEqual(payload["action_name"], "slamtec.agent.actions.MoveToAction")
        self.assertEqual(payload["options"]["target"], {"x": 1.0, "y": 2.0})
        self.assertEqual(
            payload["options"]["move_options"],
            {
                "mode": 0,
                "control_mode": 2,
                "yaw": 0.5,
                "speed_ratio": 0.5,
                "flags": ["precise"],
            },
        )

    def test_go_home_payload_uses_go_home_action(self):
        payload = build_go_home_payload(mode=0, speed_ratio=0.5)

        self.assertEqual(payload["action_name"], "slamtec.agent.actions.GoHomeAction")
        self.assertEqual(payload["options"]["gohome_options"]["move_options"]["mode"], 0)
        self.assertEqual(payload["options"]["gohome_options"]["move_options"]["speed_ratio"], 0.5)

    def test_short_range_move_payload_uses_target_pose_and_precise_options(self):
        payload = build_short_range_move_payload(Pose2D(x=5.0, y=2.0, yaw=1.5707963))

        self.assertEqual(payload["action_name"], "slamtec.agent.actions.ShortRangeMoveAction")
        options = payload["options"]
        self.assertTrue(options["should_use_target_pose"])
        self.assertEqual(options["target_pose"], {"x": 5.0, "y": 2.0, "yaw": 1.5707963})
        self.assertEqual(options["direction"], 0)
        self.assertEqual(options["path_mode"], 1)
        self.assertEqual(options["collision_mode"], 4)
        self.assertAlmostEqual(options["linear_tolerance"], 0.02)
        self.assertAlmostEqual(options["lateral_tolerance"], 0.02)
        self.assertAlmostEqual(options["angular_tolerance"], 0.0174533)
        self.assertTrue(options["allow_final_yaw_correction"])

    def test_recover_localization_payload_uses_area(self):
        area = RelocalizationArea(x=8.0, y=3.0, width=4.0, height=4.0)

        payload = build_recover_localization_payload(area)

        self.assertEqual(payload["action_name"], "slamtec.agent.actions.RecoverLocalizationAction")
        self.assertEqual(payload["options"]["area"], {"x": 8.0, "y": 3.0, "width": 4.0, "height": 4.0})

    def test_recover_localization_payload_defaults_to_global_relocalization(self):
        payload = build_recover_localization_payload()

        self.assertEqual(payload["action_name"], "slamtec.agent.actions.RecoverLocalizationAction")
        self.assertEqual(payload["options"], {})

    def test_format_curl_request_redacts_sensitive_headers(self):
        curl = format_curl_request(
            "POST",
            "http://robot:1448/api/core/motion/v1/actions",
            {
                "accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": "Bearer secret",
            },
            '{\n  "action_name": "slamtec.agent.actions.MoveToAction"\n}',
        )

        self.assertIn("curl -X 'POST'", curl)
        self.assertIn("-H 'accept: application/json'", curl)
        self.assertIn("-H 'Authorization: <redacted>'", curl)
        self.assertIn("-d '{", curl)
        self.assertNotIn("Bearer secret", curl)

    def test_move_to_payload_supports_single_track_profile_override(self):
        poi = DemoPoi(id="poi-a", name="展台A", pose=Pose2D(x=1.2, y=0.8, yaw=0.0))
        option = MoveTrackOption(
            track_id=7,
            profile_override=TrackYawProfile(
                yaw_mode=2,
                hold_yaw=0.0,
                target_yaw=0.0,
                use_station_yaw=False,
            ),
        )

        payload = build_move_to_payload(
            poi,
            mode=1,
            control_mode=2,
            speed_ratio=0.3,
            track_option=option,
        )

        self.assertEqual(
            payload["options"]["track_option"],
            {
                "has_profile_override": True,
                "track_id": 7,
                "profile_override": {
                    "yaw_mode": 2,
                    "hold_yaw": 0.0,
                    "target_yaw": 0.0,
                    "use_station_yaw": False,
                },
            },
        )

    def test_track_override_rejects_non_strict_navigation(self):
        poi = DemoPoi(id="poi-a", name="展台A", pose=Pose2D(x=1.2, y=0.8, yaw=0.0))
        option = MoveTrackOption(track_id=7, profile_override=TrackYawProfile(yaw_mode=2))

        with self.assertRaisesRegex(ValueError, "mode=1"):
            build_move_to_payload(poi, mode=0, control_mode=2, track_option=option)

    def test_hold_yaw_override_requires_control_mode_two(self):
        poi = DemoPoi(id="poi-a", name="展台A", pose=Pose2D(x=1.2, y=0.8, yaw=0.0))
        option = MoveTrackOption(track_id=7, profile_override=TrackYawProfile(yaw_mode=2))

        with self.assertRaisesRegex(ValueError, "control_mode=2"):
            build_move_to_payload(poi, mode=1, control_mode=0, track_option=option)

    def test_patrol_plan_keeps_precise_alignment_off_by_default(self):
        poi = DemoPoi(id="poi-a", name="展台A", pose=Pose2D(x=1.0, y=2.0, yaw=0.5))

        plan = PatrolPlan(waypoints=[], rounds=1)
        enabled_plan = PatrolPlan(waypoints=[], rounds=1, precise_alignment=True, wait_after_arrival=True)

        self.assertFalse(plan.precise_alignment)
        self.assertFalse(plan.wait_after_arrival)
        self.assertTrue(enabled_plan.precise_alignment)
        self.assertTrue(enabled_plan.wait_after_arrival)
        self.assertEqual(poi.pose.yaw, 0.5)

    def test_parse_poi_reads_display_name_and_pose(self):
        poi = parse_poi(
            {
                "id": "poi-a",
                "pose": {"x": "1.2", "y": 3.4, "yaw": 1.57},
                "metadata": {"display_name": "展台A", "type": "demo"},
            }
        )

        self.assertIsNotNone(poi)
        assert poi is not None
        self.assertEqual(poi.name, "展台A")
        self.assertEqual(poi.poi_type, "demo")
        self.assertAlmostEqual(poi.pose.x, 1.2)
        self.assertAlmostEqual(poi.pose.yaw, 1.57)

    def test_delete_poi_uses_id_endpoint(self):
        class RecordingClient(RobotDemoApiClient):
            def __init__(self):
                super().__init__("http://robot:1448")
                self.calls = []

            def _request_json(self, method, path, payload=None, *, allow_empty=False, empty_body=False):
                self.calls.append((method, path, payload, allow_empty, empty_body))
                return None

        client = RecordingClient()

        self.assertTrue(client.delete_poi("poi/a b"))
        self.assertEqual(
            client.calls,
            [("DELETE", "/api/core/artifact/v1/pois/poi%2Fa%20b", None, True, False)],
        )

    def test_track_api_uses_advanced_artifact_endpoints(self):
        class RecordingClient(RobotDemoApiClient):
            def __init__(self):
                super().__init__("http://robot:1448")
                self.calls = []
                self.responses = [[], [], {"station_id": "s1", "position": {"x": 0, "y": 0}}, True, True, True]

            def _request_json(self, method, path, payload=None, *, allow_empty=False, empty_body=False):
                self.calls.append((method, path, payload, allow_empty, empty_body))
                return self.responses.pop(0)

        client = RecordingClient()
        station_payload = {"position": {"x": 0.0, "y": 0.0}, "yaw": 0.0}
        track_payload = [{"start": {"x": 0.0, "y": 0.0}, "end": {"x": 1.0, "y": 0.0}}]

        self.assertEqual(client.get_tracks(), [])
        self.assertEqual(client.get_track_stations(), [])
        self.assertEqual(client.create_track_station(station_payload)["station_id"], "s1")
        self.assertTrue(client.create_tracks(track_payload))
        self.assertTrue(client.update_tracks(track_payload))
        self.assertTrue(client.delete_track(9))
        self.assertEqual(client.calls[0][0:2], ("GET", "/api/core/artifact/v1/lines/tracks"))
        self.assertEqual(client.calls[1][0:2], ("GET", "/api/core/artifact/v1/stations"))
        self.assertEqual(client.calls[2][0:3], ("POST", "/api/core/artifact/v1/stations", station_payload))
        self.assertEqual(client.calls[3][0:3], ("POST", "/api/core/artifact/v1/lines/tracks", track_payload))
        self.assertEqual(client.calls[4][0:3], ("PUT", "/api/core/artifact/v1/lines/tracks", track_payload))
        self.assertEqual(client.calls[5][0:2], ("DELETE", "/api/core/artifact/v1/lines/tracks/9"))

    def test_virtual_wall_api_uses_wall_artifact_endpoints(self):
        class RecordingClient(RobotDemoApiClient):
            def __init__(self):
                super().__init__("http://robot:1448")
                self.calls = []
                self.responses = [[], True, True, True, True]

            def _request_json(self, method, path, payload=None, *, allow_empty=False, empty_body=False):
                self.calls.append((method, path, payload, allow_empty, empty_body))
                return self.responses.pop(0)

        client = RecordingClient()
        payload = [{"start": {"x": 0.0, "y": 0.0}, "end": {"x": 1.0, "y": 0.0}}]

        self.assertEqual(client.get_virtual_walls(), [])
        self.assertTrue(client.create_virtual_walls(payload))
        update_payload = [{"id": 7, **payload[0]}]
        self.assertTrue(client.update_virtual_walls(update_payload))
        self.assertTrue(client.delete_virtual_wall(7))
        self.assertTrue(client.clear_virtual_walls())
        self.assertEqual(client.calls[0][0:2], ("GET", "/api/core/artifact/v1/lines/walls"))
        self.assertEqual(client.calls[1][0:3], ("POST", "/api/core/artifact/v1/lines/walls", payload))
        self.assertEqual(client.calls[2][0:3], ("PUT", "/api/core/artifact/v1/lines/walls", update_payload))
        self.assertEqual(client.calls[3][0:2], ("DELETE", "/api/core/artifact/v1/lines/walls/7"))
        self.assertEqual(client.calls[4][0:2], ("DELETE", "/api/core/artifact/v1/lines/walls"))

    def test_action_helpers_accept_numeric_and_text_states(self):
        self.assertEqual(get_action_id({"action_id": "42"}), 42)
        success = {"state": {"status": "done", "result": "success"}}
        failed = {"state": {"status": "4", "result": "-1"}}

        self.assertEqual(get_action_status(success), 4)
        self.assertEqual(get_action_result(success), 0)
        self.assertTrue(is_action_success(success))
        self.assertTrue(is_action_failed(failed))

    def test_slam_mode_and_save_map_use_documented_endpoints(self):
        class RecordingClient(RobotDemoApiClient):
            def __init__(self):
                super().__init__("http://robot:1448")
                self.calls = []
                self.responses = [{"mode": "mapping"}, {"ok": True}, True]

            def _request_json(self, method, path, payload=None, *, allow_empty=False, empty_body=False):
                self.calls.append((method, path, payload, allow_empty, empty_body))
                return self.responses.pop(0)

        client = RecordingClient()

        self.assertEqual(client.get_slam_mode(), "mapping")
        self.assertTrue(client.set_slam_mode("localization"))
        self.assertTrue(client.save_map())
        self.assertEqual(
            client.calls,
            [
                ("GET", "/api/core/slam/v1/mode", None, False, False),
                ("PUT", "/api/core/slam/v1/mode", {"mode": "localization"}, True, False),
                ("POST", "/api/multi-floor/map/v1/stcm/:sync", None, True, True),
            ],
        )

    def test_save_map_sync_uses_empty_body_without_json_content_type(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def read(self):
                return b"true"

        def fake_urlopen(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse()

        original_urlopen = demo_mode.urllib.request.urlopen
        demo_mode.urllib.request.urlopen = fake_urlopen
        try:
            self.assertTrue(RobotDemoApiClient("http://robot:1448").save_map())
        finally:
            demo_mode.urllib.request.urlopen = original_urlopen

        request = captured["request"]
        headers = {name.lower(): value for name, value in request.header_items()}
        self.assertEqual(request.full_url, "http://robot:1448/api/multi-floor/map/v1/stcm/:sync")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, b"")
        self.assertEqual(headers.get("accept"), "application/json")
        self.assertNotIn("content-type", headers)


    def test_wait_action_done_retries_transient_action_query_timeout(self):
        class FlakyStatusClient:
            def __init__(self):
                self.calls = 0

            def get_action(self, action_id):
                self.calls += 1
                if self.calls == 1:
                    raise DemoApiError("timed out", method="GET", url=f"http://robot/actions/{action_id}")
                return {"state": {"status": "Done", "result": "Success"}}

        client = FlakyStatusClient()
        logs = []
        snapshots = []
        controller = PatrolController(lambda: client, snapshots.append, logs.append)
        original_sleep = demo_mode.time.sleep
        demo_mode.time.sleep = lambda _: None
        try:
            ok = controller.wait_action_done(client, 198, "测试点")
        finally:
            demo_mode.time.sleep = original_sleep

        self.assertTrue(ok)
        self.assertEqual(client.calls, 2)
        self.assertTrue(any("查询动作状态异常，将继续重试" in line for line in logs))


if __name__ == "__main__":
    unittest.main()



