import json
import math
import os
import sys
import tempfile
import time
import unittest
from dataclasses import replace

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, ROOT)

from joystick_controller_demo import (  # noqa: E402
    ACTION_NAME,
    AppConfig,
    ControlLogic,
    DemoRunner,
    JoystickEvent,
    JoystickState,
    MotionCommand,
    VelocityPlanner,
    command_delta,
    load_config,
    rate_limit,
    transform_axis,
)
from joystick_core import transform_axis_hysteresis  # noqa: E402
from joystick_controller_ui import (  # noqa: E402
    build_demo_remote_command,
    format_ap_route_hint,
    motion_model_supports_lateral,
    parse_demo_remote_speed,
)


class AxisTransformTests(unittest.TestCase):
    def test_deadzone_maps_small_values_to_zero(self):
        self.assertEqual(transform_axis(0.01, deadzone=0.08, exponent=1.0, invert=False), 0.0)

    def test_axis_can_be_inverted_and_curved(self):
        value = transform_axis(-1.0, deadzone=0.08, exponent=1.6, invert=True)
        self.assertAlmostEqual(value, 1.0)

    def test_rate_limit_limits_delta(self):
        self.assertAlmostEqual(rate_limit(0.0, 1.0, limit_per_sec=0.5, dt=0.1), 0.05)


class MotionPayloadTests(unittest.TestCase):
    def test_manual_action_payload_matches_robot_api_shape(self):
        command = MotionCommand(vx=0.25, vy=-0.5, omega=1.2, duration_ms=500)
        self.assertEqual(
            command.to_manual_action_payload(),
            {
                "action_name": ACTION_NAME,
                "options": {
                    "vx": 0.25,
                    "vy": -0.5,
                    "omega": 1.2,
                    "duration": 500,
                    "smooth_stop": True,
                },
            },
        )

    def test_speed_payload_is_direct_velocity_shape(self):
        self.assertEqual(
            MotionCommand(vx=0.1, vy=0.2, omega=0.3).to_speed_payload(),
            {"vx": 0.1, "vy": 0.2, "omega": 0.3},
        )

    def test_command_delta_uses_largest_axis_delta(self):
        old = MotionCommand(vx=0.0, vy=0.0, omega=0.0)
        new = MotionCommand(vx=0.01, vy=0.02, omega=0.03)
        self.assertAlmostEqual(command_delta(old, new), 0.03)


class DemoRemoteControlTests(unittest.TestCase):
    def test_left_right_turn_when_lateral_disabled(self):
        left = build_demo_remote_command(
            "left",
            lateral_enabled=False,
            linear_speed=0.2,
            lateral_speed=0.1,
            angular_speed=0.35,
            duration_ms=500,
            smooth_stop=True,
        )
        right = build_demo_remote_command(
            "right",
            lateral_enabled=False,
            linear_speed=0.2,
            lateral_speed=0.1,
            angular_speed=0.35,
            duration_ms=500,
            smooth_stop=True,
        )

        self.assertEqual(left.vy, 0.0)
        self.assertGreater(left.omega, 0.0)
        self.assertEqual(right.vy, 0.0)
        self.assertLess(right.omega, 0.0)

    def test_left_right_lateral_when_lateral_enabled(self):
        left = build_demo_remote_command(
            "left",
            lateral_enabled=True,
            linear_speed=0.2,
            lateral_speed=0.1,
            angular_speed=0.35,
            duration_ms=500,
            smooth_stop=True,
        )
        right = build_demo_remote_command(
            "right",
            lateral_enabled=True,
            linear_speed=0.2,
            lateral_speed=0.1,
            angular_speed=0.35,
            duration_ms=500,
            smooth_stop=True,
        )

        self.assertGreater(left.vy, 0.0)
        self.assertEqual(left.omega, 0.0)
        self.assertLess(right.vy, 0.0)
        self.assertEqual(right.omega, 0.0)

    def test_demo_remote_speed_is_capped_by_limit(self):
        self.assertAlmostEqual(parse_demo_remote_speed("线速度", "0.8", 0.5), 0.5)

    def test_motion_model_lateral_support_detection(self):
        self.assertTrue(motion_model_supports_lateral("mecanum"))
        self.assertFalse(motion_model_supports_lateral("differential_drive"))
        self.assertIsNone(motion_model_supports_lateral("unknown_model"))


