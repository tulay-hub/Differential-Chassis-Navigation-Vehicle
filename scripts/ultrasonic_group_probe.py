#!/usr/bin/env python3
"""Bounded E09 grouped-read benchmark; does not stop services or write registers."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import signal
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.ultrasonic_data import SENSORS
from scripts.ultrasonic_monitor import DEFAULT_PORT


def summarize(samples, duration):
    channels = []
    for key, label, channel in SENSORS:
        rows = samples[key]
        times = [row[0] for row in rows]
        intervals = [b-a for a, b in zip(times, times[1:]) if b > a]
        counts = Counter(state or 'unknown' for _, state, _ in rows)
        values = [raw for _, state, raw in rows if state == 'ok' and isinstance(raw, int) and not isinstance(raw, bool)]
        channels.append({
            'id': key, 'label': label, 'channel': channel,
            'updates': len(rows),
            'update_hz': round((len(times)-1)/(times[-1]-times[0]), 3) if len(times) > 1 else None,
            'valid_value_hz': round(counts.get('ok', 0)/duration, 3),
            'max_interval_s': round(max(intervals), 3) if intervals else None,
            'states': dict(counts),
            'raw_min': min(values) if values else None,
            'raw_median': round(statistics.median(values), 1) if values else None,
            'raw_max': max(values) if values else None,
        })
    return channels


def probe(port=DEFAULT_PORT, seconds=20.0):
    if not 1 <= seconds <= 60:
        raise ValueError('测试时长必须为 1～60 秒')
    samples = {key: [] for key, _, _ in SENSORS}
    last = {}
    with tempfile.TemporaryDirectory(prefix='e09-group-probe-') as folder:
        path = Path(folder)/'status.json'
        process = subprocess.Popen(
            [sys.executable, '-B', str(ROOT/'scripts/ultrasonic_bridge.py'), '--grouped',
             '--port', port, '--snapshot', str(path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
        start = time.monotonic()
        failure = None
        try:
            while time.monotonic()-start < seconds:
                if process.poll() is not None:
                    failure = '采集进程提前退出'
                    break
                try:
                    frame = json.loads(path.read_text())
                    if frame.get('state') == 'offline':
                        failure = str(frame.get('message') or '采集服务不可用')
                        break
                    for key, _, _ in SENSORS:
                        row = (frame.get('readings') or {}).get(key) or {}
                        stamp = row.get('sample_monotonic')
                        if not isinstance(stamp, (int, float)) or isinstance(stamp, bool) or not math.isfinite(stamp):
                            continue
                        if key in last and stamp > last[key]:
                            samples[key].append((stamp, row.get('state'), row.get('raw')))
                        last[key] = stamp
                except FileNotFoundError:
                    pass  # Initial E09 identity checks are still in progress.
                except (OSError, ValueError, TypeError):
                    failure = '临时快照读取失败'
                    break
                time.sleep(.01)
        finally:
            if process.poll() is None:
                try:
                    process.send_signal(signal.SIGINT)
                except ProcessLookupError:
                    pass
            try:
                _out, stderr = process.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                try:
                    _out, stderr = process.communicate(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    _out, stderr = process.communicate()
                    failure = failure or '采集进程未能正常退出，请检查串口设置'
        if failure:
            detail = stderr.decode('utf-8', 'replace').strip()[-500:] if stderr else ''
            raise RuntimeError(failure + (': ' + detail if detail else ''))
        if process.returncode not in (0, 130):
            raise RuntimeError('采集进程退出异常，状态码 ' + str(process.returncode))
        elapsed = time.monotonic()-start
        result = summarize(samples, elapsed)
        if not all(row['updates'] >= 2 for row in result):
            raise RuntimeError('测试时间内没有采齐六路数据')
        return {'duration_s': round(elapsed, 2), 'mode': 'grouped_candidate',
                'note': '更新频率基于各组请求开始时间；声学串扰和测距精度需另行实测',
                'channels': result}


def main():
    parser = argparse.ArgumentParser(description='只读测试 E09 分组采集；不会自动停启其他服务')
    parser.add_argument('--port', default=DEFAULT_PORT)
    parser.add_argument('--seconds', type=float, default=20)
    args = parser.parse_args()
    print(json.dumps(probe(args.port, args.seconds), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as error:
        print('超声波分组测试失败：' + str(error), file=sys.stderr)
        raise SystemExit(1)
