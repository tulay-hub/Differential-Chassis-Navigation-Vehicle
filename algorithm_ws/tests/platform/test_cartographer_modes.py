"""Existing mapping operations must own and replace Cartographer atomically."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from h7_web_gateway.h7_gateway_core import readiness
from h7_web_gateway.h7_gateway_runtime import GatewayRuntime


class CartographerModes(unittest.TestCase):
    def setUp(self):
        self.names = set()
        self.events = []
        self.snap = {'nodes': [], 'mapping': {}, 'map': None, 'publishers': {}}
        self.manager = SimpleNamespace(running=lambda name: name in self.names,
                                       start=self.start)
        self.ros = SimpleNamespace(clear_localization=lambda: self.events.append('reset_localization'))
        self.runtime = GatewayRuntime(None, SimpleNamespace(snapshot=lambda: deepcopy(self.snap)),
                                      self.ros, self.manager, None, None, None)
        self.runtime._parked = lambda: {'state': 'DISABLED'}
        self.runtime._ensure_inputs = lambda: deepcopy(self.snap)
        self.runtime._clear_modes = self.clear
        self.runtime._wait = lambda predicate, *args: self.assertTrue(predicate())

    def tearDown(self):
        self.runtime.pool.shutdown(wait=True)

    def mapping(self):
        self.snap.update(nodes=[{'name': 'h7_cartographer'}, {'name': 'h7_cartographer_grid'}],
                         mapping={'running': True, 'engine': 'cartographer'},
                         map={'source_topic': '/map'},
                         publishers={'/map': [{'node': 'h7_cartographer_grid'}]})

    def start(self, name, *args):
        self.events.append('start_'+name)
        self.names.add(name)
        if name == 'mapping':
            self.mapping()
        elif name == 'localization':
            self.snap.update(nodes=[{'name': 'amcl'}, {'name': 'map_server'}], map={},
                             publishers={'/map': [{'node': 'map_server'}]},
                             lifecycle={n: {'label': 'active'} for n in ['amcl', 'map_server']})

    def clear(self):
        self.events.append('stop_owned_modes')
        self.names.clear()
        self.snap.update(nodes=[], map=None, mapping={}, publishers={})

    def test_repeated_start_does_not_reject_its_own_cartographer(self):
        self.names.add('mapping')
        self.mapping()
        self.assertEqual(self.runtime._mode_mapping({})['mode'], 'MAPPING')
        self.assertEqual(self.events, [])

    def test_reset_stops_owned_mapper_before_starting_a_fresh_one(self):
        self.names.add('mapping')
        self.mapping()
        self.runtime._mode_mapping({'reset': True})
        self.assertEqual(self.events, ['stop_owned_modes', 'start_mapping'])

    def test_foreign_cartographer_is_rejected_without_stopping_it(self):
        self.mapping()
        with self.assertRaisesRegex(ValueError, '其他窗口'):
            self.runtime._mode_mapping({})
        self.assertEqual(self.events, [])

    def test_start_waits_for_public_map_not_a_node_or_private_fallback_only(self):
        original = self.start
        def start(name, *args):
            original(name, *args)
            self.snap['map'] = None
        self.manager.start = start
        def wait(predicate, seconds, process=None):
            if process == 'mapping':
                self.assertFalse(predicate())
                self.snap['map'] = {'source_topic': '/cartographer/map'}
                self.assertFalse(predicate())
                self.snap['map'] = {'source_topic': '/map'}
            self.assertTrue(predicate())
        self.runtime._wait = wait
        self.assertEqual(self.runtime._mode_mapping({})['mode'], 'MAPPING')

    def test_localization_can_replace_owned_cartographer(self):
        self.names.add('mapping')
        self.mapping()
        identity={'map_id': 'a'*32, 'map_revision': 1}
        with patch('h7_web_gateway.h7_gateway_runtime.resolve_map', return_value={**identity, 'yaml_path': '/maps/map.yaml'}), \
             patch('h7_web_gateway.h7_gateway_core.ros_map_matches', return_value=True):
            self.runtime._mode_localization(identity)
        self.assertEqual(self.events, ['stop_owned_modes', 'start_localization', 'reset_localization'])

    def test_stop_does_not_finish_while_telemetry_still_lists_its_mapper(self):
        self.names.add('mapping')
        self.mapping()
        refreshed = []
        def stop(name):
            self.names.remove(name)
        def wait(predicate, *args):
            if not predicate():
                refreshed.append(True)
                self.snap.update(nodes=[], mapping={}, map=None, publishers={})
            self.assertTrue(predicate())
        self.manager.stop = stop
        self.runtime._wait = wait
        self.assertEqual(self.runtime._mode_stop_mapping({})['mode'], 'IDLE')
        self.assertEqual(refreshed, [True])
        self.assertFalse(self.names)

    def test_amcl_readiness_rejects_any_mapper_even_with_active_map_server(self):
        snapshot={'available': True, 'data_ready': True,
                  'nodes': [{'name': 'amcl'}, {'name': 'map_server'}, {'name': 'h7_cartographer'}],
                  'inputs': {n: {'ok': True} for n in ['scan', 'odom', 'odom_tf']},
                  'publishers': {'/map': [{'node': 'map_server'}]},
                  'lifecycle': {n: {'label': 'active'} for n in ['amcl', 'map_server']}}
        with patch('h7_web_gateway.h7_gateway_core.ros_map_matches', return_value=True):
            flags=readiness(snapshot, {}, {}, True, False, {}, {'mode': 'stopped'})
        self.assertFalse(flags['map_loaded'])
        self.assertFalse(flags['can_send_goal'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
