#!/usr/bin/env python3
"""ZLAC8015D V4 Modbus RTU diagnostics: function 03 only, no motion commands.

Uses Linux stdlib only. Run on the controller host with serial permissions.
All termios and optional RS485 changes are restored on exit.
"""
import argparse
import datetime
import fcntl
import json
import os
import select
import struct
import termios
import time


READS = {"faults": (0x20A5, 2), "feedback": (0x20A0, 17),
         "communication": (0x2000, 5), "mode": (0x200D, 2),
         "encoder_left": (0x2030, 1), "encoder_right": (0x2060, 1)}


def crc16(data):
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value


def request(node, name):
    if not 1 <= node <= 127:
        raise ValueError("Only documented node IDs 1..127 are permitted")
    address, count = READS[name]
    payload = struct.pack(">BBHH", node, 3, address, count)
    return payload + struct.pack("<H", crc16(payload))


def parse_response(raw, node, count):
    # Search through noise/echo, requiring exact address, function, length and CRC.
    for offset in range(len(raw)):
        view = raw[offset:]
        if len(view) < 5 or view[0] != node or view[1] not in (3, 0x83):
            continue
        size = 5 if view[1] == 0x83 else 5 + count * 2
        frame = view[:size]
        if len(frame) != size or crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
            continue
        if frame[1] == 0x83:
            return {"exception": frame[2], "frame": frame.hex(" ")}
        if frame[2] == count * 2:
            return {"registers": list(struct.unpack(">" + "H" * count, frame[3:-2])),
                    "frame": frame.hex(" ")}
    return None


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def decode(name, values):
    if name == "feedback":
        v = values
        return {"firmware_raw": v[0], "bus_voltage_V": v[1] / 100,
                "status_hex": f"0x{v[2]:04X}", "hall_left": v[3] >> 8,
                "hall_right": v[3] & 255, "temperature_left_C": signed(v[4] >> 8, 8),
                "temperature_right_C": signed(v[4] & 255, 8),
                "fault_left_hex": f"0x{v[5]:04X}", "fault_right_hex": f"0x{v[6]:04X}",
                "encoder_left_counts": signed(v[7] << 16 | v[8], 32),
                "encoder_right_counts": signed(v[9] << 16 | v[10], 32),
                "speed_left_rpm": signed(v[11], 16) / 10,
                "speed_right_rpm": signed(v[12], 16) / 10,
                "current_left_A": signed(v[13], 16) / 10,
                "current_right_A": signed(v[14], 16) / 10,
                "host_connection_raw": v[15], "driver_temperature_C": signed(v[16], 16) / 10}
    if name == "communication":
        return dict(zip(["watchdog_ms", "node_id", "baud_enum", "input_bits", "output_bits"], values))
    if name == "faults":
        return {"left_hex": f"0x{values[0]:04X}", "right_hex": f"0x{values[1]:04X}"}
    if name == "mode":
        return {"mode_raw": values[0], "control_word_raw": values[1]}
    return {"encoder_lines": values[0], "expected_quadrature_counts_per_turn": values[0] * 4}


