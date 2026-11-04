#!/usr/bin/env python3
"""ZLAC8015D V4 bounded wheel jog. Defaults to read-only status.

Example after BOTH wheels are supported and emergency stop is accessible:
  sudo python3 zlac_wheel_control.py jog --left-rpm 5 --right-rpm 0 --seconds 2 --wheels-supported
Left/right name controller channels. User confirmed --left-rpm drives the
vehicle LEFT wheel: positive=forward, negative=backward (reverse inferred).
User confirmed --right-rpm drives the vehicle RIGHT wheel: positive=backward,
negative=forward (reverse inferred). Arguments retain controller-channel semantics.
"""
import argparse
import json
import math
import os
import select
import signal
import struct
import termios
import time

from zlac_readonly_probe import Port, crc16, decode, emit, parse_response

READS = {"feedback": (0x20A0, 17), "watchdog": (0x2000, 1),
         "mode_sync": (0x200D, 3), "resolution": (0x2022, 1),
         "ramps": (0x2080, 6), "targets": (0x2088, 2)}
WATCHDOG_MS = 500


class ControlError(RuntimeError):
    pass


class Bus:
    def __init__(self, fd, node=1, timeout=0.12):
        self.fd, self.node, self.timeout = fd, node, timeout

    def exchange(self, body, read_count=None):
        tx = body + struct.pack("<H", crc16(body))
        termios.tcflush(self.fd, termios.TCIFLUSH)
        start = time.monotonic()
        if os.write(self.fd, tx) != len(tx):
            raise ControlError("Incomplete serial write")
        termios.tcdrain(self.fd)
        raw = bytearray()
        expected = tx if body[1] == 6 else (
            body[:6] + struct.pack("<H", crc16(body[:6])) if body[1] == 16 else None)
        while time.monotonic() - start < self.timeout:
            remaining = max(0, self.timeout - (time.monotonic() - start))
            if not select.select([self.fd], [], [], remaining)[0]:
                break
            part = os.read(self.fd, 4096)
            if not part:
                time.sleep(0.001)
                continue
            raw.extend(part)
            if read_count is not None:
                parsed = parse_response(raw, self.node, read_count)
                if parsed and "exception" in parsed:
                    raise ControlError(f"Modbus exception {parsed['exception']}")
                if parsed:
                    return parsed["registers"]
            elif expected in raw:
                emit(event="write_ack", tx=tx.hex(" "), rx=bytes(raw).hex(" "))
                time.sleep(0.005)
                return
            else:
                for i in range(max(0, len(raw) - 4)):
                    frame = raw[i:i+5]
                    if (frame[:2] == bytes([self.node, body[1] | 128]) and
                            crc16(frame[:-2]) == int.from_bytes(frame[-2:], "little")):
                        raise ControlError(f"Modbus write exception {frame[2]}")
        raise ControlError(f"No valid reply: TX={tx.hex(' ')} RX={bytes(raw).hex(' ')}")

    def read(self, name):
        addr, count = READS[name]
        return self.exchange(struct.pack(">BBHH", self.node, 3, addr, count), count)

    def write_register(self, address, value):
        if not ((address == 0x2000 and value == WATCHDOG_MS) or
                (address == 0x200E and value in (7, 8))):
            raise ValueError("Register write is outside the bounded jog whitelist")
        self.exchange(struct.pack(">BBHH", self.node, 6, address, value))

    def speeds(self, left_raw, right_raw):
        if any(not isinstance(v, int) or abs(v) > 100 for v in (left_raw, right_raw)):
            raise ValueError("Raw speed exceeds jog limit")
        self.exchange(struct.pack(">BBHHBhh", self.node, 16, 0x2088, 2, 4, left_raw, right_raw))


def feedback(bus):
    value = decode("feedback", bus.read("feedback"))
    emit(event="feedback", **value)
    return value


def no_faults(value):
    if any(value[key] != "0x0000" for key in ("fault_left_hex", "fault_right_hex")):
        raise ControlError("Controller reports a fault; no automatic fault clearing is permitted")


def stationary(value):
    return max(abs(value["speed_left_rpm"]), abs(value["speed_right_rpm"])) <= 0.2


def status(bus):
    value = feedback(bus)
    for name in ("watchdog", "mode_sync", "resolution", "ramps", "targets"):
        emit(event="configuration", name=name, registers=bus.read(name))
    return value


def stop(bus):
    """Try both zero speed and stop even if either ACK fails. Never enable here."""
    errors = []
    try:
        bus.speeds(0, 0)
    except Exception as error:
        errors.append("zero_speed: " + str(error))
    # The stop command is sent independently, before any potentially failing feedback.
    try:
        bus.write_register(0x200E, 7)
    except Exception as error:
        errors.append("stop_command: " + str(error))
    deadline = time.monotonic() + 3
    consecutive = 0
    last = None
    while time.monotonic() < deadline:
        try:
            last = feedback(bus)
            unlocked = int(last["status_hex"], 16) & 0xC1C1 == 0
            consecutive = consecutive + 1 if stationary(last) and unlocked else 0
            if consecutive >= 3:
                targets = bus.read("targets")
                control = bus.read("mode_sync")[1]
                verified = targets == [0, 0] and control == 7
                emit(event="stop_result", verified=verified, targets=targets,
                     control_word=control, command_errors=errors)
                if not verified:
                    raise ControlError("Stop readback does not match zero targets/control word 7")
                return last
        except Exception as error:
            errors.append("stop_feedback: " + str(error))
        time.sleep(0.08)
    emit(event="stop_result", verified=False, command_errors=errors)
    raise ControlError("Could not verify stopped/unlocked state; use the physical emergency stop")


