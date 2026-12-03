"""Read the platform's navigation log and persisted runs on legacy gateways."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from .h7_gateway_client import GatewayError, GatewayUnavailable

LOG = Path.home() / 'algorithm_ws/logs/platform/navigation.log'
DATABASE = Path(__file__).resolve().parents[1] / 'data/h7_gateway/jobs.sqlite3'


def log_tail(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {'available': False, 'source': 'navigation.log', 'text': '本次尚未生成导航运行日志', 'truncated': False}
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError('无效日志文件')
        start = max(0, info.st_size - 65536)
        stream.seek(start)
        raw = stream.read(65536)
    if start:
        raw = raw.partition(b'\n')[2]
    text = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', raw.decode('utf-8', errors='replace'))
    lines = re.sub(r'(?im)^.*(?:password|authorization|cookie|token)["\x27]?\s*[:=].*$', '[已隐藏敏感日志行]', text).splitlines()
    return {'available': True, 'source': 'navigation.log', 'text': '\n'.join(lines[-200:]),
            'truncated': bool(start or len(lines) > 200), 'updated_at_s': info.st_mtime}


def stored_run(db, op, args):
    if op == 'run_detail':
        row = db.execute('SELECT record FROM jobs WHERE job_id=?', (args['job_id'],)).fetchone()
        job = json.loads(row[0]) if row else {}
        if job.get('kind') != 'navigate':
            raise ValueError('导航记录不存在')
        job.pop('wait_token', None)
        events = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_events'").fetchone():
            rows = db.execute('SELECT event_id,at_s,state,detail FROM job_events WHERE job_id=? ORDER BY event_id DESC LIMIT 201', (args['job_id'],)).fetchall()
            events = [dict(json.loads(detail), event_id=i, at_s=t, state=s) for i,t,s,detail in reversed(rows[:200])]
            return {'job': job, 'events': events, 'events_truncated': len(rows)>200}
        return {'job': job, 'events': [], 'events_truncated': False}
    limit, cursor, map_id = args['limit'], args.get('cursor'), args.get('map_id')
    if not 1 <= limit <= 50:
        raise ValueError('记录条数需为1～50')
    if cursor is not None and (not cursor.isascii() or not cursor.isdigit() or not 0 < int(cursor) < 2**63):
        raise ValueError('分页游标无效')
    if map_id is not None and not re.fullmatch('[0-9a-f]{32}', map_id):
        raise ValueError('地图ID无效')
    runs = []
    next_cursor = None
    for rowid, record in db.execute('SELECT rowid,record FROM jobs WHERE rowid<? ORDER BY rowid DESC',(int(cursor) if cursor else 2**63-1,)):
        job = json.loads(record)
        if job.get('kind') != 'navigate' or (map_id and job.get('map_id') != map_id):
            continue
        if len(runs) == limit:
            next_cursor = str(last_id)
            break
        runs.append({k:v for k,v in job.items() if k not in ('plan','feedback','wait_token','stop_context')})
        last_id = rowid
    return {'runs': runs, 'next_cursor': next_cursor}


def read_navigation_record(gateway, op, args, *, log=LOG, database=DATABASE):
    if op not in ('navigation_log', 'run_history', 'run_detail'):
        raise ValueError('无效的只读导航查询')
    try:
        return gateway.call(op, args)
    except GatewayError as error:
        if str(error) not in ('未知网关操作', '当前已有任务或模式切换'):
            raise
    except GatewayUnavailable:
        pass
    try:
        if op == 'navigation_log':
            return log_tail(log)
        with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True, timeout=.5)) as db:
            db.execute('BEGIN')
            return stored_run(db, op, args)
    except (OSError, sqlite3.Error, json.JSONDecodeError) as error:
        raise GatewayUnavailable('导航记录暂不可读，请检查日志目录或任务数据库') from error
