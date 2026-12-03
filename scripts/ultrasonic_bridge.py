#!/usr/bin/env python3
"""Single read-only E09 collector for the web diagnostics page."""

import argparse
import errno
from pathlib import Path
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from car_base.ultrasonic_data import DEFAULT_SNAPSHOT, SENSORS, sample, write_snapshot
from scripts.ultrasonic_monitor import DEFAULT_PORT, ProtocolError, SerialPort, check_identity


# E09 forbids simultaneous triggering of interfaces in the same hardware pair:
# (1,5), (2,4), (3,7), (6,8).  The following contiguous pairs do not conflict.
GROUPS = ((('right_front', 1), ('front', 2)),
          (('left_front', 4), ('left_rear', 5)),
          (('rear', 7), ('right_rear', 8)))
MIN_GROUP_RETRIGGER_S = 0.20


def collect(port_path, snapshot_path, *, cycles=None, timeout=1.0, interval=0.02, retry=3.0, grouped=False):
    completed = 0
    while cycles is None or completed < cycles:
        readings = {}
        try:
            with SerialPort(port_path, 9600) as port:
                check_identity(port, 1, 9600, timeout)
                write_snapshot(snapshot_path, 'online', readings)
                groups = GROUPS if grouped else tuple(((key, channel),) for key, _label, channel in SENSORS)
                last_trigger = {}
                while cycles is None or completed < cycles:
                    for group in groups:
                        if grouped:
                            now = time.monotonic()
                            wait = max((last_trigger.get(channel, now - MIN_GROUP_RETRIGGER_S) + MIN_GROUP_RETRIGGER_S - now
                                        for _key, channel in group), default=0)
                            if wait > 0:
                                time.sleep(wait)
                        started = time.monotonic()
                        for _key, channel in group:
                            last_trigger[channel] = started
                        try:
                            if len(group) == 1:
                                values = [port.read_register(1, 0x0105 + group[0][1], timeout)]
                            else:
                                values = port.read_registers(1, 0x0105 + group[0][1], len(group), timeout)
                                if values is None:
                                    values = [None] * len(group)
                            for (key, _channel), value in zip(group, values):
                                # A group can take time to return; its request start is a
                                # conservative timestamp instead of pretending it is newer.
                                readings[key] = sample(value, now=started if grouped else None)
                        except ProtocolError:
                            for key, _channel in group:
                                readings[key] = sample(None, now=started if grouped else None, error=True)
                        write_snapshot(snapshot_path, 'online', readings)
                        if interval:
                            time.sleep(interval)
                    completed += 1
        except (OSError, RuntimeError, ValueError, ProtocolError) as error:
            if isinstance(error, OSError) and error.errno in (errno.EBUSY, errno.EACCES):
                message = '串口正被其他程序使用或权限不足'
            else:
                message = str(error)[:150] or '超声波串口暂不可用'
            write_snapshot(snapshot_path, 'offline', {}, message)
            if cycles is not None:
                raise
            time.sleep(retry)


def main():
    parser = argparse.ArgumentParser(description='E09 超声波只读采集与网页快照')
    parser.add_argument('--port', default=DEFAULT_PORT)
    parser.add_argument('--snapshot', default=str(DEFAULT_SNAPSHOT))
    parser.add_argument('--cycles', type=int, default=None)
    parser.add_argument('--poll-gap-ms', type=int, default=20,
                        help='每次应答后的等待时间，默认 20 ms，最少 5 ms（9600 8N1）')
    parser.add_argument('--grouped', action='store_true',
                        help='实验性受控模式分组读取；需先验证探头串扰和实际更新频率')
    args = parser.parse_args()
    if args.cycles is not None and args.cycles < 1:
        parser.error('cycles 必须大于 0')
    if args.poll_gap_ms < 5:
        parser.error('--poll-gap-ms 不能小于 5')
    collect(args.port, args.snapshot, cycles=args.cycles, interval=args.poll_gap_ms / 1000,
            grouped=args.grouped)


def interrupt(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        pass