def validate_jog(left, right, seconds):
    if any(not math.isfinite(x) for x in (left, right, seconds)):
        raise ValueError("Jog arguments must be finite")
    if max(abs(left), abs(right)) > 10 or max(abs(left), abs(right)) == 0:
        raise ValueError("Use a nonzero speed within +/-10 RPM")
    if not 0 < seconds <= 5:
        raise ValueError("Jog duration must be greater than 0 and at most 5 seconds")


def jog(bus, left, right, seconds):
    validate_jog(left, right, seconds)
    initial = feedback(bus)
    no_faults(initial)
    if not stationary(initial) or int(initial["status_hex"], 16) & 0xC1C1:
        raise ControlError("Initial state is moving, enabled, stopped by emergency, or alarmed")
    mode, control, sync = bus.read("mode_sync")
    factor = bus.read("resolution")[0]
    ramps = bus.read("ramps")
    previous_watchdog = bus.read("watchdog")[0]
    if mode != 3 or sync != 1 or control not in (0, 7):
        raise ControlError("Expected disabled speed mode and synchronous control; inspect configuration")
    if not 1 <= factor <= 10:
        raise ControlError("Unsupported speed resolution; inspect configuration")
    if max(ramps[:4]) > 1000:
        raise ControlError("Ramp exceeds 1000 ms; inspect configuration before short jog")
    raw = [round(left * factor), round(right * factor)]
    if any(abs(v / factor - rpm) > 0.01 for v, rpm in zip(raw, (left, right))):
        raise ValueError("Requested RPM cannot be represented by the current speed resolution")
    emit(event="jog_plan", left_rpm=left, right_rpm=right, seconds=seconds,
         resolution_divisor=factor, raw_targets=raw, previous_watchdog_ms=previous_watchdog,
         watchdog_ms=WATCHDOG_MS, ramps_ms=ramps, eeprom_save=False)
    samples = []
    started = None
    # Any write may have reached the drive even when its ACK is lost.
    # Enter cleanup before the FIRST write, not only after enable succeeds.
    try:
        bus.write_register(0x2000, WATCHDOG_MS)
        if bus.read("watchdog") != [WATCHDOG_MS]:
            raise ControlError("Watchdog readback mismatch")
        bus.speeds(0, 0)
        if bus.read("targets") != [0, 0]:
            raise ControlError("Initial zero target readback mismatch")
        bus.write_register(0x200E, 8)
        enabled = feedback(bus)
        no_faults(enabled)
        if int(enabled["status_hex"], 16) & 0xC0C0 != 0x4040 or not stationary(enabled):
            raise ControlError("Expected stationary enabled state before applying speed")
        started = time.monotonic()
        deadline = started + seconds
        while time.monotonic() < deadline:
            tick = time.monotonic()
            bus.speeds(*raw)
            current = feedback(bus)
            samples.append(current)
            no_faults(current)
            for side, rpm in zip(("left", "right"), (left, right)):
                actual = current[f"speed_{side}_rpm"]
                limit = 0.5 if rpm == 0 else max(2, abs(rpm) * 1.5)
                if abs(actual) > limit:
                    raise ControlError(f"{side} wheel speed {actual} exceeds jog limit {limit}")
                if rpm and actual * rpm < -0.5:
                    raise ControlError(f"{side} feedback direction disagrees with command")
            time.sleep(max(0, min(0.1 - (time.monotonic() - tick), deadline-time.monotonic())))
    finally:
        final = stop(bus)
    emit(event="jog_result", completed=True, requested_seconds=seconds,
         total_with_stop_seconds=round(time.monotonic()-started, 3), feedback_samples=len(samples),
         peak_left_rpm=max((abs(s["speed_left_rpm"]) for s in samples), default=0),
         peak_right_rpm=max((abs(s["speed_right_rpm"]) for s in samples), default=0),
         delta_left_counts=final["encoder_left_counts"]-initial["encoder_left_counts"],
         delta_right_counts=final["encoder_right_counts"]-initial["encoder_right_counts"],
         counts_per_turn=16384, final=final)


def interrupted(signum, frame):
    raise ControlError(f"Interrupted by signal {signum}; attempting stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=["status", "jog", "stop"], default="status")
    parser.add_argument("--port", default="/dev/ttyVIZ1")
    parser.add_argument("--node", type=int, choices=range(1, 128), default=1)
    parser.add_argument("--left-rpm", type=float, default=5,
                        help="Controller LEFT channel -> vehicle LEFT wheel; positive forward, negative backward")
    parser.add_argument("--right-rpm", type=float, default=0,
                        help="Controller RIGHT channel -> vehicle RIGHT wheel; positive backward, negative forward")
    parser.add_argument("--seconds", type=float, default=2)
    parser.add_argument("--wheels-supported", action="store_true",
                        help="Confirm both wheels supported, chassis secured, emergency stop accessible")
    args = parser.parse_args()
    if args.command == "jog":
        if not args.wheels_supported:
            parser.error("Jog requires --wheels-supported after physically securing the chassis")
        validate_jog(args.left_rpm, args.right_rpm, args.seconds)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        with Port(args.port, 115200, "current") as port:
            bus = Bus(port.fd, args.node)
            if args.command == "jog":
                jog(bus, args.left_rpm, args.right_rpm, args.seconds)
            elif args.command == "stop":
                stop(bus)
            else:
                status(bus)
    except (ControlError, OSError, ValueError) as error:
        emit(event="error", message=str(error))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