def emit(**event):
    print(json.dumps({"time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      **event}, ensure_ascii=False), flush=True)


class Port:
    def __init__(self, path, baud, rs485):
        self.path, self.baud, self.rs485 = path, baud, rs485
        self.fd, self.old, self.old485 = None, None, None

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.ioctl(self.fd, termios.TIOCEXCL)
            self.old = termios.tcgetattr(self.fd)
            if self.rs485 != "current":
                saved485 = fcntl.ioctl(self.fd, 0x542E, bytes(32))
                flags = 3 if self.rs485 == "enabled-high" else 5
                fcntl.ioctl(self.fd, 0x542F, struct.pack("8I", flags, 0, 0, 0, 0, 0, 0, 0))
                self.old485 = saved485
            speed = getattr(termios, "B" + str(self.baud))
            attrs = termios.tcgetattr(self.fd)
            attrs[:6] = [0, 0, termios.CS8 | termios.CLOCAL | termios.CREAD, 0, speed, speed]
            attrs[6][termios.VMIN], attrs[6][termios.VTIME] = 0, 0
            termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        if self.fd is not None:
            try:
                if self.old485 is not None:
                    fcntl.ioctl(self.fd, 0x542F, self.old485)
            finally:
                try:
                    if self.old is not None:
                        termios.tcsetattr(self.fd, termios.TCSANOW, self.old)
                finally:
                    try:
                        fcntl.ioctl(self.fd, termios.TIOCNXCL)
                    finally:
                        os.close(self.fd)
                        self.fd = None

    def query(self, node, name, timeout):
        tx = request(node, name)
        termios.tcflush(self.fd, termios.TCIFLUSH)
        start = time.monotonic()
        sent = os.write(self.fd, tx)
        if sent != len(tx):
            raise OSError("Incomplete serial write")
        termios.tcdrain(self.fd)
        raw = bytearray()
        result = None
        deadline = start + timeout
        while time.monotonic() < deadline:
            if select.select([self.fd], [], [], max(0, deadline-time.monotonic()))[0]:
                part = os.read(self.fd, 4096)
                if part:
                    raw.extend(part)
                    result = parse_response(raw, node, READS[name][1])
                    if result:
                        break
                else:
                    time.sleep(0.002)
        event = {"port": self.path, "baud": self.baud, "rs485": self.rs485, "node": node,
                 "query": name, "tx": tx.hex(" "), "rx": bytes(raw).hex(" "),
                 "elapsed_ms": round((time.monotonic()-start)*1000, 2),
                 "valid_reply": result is not None}
        if result:
            event.update(result)
            if "registers" in result:
                event["decoded"] = decode(name, result["registers"])
        emit(**event)
        time.sleep(0.03)
        return result


def self_test():
    assert request(1, "faults").hex() == "010320a50002dfe8"
    sample = bytes.fromhex("01030400640064ba07")
    assert parse_response(sample, 1, 2)["registers"] == [100, 100]
    assert parse_response(sample[:-1] + b"\0", 1, 2) is None
    assert parse_response(request(1, "faults"), 1, 2) is None
    assert signed(0xFFFFFFFF, 32) == -1
    assert signed(0xFFFFFF00, 32) == -256
    emit(self_test="PASS", known_vectors="manufacturer request and response, CRC rejection, echo rejection, signed counts")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    # J5 -> JCOM1 was verified on this EMB-3582-V11 as ttyVIZ1.
    # ttyS4/ttyS7 are the separate COM12 header, not this RS485 connection.
    parser.add_argument("--ports", nargs="+", default=["/dev/ttyVIZ1"])
    parser.add_argument("--baud", type=int, choices=[9600, 19200, 38400, 57600, 115200], default=115200)
    parser.add_argument("--ids", nargs="+", type=int, default=[1])
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=0.3)
    parser.add_argument("--rs485", choices=["current", "enabled-high", "enabled-low"], default="current")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.samples < 1 or args.timeout <= 0 or any(not 1 <= n <= 127 for n in args.ids):
        parser.error("samples and timeout must be positive; node IDs must be 1..127")
    found = False
    for path in args.ports:
        try:
            with Port(path, args.baud, args.rs485) as port:
                for node in args.ids:
                    reply = port.query(node, "faults", args.timeout)
                    if reply is None:
                        continue
                    found = True
                    if "exception" in reply:
                        continue
                    for name in ["communication", "mode", "encoder_left", "encoder_right"]:
                        port.query(node, name, args.timeout)
                    for _ in range(args.samples):
                        port.query(node, "feedback", args.timeout)
                        time.sleep(0.2)
        except (OSError, ValueError) as error:
            emit(port=path, error=str(error))
    emit(summary="valid Modbus reply received" if found else "no valid Modbus reply", found=found)
    raise SystemExit(0 if found else 2)


if __name__ == "__main__":
    main()
