"""Local-only preview: recorded map/scan with synthetic pose and simulated chassis."""
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from car_base.map_store import MapStore
from tests.web_test_support import Simulation

CAPTURE = ROOT / 'diagnostics/2026-10-27/scan_map_files/capture'
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
stop = threading.Event()
with Simulation() as sim:
    cache = sim.tmp / 'navigation'
    cache.mkdir()
    original = json.loads((CAPTURE / 'status.json').read_text())
    cloud = json.loads((CAPTURE / 'cloud.json').read_text())
    for image in CAPTURE.glob('*.png'):
        (cache / image.name).write_bytes(image.read_bytes())
    meta = original['map']
    image = (cache / ('map-' + meta['version'] + '.png')).read_bytes()
    MapStore(sim.tmp / 'maps', export_directory=sim.tmp / 'map_files').save_snapshot(
        '演示地图', meta, image, 'preview_overlay_20261027')

    def replay():
        while not stop.is_set():
            value = copy.deepcopy(original)
            value['generated_mono_s'] = time.monotonic()
            value['pose'] = {'x_m': 0.0, 'y_m': 0.0, 'yaw_rad': 0.0,
                             'age_s': .04, 'frame_id': 'map'}
            value['scan'] = {'points': [[p[0], p[1]] for p in cloud['points'][::2]],
                             'age_s': .04, 'frame_id': 'map'}
            value['checks'] = [{'id': name, 'label': name, 'ok': True, 'age_s': .03}
                               for name in ('fusion', 'odom', 'odom_tf', 'localization', 'map', 'scan')]
            value['mapping'] = {'running': True}
            value['bridge_error'] = None
            points = dict(cloud, generated_mono_s=time.monotonic(), age_s=.04)
            for name, data in [('status', value), ('cloud', points)]:
                tmp = cache / (name + '.new')
                tmp.write_text(json.dumps(data))
                tmp.replace(cache / (name + '.json'))
            stop.wait(.1)

    worker = threading.Thread(target=replay, daemon=True)
    worker.start()

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def forward(self):
            if self.path.split('?')[0] == '/api/v1/events':
                self.send_response(503)
                self.end_headers()
                return
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length) if length else None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ('connection', 'content-length')}
            request = urllib.request.Request(sim.url + self.path, body, headers, method=self.command)
            try:
                response = opener.open(request, timeout=5)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                data = response.read()
                if self.path.split('?')[0] in ('/api/status', '/api/v1/status') and response.status == 200:
                    value = json.loads(data)
                    if 'trail' in value:
                        since = int(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('since', ['0'])[0])
                        points = [[1, -3.0, -1.5, 0], [2, -2.6, -1.2, 0], [3, -2.0, -0.9, 0],
                                  [4, -1.5, -0.5, 0], [5, -0.8, -0.25, 0], [6, 0.0, 0.0, 0]]
                        value['trail'] = [point for point in points if point[0] > since]
                        value['trail_reset'] = False
                        data = json.dumps(value).encode()
                if self.path.split('?')[0] == '/':
                    banner = ('<main><div class="preview-banner" role="status"><div>'
                              '<b>本地模拟：浅紫色轨迹为示意数据</b>'
                              '<p>底盘和运动控制仅连接本地仿真，不连接实车。</p></div></div>')
                    data = data.decode().replace('<main>', banner, 1).encode()
                self.send_response(response.status)
                for key, value in response.headers.items():
                    if key.lower() not in ('content-length', 'transfer-encoding', 'connection'):
                        self.send_header(key, value)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        do_GET = forward
        do_POST = forward

    server = ThreadingHTTPServer(('127.0.0.1', 18785), Proxy)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(json.dumps({'url': 'http://127.0.0.1:18785', 'pose': 'synthetic',
                      'chassis': 'simulation', 'real_hardware_connected': False}), flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        worker.join(timeout=2)
        server.shutdown()
        server.server_close()