class JoystickStateTests(unittest.TestCase):
    def test_axis_refs_can_be_used_as_buttons(self):
        state = JoystickState()
        state.apply(JoystickEvent("axis", 4, 0.19))
        self.assertFalse(state.button("axis4"))

        state.apply(JoystickEvent("axis", 4, 0.2))
        self.assertTrue(state.button("axis4"))

    def test_hat_refs_can_be_used_as_buttons(self):
        state = JoystickState()
        state.apply(JoystickEvent("hat", 0, (0, 1)))
        self.assertTrue(state.button("hat0_up"))
        self.assertFalse(state.button("hat0_down"))

    def test_successful_poll_refreshes_connection_liveness(self):
        config = AppConfig()
        logic = ControlLogic(config.buttons, config.control)
        state = JoystickState()
        state.last_event_at = time.monotonic() - 1.0

        _, _, stale_mode = logic.update(state)
        state.mark_alive()
        _, _, alive_mode = logic.update(state)

        self.assertEqual(stale_mode, "DISCONNECTED")
        self.assertEqual(alive_mode, "DISABLED")


class PlannerTests(unittest.TestCase):
    def test_planner_maps_left_y_left_x_right_x_to_velocity(self):
        config = AppConfig()
        planner = VelocityPlanner(config)
        state = JoystickState()
        state.apply(JoystickEvent("axis", config.axes.left_y, -1.0))
        state.apply(JoystickEvent("axis", config.axes.left_x, 1.0))
        state.apply(JoystickEvent("axis", config.axes.right_x, -1.0))

        command = planner.update(state, enabled=True)

        self.assertGreater(command.vx, 0.0)
        self.assertGreater(command.vy, 0.0)
        self.assertGreater(command.omega, 0.0)

    def test_planner_outputs_zero_when_disabled(self):
        command = VelocityPlanner(AppConfig()).update(JoystickState(), enabled=False)
        self.assertTrue(command.is_zero())

    def test_planner_smooths_stick_return_to_center_but_disables_immediately(self):
        config = AppConfig()
        planner = VelocityPlanner(config)
        state = JoystickState()
        state.apply(JoystickEvent("axis", config.axes.left_y, -1.0))
        planner._last_update_at -= 0.2
        active = planner.update(state, enabled=True)
        self.assertFalse(active.is_zero())

        state.apply(JoystickEvent("axis", config.axes.left_y, 0.0))
        planner._last_update_at -= 0.02
        slowing = planner.update(state, enabled=True)

        self.assertFalse(slowing.is_zero())
        self.assertLess(abs(slowing.vx), abs(active.vx))

        stopped = planner.update(state, enabled=False)
        self.assertTrue(stopped.is_zero())

    def test_planner_applies_elliptical_vector_limit(self):
        config = load_config(os.path.join(ROOT, "configs", "beitong_20pro.yaml"))
        config = replace(
            config,
            control=replace(config.control, accel_limit_v=999.0, accel_limit_omega=999.0),
        )
        planner = VelocityPlanner(config)
        state = JoystickState()
        state.apply(JoystickEvent("axis", config.axes.left_y, -1.0))
        state.apply(JoystickEvent("axis", config.axes.left_x, 1.0))
        planner._last_update_at -= 0.2

        command = planner.update(state, enabled=True)
        profile = config.control.speed_profiles.get("normal")
        normalized = math.hypot(command.vx / profile.max_vx, command.vy / profile.max_vy)

        self.assertLessEqual(normalized, 1.0001)

    def test_planner_does_not_keep_old_lateral_direction_on_reversal(self):
        config = AppConfig()
        planner = VelocityPlanner(config)
        state = JoystickState()
        state.apply(JoystickEvent("axis", config.axes.left_x, 1.0))
        planner._last_update_at -= 0.2
        right = planner.update(state, enabled=True)
        self.assertGreater(right.vy, 0.0)

        state.apply(JoystickEvent("axis", config.axes.left_x, -1.0))
        planner._last_update_at -= 0.02
        left = planner.update(state, enabled=True)

        self.assertLessEqual(left.vy, 0.0)

    def test_axis_hysteresis_uses_separate_enter_and_exit_thresholds(self):
        value, active = transform_axis_hysteresis(
            0.08,
            deadzone_enter=0.10,
            deadzone_exit=0.06,
            exponent=1.0,
            invert=False,
            active=False,
        )
        self.assertEqual(value, 0.0)
        self.assertFalse(active)

        value, active = transform_axis_hysteresis(
            0.08,
            deadzone_enter=0.10,
            deadzone_exit=0.06,
            exponent=1.0,
            invert=False,
            active=True,
        )
        self.assertEqual(value, 0.0)
        self.assertTrue(active)


