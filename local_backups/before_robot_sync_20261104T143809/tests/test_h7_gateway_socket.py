from pathlib import Path
import socket
import tempfile
import threading
import unittest

from car_base.h7_gateway_client import GatewayClient, GatewayError, GatewayUnavailable
from car_base.h7_gateway_socket import GatewaySocket


class GatewaySocketTests(unittest.TestCase):
    def test_roundtrip_single_instance_and_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='gateway_socket_') as folder:
            path=Path(folder)/'gateway.sock'
            def dispatch(op,value):
                if op=='fail':raise GatewayError('模拟拒绝','BUSY')
                return {'op':op,'value':value}
            server=GatewaySocket(path,dispatch);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                client=GatewayClient(path)
                self.assertEqual(client.call('status',{'a':1}),{'op':'status','value':{'a':1}})
                with self.assertRaises(GatewayError) as caught:client.call('fail')
                self.assertEqual(caught.exception.code,'BUSY')
                with self.assertRaises((OSError,BlockingIOError)):GatewaySocket(path,dispatch)
            finally:server.shutdown();server.server_close();thread.join(timeout=2)
            self.assertFalse(path.exists())
            with self.assertRaises(GatewayUnavailable):GatewayClient(path).call('status')

    def test_regular_file_is_never_removed(self):
        with tempfile.TemporaryDirectory(prefix='gateway_socket_') as folder:
            path=Path(folder)/'gateway.sock';path.write_text('preserve')
            with self.assertRaises(RuntimeError):GatewaySocket(path,lambda *_:{})
            self.assertEqual(path.read_text(),'preserve')


if __name__=='__main__':unittest.main()
