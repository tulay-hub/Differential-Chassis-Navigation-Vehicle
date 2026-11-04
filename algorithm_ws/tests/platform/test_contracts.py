"""Exercise compatibility with the existing web client and bounded process ownership."""
from pathlib import Path
import tempfile
import threading
import unittest
from car_base.h7_gateway_client import GatewayClient, GatewayError
from h7_web_gateway.h7_gateway_socket import GatewaySocket
from h7_web_gateway.h7_process_manager import ProcessManager


class GatewayCompatibility(unittest.TestCase):
    def test_existing_web_client_reads_new_gateway_and_receives_rejections(self):
        calls = []
        def dispatch(op, value):
            calls.append((op, value))
            if op == 'status':
                return {'mode': 'IDLE', 'platform': {'algorithm_mode': 'source'}}
            raise ValueError('Unknown operation')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'gateway.sock'
            server = GatewaySocket(path, dispatch)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                client = GatewayClient(path)
                self.assertEqual(client.call('status')['mode'], 'IDLE')
                with self.assertRaises(GatewayError):
                    client.call('arbitrary_shell', {'command': 'false'})
                with self.assertRaises((RuntimeError, BlockingIOError)):
                    GatewaySocket(path, dispatch)
                self.assertEqual(calls[0], ('status', {}))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(2)
            self.assertFalse(path.exists())

    def test_process_manager_rejects_unknown_commands_and_stops_only_owned_child(self):
        with tempfile.TemporaryDirectory() as folder:
            manager = ProcessManager({'test': ['/usr/bin/python3', '-c', 'import time;time.sleep(30)']}, folder)
            try:
                with self.assertRaises(ValueError):
                    manager.start('unlisted')
                manager.start('test')
                self.assertTrue(manager.running('test'))
                with self.assertRaises(ValueError):
                    manager.start('test')
                self.assertTrue(manager.stop('test'))
                self.assertFalse(manager.running('test'))
                self.assertFalse(manager.stop('foreign'))
            finally:
                manager.close()

if __name__ == '__main__':
    unittest.main()

