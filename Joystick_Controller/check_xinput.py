#!/usr/bin/env python3
"""Minimal Windows XInput joystick polling check."""

from __future__ import annotations

import time

from joystick_controller_demo import XInputJoystickDevice


def main() -> int:
    device = XInputJoystickDevice(0)
    print(f"name: {device.name}", flush=True)
    print("移动摇杆/按按钮观察输出，Ctrl+C 退出。", flush=True)

    try:
        while True:
            events = device.poll(0.2)
            for event in events:
                print(f"{event.event_type}{event.number}={event.value}", flush=True)
    except KeyboardInterrupt:
        print("\n已停止", flush=True)
        return 0
    finally:
        device.close()


if __name__ == "__main__":
    raise SystemExit(main())
