import tempfile
import unittest
from h7_web_gateway.h7_component_services import ManagedProcesses

class FakeServices:
    def __init__(self):
        self.pids = {}
        self.calls = []
    def running(self, name):
        return name in self.pids
    def identity(self, name):
        return self.pids.get(name)
    def change(self, name, operation):
        self.calls.append((name, operation))
        if operation == 'start':
            self.pids[name] = 123
        else:
            self.pids.pop(name, None)

class OwnershipTests(unittest.TestCase):
    def test_gateway_shutdown_keeps_independent_input_units(self):
        with tempfile.TemporaryDirectory() as folder:
            services = FakeServices()
            manager = ManagedProcesses({}, folder, services)
            self.assertEqual(manager.start('driver'), 123)
            self.assertTrue(manager.running('driver'))
            manager.close()
            self.assertTrue(manager.running('driver'))
            self.assertEqual(services.calls, [('driver', 'start')])
            self.assertTrue(manager.stop('driver'))
            self.assertFalse(manager.running('driver'))

    def test_input_unit_rejects_extra_arguments(self):
        with tempfile.TemporaryDirectory() as folder:
            manager = ManagedProcesses({}, folder, FakeServices())
            with self.assertRaises(ValueError):
                manager.start('driver', ['arbitrary'])

if __name__ == '__main__':
    unittest.main()