class ConfigTests(unittest.TestCase):
    def test_load_config_overrides_nested_values(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fp:
            json.dump({"control": {"max_vx": 0.2}, "axes": {"right_x": 2}}, fp)
            path = fp.name
        try:
            config = load_config(path)
        finally:
            os.unlink(path)

        self.assertAlmostEqual(config.control.max_vx, 0.2)
        self.assertEqual(config.axes.right_x, 2)

    def test_customer_profile_enables_lateral_motion_with_inverted_vy(self):
        config = load_config(os.path.join(ROOT, "configs", "beitong_20pro.json"))
        self.assertAlmostEqual(config.control.max_vx, 0.5)
        self.assertGreater(config.control.max_vy, 0.0)
        self.assertTrue(config.invert.vy)
        self.assertGreater(config.control.command_duration_ms, config.control.send_interval_ms)

    def test_example_profile_matches_lateral_direction_fix(self):
        config = load_config(os.path.join(ROOT, "configs", "beitong_20pro.example.json"))
        self.assertGreater(config.control.max_vy, 0.0)
        self.assertTrue(config.invert.vy)

    def test_yaml_profile_loads_three_speed_modes(self):
        config = load_config(os.path.join(ROOT, "configs", "beitong_20pro.yaml"))

        self.assertEqual(config.robot.api_url, "http://192.168.11.7:1448/api/core/motion/v1/actions")
        self.assertEqual(config.control.speed_profiles.default, "normal")
        self.assertAlmostEqual(config.control.speed_profiles.get("low").max_vx, 0.35)
        self.assertAlmostEqual(config.control.speed_profiles.get("normal").max_vx, 0.50)
        self.assertAlmostEqual(config.control.speed_profiles.get("high").max_vx, 0.90)

    def test_ap_route_hint_warns_when_source_ip_is_not_ap_subnet(self):
        hint = format_ap_route_hint("192.168.11.7", "10.160.128.26")

        self.assertIn("AP 网络提示", hint)
        self.assertIn("10.160.128.26", hint)
        self.assertEqual(format_ap_route_hint("192.168.11.7", "192.168.11.20"), "")
        self.assertEqual(format_ap_route_hint("10.160.128.181", "10.160.128.26"), "")


class SendCadenceTests(unittest.TestCase):
    def test_motion_commands_are_rate_limited_but_zero_stop_is_immediate(self):
        class FakeDevice:
            name = "fake"

            def poll(self, timeout_sec):
                return []

            def close(self):
                pass

        class FakeMotionController:
            def __init__(self):
                self.commands = []

            def send_velocity(self, command, *, takeover_requested=False):
                self.commands.append(command)
                return True

            def stop(self):
                self.commands.append(MotionCommand())
                return True

        config = AppConfig()
        motion = FakeMotionController()
        runner = DemoRunner(config, FakeDevice(), motion, print_raw=False, mapping_mode=False)

        runner._maybe_send(MotionCommand(vx=0.1), enabled=True, takeover_requested=False)
        runner._maybe_send(MotionCommand(vx=0.2), enabled=True, takeover_requested=False)
        self.assertEqual(len(motion.commands), 2)

        runner._maybe_send(MotionCommand(vx=0.2), enabled=True, takeover_requested=False)
        self.assertEqual(len(motion.commands), 2)

        runner._last_sent_at -= config.control.send_interval_ms / 1000.0 + 0.001
        runner._maybe_send(MotionCommand(vx=0.2), enabled=True, takeover_requested=False)
        self.assertEqual(len(motion.commands), 3)

        runner._maybe_send(MotionCommand(), enabled=True, takeover_requested=False)
        self.assertEqual(len(motion.commands), 4)


if __name__ == "__main__":
    unittest.main()



