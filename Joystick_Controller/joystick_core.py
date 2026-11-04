"""Shared joystick control core.

This module is intentionally independent from Windows XInput, Tkinter, HTTP,
and ROS. Windows Scheme A and the future Linux/ROS2 Scheme B should both call
into this core for mapping, safety state, speed profiles, vector limiting, and
motion smoothing.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, fields, replace
from typing import Any


ACTION_NAME = "agent.actions.ManualControlAction"
AXIS_BUTTON_THRESHOLD = 0.2
ControlRef = int | str | None


@dataclass(frozen=True)
class AxisMap:
    left_x: int = 0
    left_y: int = 1
    right_x: int = 2


@dataclass(frozen=True)
class ButtonMap:
    enable: ControlRef = 4
    estop: ControlRef = 5
    reset_estop: ControlRef = None
    slow_mode: ControlRef = 6
    fast_mode: ControlRef = 7
    takeover: ControlRef = None


@dataclass(frozen=True)
class InvertConfig:
    vx: bool = True
    vy: bool = False
    omega: bool = True


@dataclass(frozen=True)
class SpeedProfile:
    max_vx: float
    max_vy: float
    max_omega: float


def default_speed_profiles() -> dict[str, SpeedProfile]:
    return {
        "low": SpeedProfile(max_vx=0.35, max_vy=0.15, max_omega=0.35),
        "normal": SpeedProfile(max_vx=0.50, max_vy=0.30, max_omega=0.60),
        "high": SpeedProfile(max_vx=0.90, max_vy=0.45, max_omega=0.80),
    }


@dataclass(frozen=True)
class SpeedProfilesConfig:
    default: str = "normal"
    slow_button: str = "low"
    fast_button: str = "high"
    modes: dict[str, SpeedProfile] = field(default_factory=default_speed_profiles)

    def get(self, name: str | None = None) -> SpeedProfile:
        profile_name = name or self.default
        return self.modes.get(profile_name) or self.modes.get(self.default) or next(iter(self.modes.values()))


@dataclass(frozen=True)
class ControlConfig:
    deadzone: float = 0.08
    deadzone_enter: float = 0.10
    deadzone_exit: float = 0.06
    curve_exponent: float = 1.6
    max_vx: float = 0.5
    max_vy: float = 0.3
    max_omega: float = 0.6
    slow_ratio: float = 0.45
    normal_ratio: float = 0.7
    fast_ratio: float = 1.0
    speed_profiles: SpeedProfilesConfig = field(default_factory=SpeedProfilesConfig)
    vector_limit: str = "elliptical"
    accel_limit_v: float = 1.0
    accel_limit_omega: float = 1.2
    decel_limit_v: float = 2.0
    decel_limit_omega: float = 3.0
    stop_snap_threshold: float = 0.02
    send_interval_ms: int = 50
    command_duration_ms: int = 800
    command_change_threshold: float = 0.005
    input_timeout_ms: int = 500
    enable_mode: str = "hold"
    smooth_stop: bool = True
    send_zero_on_disable: bool = True


@dataclass(frozen=True)
class JoystickEvent:
    event_type: str
    number: int
    value: float | tuple[int, int]
    is_init: bool = False


@dataclass
class JoystickState:
    axes: dict[int, float] = field(default_factory=dict)
    buttons: dict[int, int] = field(default_factory=dict)
    hats: dict[int, tuple[int, int]] = field(default_factory=dict)
    last_event_at: float = field(default_factory=time.monotonic)

    def apply(self, event: JoystickEvent) -> None:
        if event.event_type == "axis":
            assert isinstance(event.value, float)
            self.axes[event.number] = clamp(event.value, -1.0, 1.0)
        elif event.event_type == "button":
            assert isinstance(event.value, float)
            self.buttons[event.number] = 1 if event.value else 0
        elif event.event_type == "hat":
            assert isinstance(event.value, tuple)
            self.hats[event.number] = event.value
        if not event.is_init:
            self.last_event_at = time.monotonic()

    def mark_alive(self) -> None:
        self.last_event_at = time.monotonic()

    def axis(self, index: int) -> float:
        return self.axes.get(index, 0.0)

    def button(self, index: ControlRef) -> bool:
        if index is None:
            return False
        if isinstance(index, int):
            return self.buttons.get(index, 0) != 0
        return self._hat_active(index) or self._axis_button_active(index)

    def _hat_active(self, ref: str) -> bool:
        parts = ref.lower().replace("-", "_").split("_")
        if len(parts) != 2 or not parts[0].startswith("hat"):
            return False
        try:
            hat_index = int(parts[0][3:])
        except ValueError:
            return False
        x, y = self.hats.get(hat_index, (0, 0))
        direction = parts[1]
        if direction == "up":
            return y > 0
        if direction == "down":
            return y < 0
        if direction == "left":
            return x < 0
        if direction == "right":
            return x > 0
        return False

    def _axis_button_active(self, ref: str) -> bool:
        normalized = ref.lower().replace("-", "_")
        parts = normalized.split("_")
        axis_part = parts[0]
        direction = "pos" if len(parts) == 1 else parts[1]
        try:
            if axis_part.startswith("axis"):
                axis_index = int(axis_part[4:])
            elif axis_part.startswith("a"):
                axis_index = int(axis_part[1:])
            else:
                return False
        except ValueError:
            return False

        value = self.axis(axis_index)
        if direction in ("pos", "positive", "plus"):
            return value >= AXIS_BUTTON_THRESHOLD
        if direction in ("neg", "negative", "minus"):
            return value <= -AXIS_BUTTON_THRESHOLD
        return False


@dataclass(frozen=True)
class MotionCommand:
    vx: float = 0.0
    vy: float = 0.0
    omega: float = 0.0
    duration_ms: int = 500
    smooth_stop: bool = True
    takeover_requested: bool = False

    def rounded(self) -> "MotionCommand":
        return MotionCommand(
            vx=round_float(self.vx),
            vy=round_float(self.vy),
            omega=round_float(self.omega),
            duration_ms=self.duration_ms,
            smooth_stop=self.smooth_stop,
            takeover_requested=self.takeover_requested,
        )

    def is_zero(self) -> bool:
        return self.vx == 0.0 and self.vy == 0.0 and self.omega == 0.0

    def to_manual_action_payload(self) -> dict[str, Any]:
        rounded = self.rounded()
        return {
            "action_name": ACTION_NAME,
            "options": {
                "vx": rounded.vx,
                "vy": rounded.vy,
                "omega": rounded.omega,
                "duration": rounded.duration_ms,
                "smooth_stop": rounded.smooth_stop,
            },
        }

    def to_speed_payload(self) -> dict[str, Any]:
        rounded = self.rounded()
        return {
            "vx": rounded.vx,
            "vy": rounded.vy,
            "omega": rounded.omega,
        }


class ControlLogic:
    def __init__(self, buttons: ButtonMap, control: ControlConfig) -> None:
        self.buttons = buttons
        self.control = control
        self.manual_enabled = False
        self.estop_latched = False
        self._previous_buttons: dict[ControlRef, bool] = {}

    def update(self, state: JoystickState) -> tuple[bool, bool, str]:
        if self._rising_edge(state, self.buttons.estop):
            self.estop_latched = True
            self.manual_enabled = False

        if self._rising_edge(state, self.buttons.reset_estop):
            self.estop_latched = False

        enable_pressed = state.button(self.buttons.enable)
        if self.control.enable_mode == "toggle":
            if self._rising_edge(state, self.buttons.enable):
                self.manual_enabled = not self.manual_enabled
        else:
            self.manual_enabled = enable_pressed

        disconnected = (time.monotonic() - state.last_event_at) * 1000.0 > self.control.input_timeout_ms
        if disconnected:
            self.manual_enabled = False

        if self.estop_latched:
            mode = "ESTOP"
        elif disconnected:
            mode = "DISCONNECTED"
        elif self.manual_enabled:
            mode = "MANUAL"
        else:
            mode = "DISABLED"

        self._snapshot_buttons(state)
        return self.manual_enabled and not self.estop_latched and not disconnected, self.estop_latched, mode

    def _rising_edge(self, state: JoystickState, index: ControlRef) -> bool:
        if index is None:
            return False
        current = state.button(index)
        previous = self._previous_buttons.get(index, False)
        return current and not previous

    def _snapshot_buttons(self, state: JoystickState) -> None:
        indexes = [
            self.buttons.enable,
            self.buttons.estop,
            self.buttons.reset_estop,
            self.buttons.slow_mode,
            self.buttons.fast_mode,
            self.buttons.takeover,
        ]
        for index in indexes:
            if index is not None:
                self._previous_buttons[index] = state.button(index)


class VelocityPlanner:
    def __init__(self, config: Any) -> None:
        self.config = config
        self.current_profile_name = config.control.speed_profiles.default
        self._axis_active = {"vx": False, "vy": False, "omega": False}
        self._last_command = MotionCommand(
            duration_ms=config.control.command_duration_ms,
            smooth_stop=config.control.smooth_stop,
        )
        self._last_update_at = time.monotonic()

    def update(self, state: JoystickState, enabled: bool) -> MotionCommand:
        now = time.monotonic()
        dt = clamp(now - self._last_update_at, 0.001, 0.2)
        self._last_update_at = now

        if not enabled:
            target = MotionCommand(
                duration_ms=self.config.control.command_duration_ms,
                smooth_stop=self.config.control.smooth_stop,
            )
            self._clear_axis_activity()
        else:
            profile_name = self._speed_profile_name(state)
            profile = self.config.control.speed_profiles.get(profile_name)
            self.current_profile_name = profile_name
            vx_axis = self._transform_named_axis("vx", state.axis(self.config.axes.left_y), self.config.invert.vx)
            vy_axis = self._transform_named_axis("vy", state.axis(self.config.axes.left_x), self.config.invert.vy)
            omega_axis = self._transform_named_axis("omega", state.axis(self.config.axes.right_x), self.config.invert.omega)

            vx, vy = apply_vector_limit(
                vx_axis * profile.max_vx,
                vy_axis * profile.max_vy,
                profile.max_vx,
                profile.max_vy,
                self.config.control.vector_limit,
            )
            target = MotionCommand(
                vx=vx,
                vy=vy,
                omega=omega_axis * profile.max_omega,
                duration_ms=self.config.control.command_duration_ms,
                smooth_stop=self.config.control.smooth_stop,
            )

        command = MotionCommand(
            vx=rate_limit_axis(
                self._last_command.vx,
                target.vx,
                self.config.control.accel_limit_v,
                self.config.control.decel_limit_v,
                dt,
                self.config.control.stop_snap_threshold,
            ),
            vy=rate_limit_axis(
                self._last_command.vy,
                target.vy,
                self.config.control.accel_limit_v,
                self.config.control.decel_limit_v,
                dt,
                self.config.control.stop_snap_threshold,
            ),
            omega=rate_limit_axis(
                self._last_command.omega,
                target.omega,
                self.config.control.accel_limit_omega,
                self.config.control.decel_limit_omega,
                dt,
                self.config.control.stop_snap_threshold,
            ),
            duration_ms=self.config.control.command_duration_ms,
            smooth_stop=self.config.control.smooth_stop,
        ).rounded()

        if not enabled:
            command = target.rounded()

        self._last_command = command
        return command

    def _speed_profile_name(self, state: JoystickState) -> str:
        profiles = self.config.control.speed_profiles
        if state.button(self.config.buttons.slow_mode):
            return profiles.slow_button
        if state.button(self.config.buttons.fast_mode):
            return profiles.fast_button
        return profiles.default

    def _transform_named_axis(self, name: str, value: float, invert: bool) -> float:
        output, active = transform_axis_hysteresis(
            value,
            deadzone_enter=self.config.control.deadzone_enter,
            deadzone_exit=self.config.control.deadzone_exit,
            exponent=self.config.control.curve_exponent,
            invert=invert,
            active=self._axis_active[name],
        )
        self._axis_active[name] = active
        return output

    def _clear_axis_activity(self) -> None:
        for name in self._axis_active:
            self._axis_active[name] = False


def parse_speed_profile(data: Any, default: SpeedProfile) -> SpeedProfile:
    if not isinstance(data, dict):
        return default
    return SpeedProfile(
        max_vx=float(data.get("max_vx", data.get("linear", default.max_vx))),
        max_vy=float(data.get("max_vy", data.get("lateral", default.max_vy))),
        max_omega=float(data.get("max_omega", data.get("angular", default.max_omega))),
    )


def parse_speed_profiles_config(data: Any, legacy_control: dict[str, Any] | None = None) -> SpeedProfilesConfig:
    defaults = default_speed_profiles()
    if isinstance(data, dict):
        modes_data = data.get("modes", data)
        modes: dict[str, SpeedProfile] = {}
        for name, default in defaults.items():
            modes[name] = parse_speed_profile(modes_data.get(name, {}), default) if isinstance(modes_data, dict) else default
        for name, value in modes_data.items() if isinstance(modes_data, dict) else []:
            if name not in modes and isinstance(value, dict):
                modes[name] = parse_speed_profile(value, next(iter(defaults.values())))
        return SpeedProfilesConfig(
            default=str(data.get("default", "normal")),
            slow_button=str(data.get("slow_button", "low")),
            fast_button=str(data.get("fast_button", "high")),
            modes=modes,
        )

    legacy = legacy_control or {}
    max_vx = float(legacy.get("max_vx", 0.5))
    max_vy = float(legacy.get("max_vy", 0.3))
    max_omega = float(legacy.get("max_omega", 0.6))
    slow_ratio = float(legacy.get("slow_ratio", 0.45))
    normal_ratio = float(legacy.get("normal_ratio", 0.7))
    fast_ratio = float(legacy.get("fast_ratio", 1.0))
    return SpeedProfilesConfig(
        modes={
            "low": SpeedProfile(max_vx * slow_ratio, max_vy * slow_ratio, max_omega * slow_ratio),
            "normal": SpeedProfile(max_vx * normal_ratio, max_vy * normal_ratio, max_omega * normal_ratio),
            "high": SpeedProfile(max_vx * fast_ratio, max_vy * fast_ratio, max_omega * fast_ratio),
        }
    )


def parse_control_config(data: Any, speed_profiles_data: Any = None) -> ControlConfig:
    raw = data if isinstance(data, dict) else {}
    allowed = {field.name for field in fields(ControlConfig)}
    scalar_values = {key: value for key, value in raw.items() if key in allowed and key != "speed_profiles"}
    profiles = parse_speed_profiles_config(speed_profiles_data or raw.get("speed_profiles"), raw)

    if "deadzone_enter" not in scalar_values and "deadzone" in scalar_values:
        scalar_values["deadzone_enter"] = scalar_values["deadzone"]
    if "deadzone_exit" not in scalar_values:
        scalar_values["deadzone_exit"] = min(float(scalar_values.get("deadzone_enter", 0.10)) * 0.75, 0.08)

    default_profile = profiles.get(profiles.default)
    if speed_profiles_data or raw.get("speed_profiles"):
        scalar_values["max_vx"] = default_profile.max_vx
        scalar_values["max_vy"] = default_profile.max_vy
        scalar_values["max_omega"] = default_profile.max_omega
    else:
        scalar_values.setdefault("max_vx", default_profile.max_vx)
        scalar_values.setdefault("max_vy", default_profile.max_vy)
        scalar_values.setdefault("max_omega", default_profile.max_omega)
    scalar_values["speed_profiles"] = profiles
    return ControlConfig(**scalar_values)


def control_with_default_profile_limits(control: ControlConfig, max_vx: float, max_vy: float, max_omega: float) -> ControlConfig:
    profiles = control.speed_profiles
    modes = dict(profiles.modes)
    modes[profiles.default] = SpeedProfile(max_vx=max_vx, max_vy=max_vy, max_omega=max_omega)
    return replace(
        control,
        max_vx=max_vx,
        max_vy=max_vy,
        max_omega=max_omega,
        speed_profiles=replace(profiles, modes=modes),
    )


def transform_axis(value: float, *, deadzone: float, exponent: float, invert: bool) -> float:
    value = -value if invert else value
    abs_value = abs(value)
    if abs_value <= deadzone:
        return 0.0
    scaled = (abs_value - deadzone) / (1.0 - deadzone)
    curved = clamp(scaled, 0.0, 1.0) ** exponent
    return math.copysign(curved, value)


def transform_axis_hysteresis(
    value: float,
    *,
    deadzone_enter: float,
    deadzone_exit: float,
    exponent: float,
    invert: bool,
    active: bool,
) -> tuple[float, bool]:
    value = -value if invert else value
    abs_value = abs(value)
    exit_zone = min(deadzone_exit, deadzone_enter)
    threshold = exit_zone if active else deadzone_enter
    if abs_value <= threshold:
        return 0.0, False
    scaled = (abs_value - deadzone_enter) / (1.0 - deadzone_enter)
    curved = clamp(scaled, 0.0, 1.0) ** exponent
    return math.copysign(curved, value), True


def apply_vector_limit(vx: float, vy: float, max_vx: float, max_vy: float, mode: str) -> tuple[float, float]:
    if mode not in ("elliptical", "ellipse"):
        return vx, vy
    if max_vx <= 0 or max_vy <= 0:
        return vx, vy
    norm = math.hypot(vx / max_vx, vy / max_vy)
    if norm <= 1.0:
        return vx, vy
    scale = 1.0 / norm
    return vx * scale, vy * scale


def rate_limit_axis(
    current: float,
    target: float,
    accel_limit_per_sec: float,
    decel_limit_per_sec: float,
    dt: float,
    snap_threshold: float,
) -> float:
    if current * target < 0 and abs(target) > snap_threshold:
        current = 0.0
    if target == 0.0 or abs(target) < abs(current):
        value = rate_limit(current, target, decel_limit_per_sec, dt)
    else:
        value = rate_limit(current, target, accel_limit_per_sec, dt)
    return snap_to_zero(value, snap_threshold) if target == 0.0 else value


def rate_limit(current: float, target: float, limit_per_sec: float, dt: float) -> float:
    if limit_per_sec <= 0:
        return target
    max_delta = limit_per_sec * dt
    return current + clamp(target - current, -max_delta, max_delta)


def command_delta(previous: MotionCommand, current: MotionCommand) -> float:
    return max(
        abs(previous.vx - current.vx),
        abs(previous.vy - current.vy),
        abs(previous.omega - current.omega),
    )


def round_float(value: float) -> float:
    if abs(value) < 0.0005:
        return 0.0
    return round(value, 4)


def clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def snap_to_zero(value: float, threshold: float) -> float:
    return 0.0 if abs(value) <= threshold else value


