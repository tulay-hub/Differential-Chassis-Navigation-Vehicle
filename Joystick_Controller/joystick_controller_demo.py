#!/usr/bin/env python3
"""Scheme A joystick controller demo.

The demo reads a Beitong/PS-style joystick, converts stick input into
vx/vy/omega, and sends the result to a pluggable robot motion controller.

Default transport is "console", so it is safe to run without a robot.
Use "--transport http" only when you intentionally want to call the robot API.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
import glob
import select
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from typing import Any, BinaryIO, Protocol

try:
    import fcntl  # type: ignore
except ImportError:
    fcntl = None  # type: ignore

from joystick_core import (
    ACTION_NAME,
    AXIS_BUTTON_THRESHOLD,
    AxisMap,
    ButtonMap,
    ControlConfig,
    ControlLogic,
    ControlRef,
    InvertConfig,
    JoystickEvent,
    JoystickState,
    MotionCommand,
    VelocityPlanner,
    clamp,
    command_delta,
    control_with_default_profile_limits,
    parse_control_config,
    rate_limit,
    transform_axis,
)

DEFAULT_ACTIONS_URL = "http://10.160.128.121:1448/api/core/motion/v1/actions"
SCRIPT_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_PATH = os.path.join(SCRIPT_DIR, "configs", "beitong_20pro.yaml")

JS_EVENT_BUTTON = 0x01
JS_EVENT_AXIS = 0x02
JS_EVENT_INIT = 0x80
JS_EVENT_FORMAT = "IhBB"
JS_EVENT_SIZE = struct.calcsize(JS_EVENT_FORMAT)
JSIOCGNAME_128 = 0x80806A13

NAVIGATION_ACTION_NAMES = {
    "agent.actions.MoveToAction",
    "agent.actions.SeriesMoveToAction",
    "agent.actions.GoHomeAction",
    "agent.actions.MoveToTagAction",
    "agent.actions.JackTopMoveToAction",
    "agent.actions.ShortRangeMove",
}
@dataclass(frozen=True)
class RobotConfig:
    transport: str = "console"
    api_url: str = DEFAULT_ACTIONS_URL
    api_mode: str = "manual_action"
    timeout_sec: float = 0.25
    current_action_guard: bool = True
    allow_takeover: bool = False


@dataclass(frozen=True)
class AppConfig:
    device_profile: str = "beitong_kunpeng_20pro"
    input_backend: str = "auto"
    device: str = "/dev/input/js0"
    pygame_index: int = 0
    axes: AxisMap = field(default_factory=AxisMap)
    buttons: ButtonMap = field(default_factory=ButtonMap)
    invert: InvertConfig = field(default_factory=InvertConfig)
    control: ControlConfig = field(default_factory=ControlConfig)
    robot: RobotConfig = field(default_factory=RobotConfig)


class InputDevice(Protocol):
    name: str

    def poll(self, timeout_sec: float) -> list[JoystickEvent]:
        ...

    def close(self) -> None:
        ...


class LinuxJoystickDevice:
    def __init__(self, device_path: str) -> None:
        self.device_path = device_path
        self._device = open(device_path, "rb", buffering=0)
        os.set_blocking(self._device.fileno(), False)
        self.name = self._read_name() or device_path

    def _read_name(self) -> str | None:
        if fcntl is None:
            return None
        buffer = bytearray(128)
        try:
            fcntl.ioctl(self._device, JSIOCGNAME_128, buffer)
        except OSError:
            return None
        name = buffer.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        return name or None

    def poll(self, timeout_sec: float) -> list[JoystickEvent]:
        readable, _, _ = select.select([self._device], [], [], timeout_sec)
        if not readable:
            return []

        events: list[JoystickEvent] = []
        while True:
            try:
                data = self._device.read(JS_EVENT_SIZE)
            except BlockingIOError:
                break

            if len(data) == 0:
                raise EOFError("joystick device closed")
            if len(data) != JS_EVENT_SIZE:
                raise OSError(errno.EIO, f"short joystick event read: {len(data)} bytes")

            _, raw_value, event_type, number = struct.unpack(JS_EVENT_FORMAT, data)
            is_init = bool(event_type & JS_EVENT_INIT)
            if event_type & JS_EVENT_AXIS:
                events.append(
                    JoystickEvent(
                        event_type="axis",
                        number=number,
                        value=clamp(raw_value / 32767.0, -1.0, 1.0),
                        is_init=is_init,
                    )
                )
            elif event_type & JS_EVENT_BUTTON:
                events.append(
                    JoystickEvent(
                        event_type="button",
                        number=number,
                        value=1.0 if raw_value else 0.0,
                        is_init=is_init,
                    )
                )
        return events

    def close(self) -> None:
        self._device.close()


class PygameJoystickDevice:
    def __init__(self, joystick_index: int) -> None:
        try:
            os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
            import pygame  # type: ignore
        except ImportError as exc:
            raise RuntimeError("pygame is not installed. Run: python -m pip install pygame") from exc

        self._pygame = pygame
        pygame.init()
        pygame.joystick.init()
        if pygame.joystick.get_count() <= joystick_index:
            raise FileNotFoundError(f"pygame joystick index {joystick_index} not found")
        self._joystick = pygame.joystick.Joystick(joystick_index)
        self._joystick.init()
        self.name = self._joystick.get_name()
        self._last_axes: dict[int, float] = {}
        self._last_buttons: dict[int, int] = {}
        self._last_hats: dict[int, tuple[int, int]] = {}
        self._sent_initial_snapshot = False

    def poll(self, timeout_sec: float) -> list[JoystickEvent]:
        if timeout_sec > 0:
            time.sleep(timeout_sec)

        events: list[JoystickEvent] = []
        pygame = self._pygame
        pygame.event.pump()

        # Poll state directly instead of relying only on SDL joystick events.
        # This is more reliable when pygame is embedded under a Tkinter UI.
        is_init = not self._sent_initial_snapshot
        for index in range(self._joystick.get_numaxes()):
            value = float(self._joystick.get_axis(index))
            previous = self._last_axes.get(index)
            if previous is None or abs(previous - value) > 0.001:
                self._last_axes[index] = value
                events.append(JoystickEvent("axis", index, value, is_init=is_init))

        for index in range(self._joystick.get_numbuttons()):
            value = int(self._joystick.get_button(index))
            previous = self._last_buttons.get(index)
            if previous is None or previous != value:
                self._last_buttons[index] = value
                events.append(JoystickEvent("button", index, float(value), is_init=is_init))

        for index in range(self._joystick.get_numhats()):
            value = self._joystick.get_hat(index)
            previous = self._last_hats.get(index)
            if previous is None or previous != value:
                self._last_hats[index] = value
                events.append(JoystickEvent("hat", index, value, is_init=is_init))

        self._sent_initial_snapshot = True
        return events

    def close(self) -> None:
        self._joystick.quit()
        self._pygame.joystick.quit()
        self._pygame.quit()


class XInputGamepad(ctypes.Structure):
    _fields_ = [
        ("wButtons", ctypes.c_ushort),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class XInputState(ctypes.Structure):
    _fields_ = [
        ("dwPacketNumber", ctypes.c_ulong),
        ("Gamepad", XInputGamepad),
    ]


def load_xinput_library() -> ctypes.WinDLL:
    last_error: OSError | None = None
    for name in ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
        try:
            library = ctypes.WinDLL(name)
            library.XInputGetState.argtypes = [ctypes.c_uint, ctypes.POINTER(XInputState)]
            library.XInputGetState.restype = ctypes.c_ulong
            return library
        except OSError as exc:
            last_error = exc
    raise RuntimeError(f"failed to load XInput library: {last_error}")


def normalize_thumb(value: int) -> float:
    if value >= 0:
        return clamp(value / 32767.0, -1.0, 1.0)
    return clamp(value / 32768.0, -1.0, 1.0)


def dpad_to_hat(buttons: int) -> tuple[int, int]:
    x = 0
    y = 0
    if buttons & 0x0001:
        y = 1
    elif buttons & 0x0002:
        y = -1
    if buttons & 0x0004:
        x = -1
    elif buttons & 0x0008:
        x = 1
    return x, y


class XInputJoystickDevice:
    BUTTONS = {
        0: 0x1000,  # A
        1: 0x2000,  # B
        2: 0x4000,  # X
        3: 0x8000,  # Y
        4: 0x0100,  # LB
        5: 0x0200,  # RB
        6: 0x0020,  # BACK
        7: 0x0010,  # START
        8: 0x0040,  # left stick press
        9: 0x0080,  # right stick press
    }

    def __init__(self, joystick_index: int) -> None:
        if not sys.platform.startswith("win"):
            raise RuntimeError("xinput backend is available on Windows only")

        self.index = joystick_index
        self._xinput = load_xinput_library()
        self._last_axes: dict[int, float] = {}
        self._last_buttons: dict[int, int] = {}
        self._last_hats: dict[int, tuple[int, int]] = {}
        self._sent_initial_snapshot = False

        if self._get_state() is None:
            raise FileNotFoundError(f"xinput joystick index {joystick_index} not found")
        self.name = f"XInput Controller {joystick_index}"

    def poll(self, timeout_sec: float) -> list[JoystickEvent]:
        if timeout_sec > 0:
            time.sleep(timeout_sec)

        state = self._get_state()
        if state is None:
            raise EOFError(f"xinput joystick index {self.index} disconnected")

        gamepad = state.Gamepad
        axis_values = {
            0: normalize_thumb(gamepad.sThumbLX),
            1: normalize_thumb(gamepad.sThumbLY),
            2: normalize_thumb(gamepad.sThumbRX),
            3: normalize_thumb(gamepad.sThumbRY),
            4: gamepad.bLeftTrigger / 255.0,
            5: gamepad.bRightTrigger / 255.0,
        }
        button_values = {
            index: 1 if (gamepad.wButtons & mask) else 0
            for index, mask in self.BUTTONS.items()
        }
        hat_values = {0: dpad_to_hat(gamepad.wButtons)}

        events: list[JoystickEvent] = []
        is_init = not self._sent_initial_snapshot

        for index, value in axis_values.items():
            previous = self._last_axes.get(index)
            if previous is None or abs(previous - value) > 0.001:
                self._last_axes[index] = value
                events.append(JoystickEvent("axis", index, value, is_init=is_init))

        for index, value in button_values.items():
            previous = self._last_buttons.get(index)
            if previous is None or previous != value:
                self._last_buttons[index] = value
                events.append(JoystickEvent("button", index, float(value), is_init=is_init))

        for index, value in hat_values.items():
            previous = self._last_hats.get(index)
            if previous is None or previous != value:
                self._last_hats[index] = value
                events.append(JoystickEvent("hat", index, value, is_init=is_init))

        self._sent_initial_snapshot = True
        return events

    def close(self) -> None:
        pass

    def _get_state(self) -> XInputState | None:
        state = XInputState()
        result = self._xinput.XInputGetState(self.index, ctypes.byref(state))
        if result != 0:
            return None
        return state


class RobotMotionController(Protocol):
    def send_velocity(self, command: MotionCommand, *, takeover_requested: bool = False) -> bool:
        ...

    def stop(self) -> bool:
        ...


class ConsoleMotionController:
    def send_velocity(self, command: MotionCommand, *, takeover_requested: bool = False) -> bool:
        command = command.rounded()
        print(
            f"OUT vx={command.vx:+.4f} vy={command.vy:+.4f} "
            f"omega={command.omega:+.4f} duration={command.duration_ms}ms "
            f"takeover={takeover_requested}",
            flush=True,
        )
        return True

    def stop(self) -> bool:
        return self.send_velocity(MotionCommand())


class HttpMotionController:
    def __init__(self, config: RobotConfig) -> None:
        self.config = config
        self._last_guard_at = 0.0
        self._manual_allowed_cache = True
        self.last_status_message = "not sent yet"
        self.last_arbitration_state = "UNKNOWN"

    def send_velocity(self, command: MotionCommand, *, takeover_requested: bool = False) -> bool:
        if self.config.current_action_guard and not command.is_zero():
            if not self._manual_allowed(takeover_requested=takeover_requested):
                return False

        if self.config.api_mode == "speed":
            payload = command.to_speed_payload()
        else:
            payload = command.to_manual_action_payload()

        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(
            self.config.api_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_sec) as response:
                response.read()
            self.last_status_message = f"HTTP sent {format_http_status(command)}"
            if command.is_zero():
                self.last_arbitration_state = "STOP_SENT"
            elif not self.config.current_action_guard:
                self.last_arbitration_state = "GUARD_DISABLED"
            return True
        except urllib.error.HTTPError as exc:
            response_body = exc.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"HTTP {exc.code} {exc.reason}; payload={json.dumps(payload, sort_keys=True)}; "
                f"body={response_body}"
            ) from exc

    def stop(self) -> bool:
        return self.send_velocity(MotionCommand())

    def _manual_allowed(self, *, takeover_requested: bool) -> bool:
        now = time.monotonic()
        if not takeover_requested and now - self._last_guard_at < 0.5:
            return self._manual_allowed_cache

        self._last_guard_at = now
        try:
            action = self._get_current_action()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                self._manual_allowed_cache = True
                self.last_status_message = "current action guard: no active action"
                self.last_arbitration_state = "MANUAL_ALLOWED"
                return True
            self.last_status_message = f"current action guard failed: HTTP {exc.code} {exc.reason}"
            print(self.last_status_message, file=sys.stderr, flush=True)
            self._manual_allowed_cache = False
            self.last_arbitration_state = "GUARD_HTTP_ERROR"
            return False
        except (OSError, TimeoutError, urllib.error.URLError) as exc:
            self.last_status_message = f"current action guard failed: {exc}"
            print(self.last_status_message, file=sys.stderr, flush=True)
            self._manual_allowed_cache = False
            self.last_arbitration_state = "GUARD_CONNECTION_ERROR"
            return False

        action_name = find_action_name(action)
        if action_name is None or action_name == ACTION_NAME:
            self._manual_allowed_cache = True
            self.last_status_message = "current action guard: manual allowed"
            self.last_arbitration_state = "MANUAL_ALLOWED"
            return True

        if action_name in NAVIGATION_ACTION_NAMES:
            if self.config.allow_takeover or takeover_requested:
                self.last_status_message = f"manual takeover: canceling current action {action_name}"
                print(self.last_status_message, flush=True)
                self._delete_current_action()
                self._manual_allowed_cache = True
                self.last_arbitration_state = "TAKEOVER_ACTIVE"
                return True

            self.last_status_message = (
                f"manual command blocked: current action is {action_name}. "
                "Use takeover only when manual takeover is intentional."
            )
            print(
                self.last_status_message,
                file=sys.stderr,
                flush=True,
            )
            self._manual_allowed_cache = False
            self.last_arbitration_state = "NAV_BLOCKED"
            return False

        self._manual_allowed_cache = True
        self.last_status_message = f"current action guard: allowed current action {action_name}"
        self.last_arbitration_state = "NON_NAV_ACTION_ALLOWED"
        return True

    def _get_current_action(self) -> Any:
        request = urllib.request.Request(self._current_action_url(), method="GET")
        with urllib.request.urlopen(request, timeout=self.config.timeout_sec) as response:
            data = response.read().decode("utf-8", errors="replace")
        return json.loads(data) if data else None

    def _delete_current_action(self) -> None:
        request = urllib.request.Request(self._current_action_url(), method="DELETE")
        with urllib.request.urlopen(request, timeout=self.config.timeout_sec) as response:
            response.read()

    def _current_action_url(self) -> str:
        parsed = urllib.parse.urlparse(self.config.api_url)
        path = parsed.path.rstrip("/")
        if path.endswith("/actions"):
            current_path = path + "/:current"
        elif path.endswith("/speed"):
            current_path = path[: -len("/speed")] + "/actions/:current"
        else:
            current_path = path + "/actions/:current"
        return urllib.parse.urlunparse(parsed._replace(path=current_path))


class DemoRunner:
    def __init__(
        self,
        config: AppConfig,
        device: InputDevice,
        motion_controller: RobotMotionController,
        *,
        print_raw: bool,
        mapping_mode: bool,
    ) -> None:
        self.config = config
        self.device = device
        self.motion_controller = motion_controller
        self.state = JoystickState()
        self.logic = ControlLogic(config.buttons, config.control)
        self.planner = VelocityPlanner(config)
        self.print_raw = print_raw
        self.mapping_mode = mapping_mode
        self._last_sent_command: MotionCommand | None = None
        self._last_sent_at = 0.0
        self._last_status_at = 0.0
        self._has_sent_active_command = False

    def run(self) -> None:
        print(f"Joystick profile: {self.config.device_profile}", flush=True)
        print(f"Input device: {self.device.name}", flush=True)
        print(f"Transport: {self.config.robot.transport}", flush=True)
        print("Hold the enable button to output non-zero velocity. Press Ctrl+C to stop.", flush=True)

        try:
            while True:
                events = self.device.poll(0.02)
                self.state.mark_alive()
                for event in events:
                    self.state.apply(event)
                    if self.print_raw or self.mapping_mode:
                        print_raw_event(event)

                if self.mapping_mode:
                    self._print_mapping_status()
                    continue

                enabled, _, mode = self.logic.update(self.state)
                takeover_requested = self.state.button(self.config.buttons.takeover)
                command = self.planner.update(self.state, enabled)
                self._print_status(mode, command)
                self._maybe_send(command, enabled, takeover_requested)
        finally:
            try:
                if self._has_sent_active_command:
                    self.motion_controller.stop()
            finally:
                self.device.close()

    def _maybe_send(self, command: MotionCommand, enabled: bool, takeover_requested: bool) -> None:
        now = time.monotonic()
        interval_sec = self.config.control.send_interval_ms / 1000.0
        should_send = False
        has_sent_active_command = self._last_sent_command is not None and not self._last_sent_command.is_zero()

        if not enabled and command.is_zero() and not has_sent_active_command:
            return

        if self._last_sent_command is None:
            should_send = True
        elif self._last_sent_command.is_zero() and not command.is_zero():
            should_send = True
        elif (
            self.config.control.send_zero_on_disable
            and self._last_sent_command is not None
            and not self._last_sent_command.is_zero()
            and command.is_zero()
        ):
            should_send = True
        elif (
            enabled
            and not command.is_zero()
            and self._last_sent_command is not None
            and command_delta(self._last_sent_command, command) >= self.config.control.command_change_threshold
        ):
            should_send = True
        elif enabled and not command.is_zero() and now - self._last_sent_at >= interval_sec:
            should_send = True

        if not should_send:
            return

        try:
            self.motion_controller.send_velocity(command, takeover_requested=takeover_requested)
            self._last_sent_command = command
            self._has_sent_active_command = not command.is_zero()
            self._last_sent_at = now
        except Exception as exc:
            print(f"send velocity failed: {exc}", file=sys.stderr, flush=True)

    def _print_status(self, mode: str, command: MotionCommand) -> None:
        now = time.monotonic()
        if now - self._last_status_at < 0.2:
            return
        self._last_status_at = now
        print(
            f"mode={mode:<12} vx={command.vx:+.3f} vy={command.vy:+.3f} "
            f"omega={command.omega:+.3f}",
            flush=True,
        )

    def _print_mapping_status(self) -> None:
        now = time.monotonic()
        if now - self._last_status_at < 0.5:
            return
        self._last_status_at = now
        axes = " ".join(f"a{k}={v:+.3f}" for k, v in sorted(self.state.axes.items()))
        buttons = " ".join(f"b{k}={v}" for k, v in sorted(self.state.buttons.items()))
        hats = " ".join(f"hat{k}={v}" for k, v in sorted(self.state.hats.items()))
        print(f"AXES {axes} | BUTTONS {buttons} | HATS {hats}", flush=True)


def format_http_status(command: MotionCommand) -> str:
    command = command.rounded()
    return f"vx={command.vx:+.3f} vy={command.vy:+.3f} omega={command.omega:+.3f}"


def find_action_name(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in ("action_name", "actionName", "name"):
            item = value.get(key)
            if isinstance(item, str) and "agent.actions." in item:
                return item
        for item in value.values():
            found = find_action_name(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = find_action_name(item)
            if found:
                return found
    return None


def print_raw_event(event: JoystickEvent) -> None:
    init = " init" if event.is_init else ""
    if isinstance(event.value, tuple):
        value = str(event.value)
    else:
        value = f"{event.value:+.3f}"
    print(f"RAW {event.event_type:<6} {event.number:>2} {value}{init}", flush=True)


def load_config(path: str | None) -> AppConfig:
    data: dict[str, Any] = {}
    if path:
        config_path = path
        if not os.path.isabs(config_path):
            config_path = os.path.join(SCRIPT_DIR, config_path)
        data = load_config_data(config_path)

    return AppConfig(
        device_profile=data.get("device_profile", "beitong_kunpeng_20pro"),
        input_backend=data.get("input_backend", "auto"),
        device=data.get("device", "/dev/input/js0"),
        pygame_index=int(data.get("pygame_index", 0)),
        axes=AxisMap(**data.get("axes", {})),
        buttons=ButtonMap(**data.get("buttons", {})),
        invert=InvertConfig(**data.get("invert", {})),
        control=parse_control_config(data.get("control", {}), data.get("speed_profiles")),
        robot=RobotConfig(**data.get("robot", {})),
    )


def load_config_data(config_path: str) -> dict[str, Any]:
    with open(config_path, "r", encoding="utf-8-sig") as fp:
        if config_path.lower().endswith((".yaml", ".yml")):
            try:
                import yaml  # type: ignore
            except ImportError as exc:
                raise RuntimeError("YAML config requires PyYAML. Run: python -m pip install PyYAML") from exc
            data = yaml.safe_load(fp) or {}
        else:
            data = json.load(fp)
    if not isinstance(data, dict):
        raise ValueError(f"config root must be an object: {config_path}")
    return data


def override_config(config: AppConfig, args: argparse.Namespace) -> AppConfig:
    robot = RobotConfig(
        transport=args.transport or config.robot.transport,
        api_url=args.api_url or config.robot.api_url,
        api_mode=args.api_mode or config.robot.api_mode,
        timeout_sec=args.http_timeout if args.http_timeout is not None else config.robot.timeout_sec,
        current_action_guard=not args.no_current_action_guard and config.robot.current_action_guard,
        allow_takeover=args.allow_takeover or config.robot.allow_takeover,
    )
    control = config.control
    if args.max_vx is not None or args.max_vy is not None or args.max_omega is not None:
        default_profile = control.speed_profiles.get()
        control = control_with_default_profile_limits(
            control,
            args.max_vx if args.max_vx is not None else default_profile.max_vx,
            args.max_vy if args.max_vy is not None else default_profile.max_vy,
            args.max_omega if args.max_omega is not None else default_profile.max_omega,
        )
    if args.deadzone is not None:
        control = replace(
            control,
            deadzone=args.deadzone,
            deadzone_enter=args.deadzone,
            deadzone_exit=min(args.deadzone * 0.75, args.deadzone),
        )
    return AppConfig(
        device_profile=config.device_profile,
        input_backend=args.input_backend or config.input_backend,
        device=args.device or config.device,
        pygame_index=args.pygame_index if args.pygame_index is not None else config.pygame_index,
        axes=config.axes,
        buttons=config.buttons,
        invert=config.invert,
        control=control,
        robot=robot,
    )


def create_input_device(config: AppConfig) -> InputDevice:
    backend = config.input_backend
    if backend == "auto":
        if sys.platform.startswith("win"):
            backend = "xinput"
        elif sys.platform.startswith("linux") and os.path.exists(config.device):
            backend = "linuxjs"
        else:
            backend = "pygame"

    if backend == "linuxjs":
        return LinuxJoystickDevice(config.device)
    if backend == "pygame":
        return PygameJoystickDevice(config.pygame_index)
    if backend == "xinput":
        return XInputJoystickDevice(config.pygame_index)
    raise ValueError(f"unsupported input backend: {backend}")


def create_motion_controller(config: AppConfig) -> RobotMotionController:
    if config.robot.transport == "console":
        return ConsoleMotionController()
    if config.robot.transport == "http":
        return HttpMotionController(config.robot)
    raise ValueError(f"unsupported transport: {config.robot.transport}")


def describe_input_devices() -> list[str]:
    descriptions: list[str] = []

    if sys.platform.startswith("win"):
        try:
            library = load_xinput_library()
            found = 0
            for index in range(4):
                state = XInputState()
                if library.XInputGetState(index, ctypes.byref(state)) == 0:
                    found += 1
                    descriptions.append(f"xinput[{index}]: 已连接")
            if found == 0:
                descriptions.append("xinput: 未检测到已连接手柄")
        except Exception as exc:
            descriptions.append(f"xinput 不可用: {exc}")

    try:
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame  # type: ignore

        pygame.init()
        pygame.joystick.init()
        count = pygame.joystick.get_count()
        descriptions.append(f"pygame 手柄数量: {count}")
        for index in range(count):
            joystick = pygame.joystick.Joystick(index)
            joystick.init()
            descriptions.append(
                f"pygame[{index}]: {joystick.get_name()} "
                f"axes={joystick.get_numaxes()} buttons={joystick.get_numbuttons()}"
            )
            joystick.quit()
        pygame.joystick.quit()
        pygame.quit()
    except Exception as exc:
        descriptions.append(f"pygame 不可用: {exc}")

    if sys.platform.startswith("linux"):
        paths = sorted(glob.glob("/dev/input/js*"))
        descriptions.append(f"linuxjs 设备: {', '.join(paths) if paths else '无'}")
        for path in paths:
            try:
                device = LinuxJoystickDevice(path)
                descriptions.append(f"{path}: {device.name}")
                device.close()
            except Exception as exc:
                descriptions.append(f"{path}: 不可用: {exc}")

    if not any(line.startswith("xinput[") or line.startswith("pygame[") or line.startswith("/dev/input/js") for line in descriptions):
        descriptions.append("未检测到手柄。请确认接收器已插入、手柄已开机/唤醒，并关闭可能独占手柄的程序。")

    return descriptions


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Beitong joystick controller Scheme A demo.")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to YAML/JSON profile config.")
    parser.add_argument("--list-devices", action="store_true", help="List visible joystick devices and exit.")
    parser.add_argument("--input-backend", choices=("auto", "linuxjs", "pygame", "xinput"), help="Joystick input backend.")
    parser.add_argument("--device", help="Linux joystick device path, for example /dev/input/js0.")
    parser.add_argument("--pygame-index", type=int, help="Pygame joystick index.")
    parser.add_argument("--transport", choices=("console", "http"), help="Robot motion transport.")
    parser.add_argument("--api-url", help="Robot HTTP endpoint.")
    parser.add_argument("--api-mode", choices=("manual_action", "speed"), help="HTTP payload shape.")
    parser.add_argument("--http-timeout", type=float, help="HTTP timeout in seconds.")
    parser.add_argument("--allow-takeover", action="store_true", help="Allow manual control to cancel current action.")
    parser.add_argument(
        "--no-current-action-guard",
        action="store_true",
        help="Disable GET /actions/:current guard before HTTP manual commands.",
    )
    parser.add_argument("--max-vx", type=float, help="Override max vx in m/s.")
    parser.add_argument("--max-vy", type=float, help="Override max vy in m/s.")
    parser.add_argument("--max-omega", type=float, help="Override max omega in rad/s.")
    parser.add_argument("--deadzone", type=float, help="Override stick deadzone.")
    parser.add_argument("--print-raw", action="store_true", help="Print raw joystick events.")
    parser.add_argument("--mapping-mode", action="store_true", help="Print raw axes/buttons for mapping confirmation.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    if args.list_devices:
        for line in describe_input_devices():
            print(line)
        return 0

    config = override_config(load_config(args.config), args)

    if not 0.0 <= config.control.deadzone < 1.0:
        print("deadzone must be >= 0.0 and < 1.0", file=sys.stderr)
        return 2
    if config.control.enable_mode not in ("hold", "toggle"):
        print("enable_mode must be hold or toggle", file=sys.stderr)
        return 2

    try:
        device = create_input_device(config)
        motion_controller = create_motion_controller(config)
        runner = DemoRunner(
            config,
            device,
            motion_controller,
            print_raw=args.print_raw,
            mapping_mode=args.mapping_mode,
        )
        runner.run()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
        return 0
    except FileNotFoundError as exc:
        print(f"device not found: {exc}", file=sys.stderr)
        return 1
    except PermissionError as exc:
        print(f"permission denied: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

