"""Read-only six-sensor snapshots shared by the collector and web server."""

import json
import math
import os
from pathlib import Path
import time


DEFAULT_SNAPSHOT = Path(os.environ.get('CAR_ULTRASONIC_SNAPSHOT', '/run/car-ultrasonic/status.json'))
SENSORS = (
    ('front', '前中', 2), ('rear', '后中', 7),
    ('left_front', '左前', 4), ('left_rear', '左后', 5),
    ('right_front', '右前', 1), ('right_rear', '右后', 8),
)
COLLECTOR_STALE_S = 4.0
SAMPLE_STALE_S = 8.0


def classify(value):
    """Never interpret a device exception or missing sample as a distance."""
    if value is None:
        return 'timeout'
    if value == 0xFFFD:
        return 'no_echo'
    if value == 0xFFFE:
        return 'interference'
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0 or value >= 0xFFFC:
        return 'invalid'
    return 'ok'


def sample(value, now=None, error=False):
    state = 'error' if error else classify(value)
    return {'state': state, 'raw': value if isinstance(value, int) and not isinstance(value, bool) else None,
            'sample_monotonic': time.monotonic() if now is None else now}


def write_snapshot(path, state, readings, message='', now=None):
    """Replace a private runtime snapshot atomically; the web process only reads it."""
    path = Path(path)
    payload = {'state': state, 'message': message, 'updated_monotonic': time.monotonic() if now is None else now,
               'readings': readings}
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(payload, stream, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    os.replace(temporary, path)


def _age(now, stamp):
    if isinstance(stamp, bool) or not isinstance(stamp, (float, int)) or not math.isfinite(stamp):
        return None
    age = now - stamp
    return age if 0 <= age else None


def read_snapshot(path=DEFAULT_SNAPSHOT, now=None):
    """Return a sanitized snapshot; stale samples cannot retain an old distance."""
    now = time.monotonic() if now is None else now
    result = {'state': 'offline', 'message': '超声波采集服务未运行',
              'unit': 'assumed_mm', 'unit_confirmed': False, 'sensors': []}
    data = {}
    try:
        with Path(path).open('rb') as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError('snapshot too large')
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError('invalid snapshot')
        updated_age = _age(now, data.get('updated_monotonic'))
        if updated_age is None or updated_age > COLLECTOR_STALE_S:
            result.update(state='stale', message='超声波采集数据已过期')
        elif data.get('state') == 'online' and isinstance(data.get('readings'), dict):
            result.update(state='online', message='数据持续更新')
        else:
            result['message'] = str(data.get('message') or '超声波采集暂不可用')[:150]
    except (OSError, ValueError, TypeError, UnicodeError):
        data = {}
    for key, label, channel in SENSORS:
        row = {'id': key, 'label': label, 'channel': channel, 'state': 'offline',
               'raw': None, 'distance_cm_estimate': None, 'age_s': None}
        reading = (data.get('readings') or {}).get(key, {}) if isinstance(data.get('readings'), dict) else {}
        if result['state'] == 'online' and isinstance(reading, dict):
            age = _age(now, reading.get('sample_monotonic'))
            row['age_s'] = round(age, 2) if age is not None else None
            if age is None:
                row['state'] = 'waiting'
            elif age > SAMPLE_STALE_S:
                row['state'] = 'stale'
            elif reading.get('state') == 'error':
                row['state'] = 'error'
            else:
                value = reading.get('raw')
                row['state'] = classify(value)
                if isinstance(value, int) and not isinstance(value, bool):
                    row['raw'] = value
                if row['state'] == 'ok':
                    row['distance_cm_estimate'] = round(value / 10.0, 1)
        elif result['state'] == 'stale':
            row['state'] = 'stale'
        result['sensors'].append(row)
    if result['state'] == 'online' and any(row['state'] in ('timeout', 'error', 'stale') for row in result['sensors']):
        result.update(state='degraded', message='部分探头数据暂不可用')
    return result
