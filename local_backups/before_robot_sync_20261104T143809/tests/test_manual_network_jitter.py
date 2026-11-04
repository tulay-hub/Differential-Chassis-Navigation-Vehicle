from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from tests.web_test_support import Simulation


class ManualNetworkJitterTests(unittest.TestCase):
    def test_delayed_first_reply_does_not_block_later_commands(self):
        with Simulation() as sim:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            class Proxy(BaseHTTPRequestHandler):
                def log_message(self, *args): pass
                def forward(self):
                    length = int(self.headers.get('Content-Length', 0))
                    body = self.rfile.read(length) if length else None
                    headers = {k: v for k, v in self.headers.items() if k.lower() not in ('connection', 'content-length', 'host')}
                    req = urllib.request.Request(sim.url+self.path, body, headers, method=self.command)
                    try:
                        response = opener.open(req, timeout=2)
                    except urllib.error.HTTPError as error:
                        response = error
                    with response:
                        data = response.read()
                        if self.path == '/api/v1/control/command' and json.loads(body).get('sequence') == 0:
                            time.sleep(.55)
                        self.send_response(response.status)
                        for key, value in response.headers.items():
                            if key.lower() not in ('content-length', 'transfer-encoding', 'connection'):
                                self.send_header(key, value)
                        self.send_header('Content-Length', str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                do_GET = forward
                do_POST = forward

            proxy = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
            proxy.daemon_threads = True
            thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            thread.start()
            cookie = ''
            csrf = ''

            def request(path, payload=None):
                connection = http.client.HTTPConnection('127.0.0.1', proxy.server_port, timeout=2)
                headers = {'Content-Type': 'application/json', 'Cookie': cookie}
                data = None if payload is None else json.dumps({'csrf': csrf, **payload})
                connection.request('GET' if data is None else 'POST', path, data, headers)
                response = connection.getresponse()
                result = json.loads(response.read())
                new_cookie = response.getheader('Set-Cookie', '').split(';', 1)[0]
                status = response.status
                connection.close()
                return status, result, new_cookie

            try:
                status, login, cookie = request('/api/v1/login', {'username': 'norco', 'password': sim.password})
                self.assertEqual(status, 200)
                csrf = login['csrf']
                deadline = time.monotonic()+3
                while True:
                    _, snapshot, _ = request('/api/v1/status')
                    if snapshot['status']['state'] == 'DISABLED': break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.05)
                status, grant, _ = request('/api/v1/control/acquire', {'manual_sequence': True})
                self.assertEqual(status, 200)
                base = {'lease': grant['lease'], 'token': grant['token'], 'action': 'forward',
                        'linear_mps': .02, 'angular_radps': .08,
                        'linear_accel_mps2': .12, 'angular_accel_radps2': .4}
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = []
                    for sequence in range(8):
                        futures.append(pool.submit(request, '/api/v1/control/command', {**base, 'sequence': sequence}))
                        time.sleep(.08)
                    replies = [future.result(timeout=2) for future in futures]
                self.assertTrue(all(status == 200 and value.get('accepted') for status, value, _ in replies))
                _, snapshot, _ = request('/api/v1/status')
                self.assertEqual(snapshot['status']['state'], 'RUNNING')
                self.assertEqual(request('/api/v1/control/release', {'lease': grant['lease']})[0], 200)
                self.assertEqual(request('/api/v1/control/command', {**base, 'sequence': 8})[0], 400)
                deadline = time.monotonic()+3
                while True:
                    _, snapshot, _ = request('/api/v1/status')
                    if snapshot['status']['state'] == 'DISABLED': break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.05)
            finally:
                proxy.shutdown()
                proxy.server_close()
                thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
