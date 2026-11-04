#!/usr/bin/env python3
"""Minimal pygame joystick polling check."""

from __future__ import annotations

import os
import time

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # type: ignore


def main() -> int:
    pygame.init()
    pygame.joystick.init()
    count = pygame.joystick.get_count()
    print(f"joystick count: {count}", flush=True)
    if count <= 0:
        return 1

    joystick = pygame.joystick.Joystick(0)
    joystick.init()
    print(
        f"name: {joystick.get_name()} axes={joystick.get_numaxes()} "
        f"buttons={joystick.get_numbuttons()} hats={joystick.get_numhats()}",
        flush=True,
    )
    print("Move sticks / press buttons. Ctrl+C to stop.", flush=True)

    try:
        while True:
            pygame.event.pump()
            axes = " ".join(f"a{i}={joystick.get_axis(i):+.3f}" for i in range(joystick.get_numaxes()))
            buttons = " ".join(f"b{i}={joystick.get_button(i)}" for i in range(joystick.get_numbuttons()))
            hats = " ".join(f"h{i}={joystick.get_hat(i)}" for i in range(joystick.get_numhats()))
            print(f"{axes} | {buttons} | {hats}", flush=True)
            time.sleep(0.2)
    except KeyboardInterrupt:
        print("\nstopped", flush=True)
        return 0
    finally:
        joystick.quit()
        pygame.joystick.quit()
        pygame.quit()


if __name__ == "__main__":
    raise SystemExit(main())
