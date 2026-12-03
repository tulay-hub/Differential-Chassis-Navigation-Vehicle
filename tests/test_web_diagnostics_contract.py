import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import Mock

from car_base.api_contract import openapi_document
from car_base.diagnostic_status import protection_state
from car_base.h7_gateway_client import GatewayError, GatewayUnavailable
from car_base.navigation_logs import read_navigation_record


ROOT = Path(__file__).resolve().parents[1]


class DiagnosticContractTests(unittest.TestCase):
    def test_speed_gate_replay(self):
        clear = dict(inputs_ready=True, command_fresh=True, trajectory_blocked=False,
                     reason='', output=[0.03, 0, 0])
        cases = [
            ({'reason': reason, 'output': [0, 0, 0]}, 'stopped') for reason in (
                'obstacle_in_braking_trajectory', 'trajectory_result_stale', 'trajectory_processing_deadline',
                'trajectory_geometry_invalid', 'current_base_tf_stale', 'obstacle_motion_tf_unavailable',
                'velocity_outside_braking_model')
        ] + [
            ({}, 'passing'), ({'trajectory_blocked': True}, 'stopped'),
            ({'reason': 'slowdown'}, 'slowdown'), ({'reason': 'future_reason'}, 'unknown'),
            ({'velocity_limiting': {'hard_stop': True}}, 'stopped'),
            ({'velocity_limiting': {'speed_limited': True}}, 'slowdown'),
            ({'velocity_limiting': {'speed_limited': True}, 'output':[0,0,0]}, 'stopped'),
            ({'velocity_limiting': []}, 'unknown'),
            ({'reason': []}, 'unknown'), ({'inputs_ready': False}, 'blocked'),
            ({'reason': 'controller_command_idle_or_stale', 'command_fresh': False}, 'idle'),
            ({'output': [0, 0, 0]}, 'idle'), ({'output': [float('nan'), 0, 0]}, 'unknown'),
            ({'trajectory_blocked': None}, 'unknown')]
        for update, expected in cases:
            with self.subTest(update=update):
                self.assertEqual(protection_state({**clear, **update}, True), expected)
        self.assertEqual(protection_state(clear, False), 'unavailable')

    def test_published_contract(self):
        document = openapi_document()
        self.assertEqual(document, json.loads((ROOT/'docs/openapi_v1.json').read_text()))
        schemas = document['components']['schemas']
        def verify_refs(node):
            if isinstance(node, list):
                for child in node:
                    verify_refs(child)
            if isinstance(node, dict):
                if '$ref' in node:
                    self.assertIn(node['$ref'].split('/')[-1], schemas)
                for child in node.values():
                    verify_refs(child)
        verify_refs(document)
        for path, methods in document['paths'].items():
            for method, operation in methods.items():
                with self.subTest(path=path, method=method):
                    for status in ('200', '202'):
                        if status in operation['responses']:
                            for mime, media in operation['responses'][status]['content'].items():
                                self.assertIn('schema', media)
                                if mime == 'application/json':
                                    self.assertNotEqual(media['schema'], {'type':'object'})
                    if method == 'post':
                        self.assertIn('application/json', operation['requestBody']['content'])


class NavigationRecordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.log = self.path/'navigation.log'
        self.db = self.path/'jobs.sqlite3'
        self.gateway = Mock()
        self.gateway.call.side_effect = GatewayError('当前已有任务或模式切换')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE jobs(job_id TEXT, record TEXT)')
            for number, kind in enumerate(('navigate', 'mapping', 'navigate', 'navigate')):
                record = dict(job_id='job-'+str(number)*32, map_id='a'*32, kind=kind, wait_token='sensitive')
                db.execute('INSERT INTO jobs VALUES(?,?)',(record['job_id'],json.dumps(record)))

    def read(self, op, **args):
        return read_navigation_record(self.gateway, op, args, log=self.log, database=self.db)

    def test_busy_gateway_fallback_and_old_events(self):
        result = self.read('run_history',limit=2)
        rows = result['runs']
        self.assertEqual([row['job_id'][4] for row in rows], ['3','2'])
        self.assertNotIn('wait_token', rows[0])
        second = self.read('run_history', limit=2, cursor=result['next_cursor'])
        self.assertEqual([row['job_id'][4] for row in second['runs']], ['0'])
        self.assertIsNone(second['next_cursor'])
        self.assertEqual(self.read('run_detail', job_id=rows[0]['job_id'])['events'], [])
        with self.assertRaises(ValueError):
            self.read('run_history',limit=2,cursor='x')

    def test_detail_event_order_and_tail(self):
        self.gateway.call.side_effect = GatewayError('未知网关操作')
        job_id='job-'+'3'*32
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE job_events(job_id TEXT, event_id INTEGER, at_s REAL, state TEXT, detail TEXT)')
            db.executemany('INSERT INTO job_events VALUES(?,?,?,?,?)',
                           [(job_id, n, n, 'EXECUTING','{}') for n in range(204)])
        result = self.read('run_detail',job_id=job_id)
        self.assertTrue(result['events_truncated'])
        self.assertEqual([row['event_id'] for row in result['events']], list(range(4,204)))
        self.assertNotIn('wait_token',result['job'])
        self.assertFalse(self.read('navigation_log')['available'])
        self.log.write_text('old line\n'*300+'password: secret\nhello\n')
        result = self.read('navigation_log')
        self.assertTrue(result['truncated'])
        self.assertEqual(len(result['text'].splitlines()),200)
        self.assertNotIn('secret',result['text'])
        self.assertTrue(result['text'].endswith('hello'))

    def test_remote_result_and_errors(self):
        self.gateway.call.side_effect=None
        self.gateway.call.return_value={'text':'gateway source'}
        self.assertEqual(self.read('navigation_log'),self.gateway.call.return_value)
        self.gateway.call.side_effect=GatewayError('拒绝访问')
        with self.assertRaises(GatewayError):
            self.read('navigation_log')
        self.gateway.call.side_effect=GatewayUnavailable('offline')
        self.db.unlink()
        with self.assertRaises(GatewayUnavailable):
            self.read('run_history',limit=10)
        self.assertFalse(self.db.exists())
