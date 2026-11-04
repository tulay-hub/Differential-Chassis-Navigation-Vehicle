"""Clearly labelled offline sensor replay with an isolated simulated chassis."""
import copy
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from tests.web_test_support import Simulation

FOLDER=Path(__file__).resolve().parent
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
stop=threading.Event()
with Simulation() as sim:
    cache=sim.tmp/'navigation';cache.mkdir()
    original=json.loads((FOLDER/'capture/status.json').read_text())
    cloud=json.loads((FOLDER/'capture/cloud.json').read_text())
    for image in (FOLDER/'capture').glob('*.png'):(cache/image.name).write_bytes(image.read_bytes())
    def replay():
        while not stop.is_set():
            value=copy.deepcopy(original);value['generated_mono_s']=time.monotonic();value['source']='offline_replay'
            for name in ['pose','scan']:
                if value.get(name):value[name]['age_s']=.04
            for row in value['checks']:
                row['ok']=True
                if 'age_s' in row:row['age_s']=.03
            value['mapping']={'running':True};value['bridge_error']=None
            points=dict(cloud,generated_mono_s=time.monotonic(),age_s=.04,source='offline_replay')
            for name,data in [('status',value),('cloud',points)]:
                path=cache/(name+'.json');temporary=cache/(name+'.new');temporary.write_text(json.dumps(data));temporary.replace(path)
            stop.wait(.1)
    thread=threading.Thread(target=replay,daemon=True);thread.start()
    class Proxy(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def forward(self):
            if self.path.split('?')[0]=='/api/v1/events':
                self.send_response(503);self.end_headers();return
            length=int(self.headers.get('Content-Length',0));body=self.rfile.read(length) if length else None
            headers={key:value for key,value in self.headers.items() if key.lower() not in ('connection','content-length')}
            request=urllib.request.Request(sim.url+self.path,body,headers,method=self.command)
            try:response=opener.open(request,timeout=5)
            except urllib.error.HTTPError as error:response=error
            with response:
                data=response.read()
                if self.path.split('?')[0]=='/':
                    banner='<main><div class="preview-banner" role="status"><div><b>离线采样回放 · 模拟底盘</b><p>地图与点云为历史样本；运动控件仅连接本地仿真，不连接实车。</p></div></div>'
                    data=data.decode().replace('<main>',banner,1).encode()
                self.send_response(response.status)
                for key,value in response.headers.items():
                    if key.lower() not in ('content-length','transfer-encoding','connection'):self.send_header(key,value)
                self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        do_GET=forward
        do_POST=forward
    server=ThreadingHTTPServer(('127.0.0.1',18782),Proxy);server.daemon_threads=True
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    print(json.dumps({'url':'http://127.0.0.1:18782','sensor_data':'explicitly labelled offline replay','chassis':'isolated simulation','real_hardware_connected':False}),flush=True)
    try:
        while True:time.sleep(1)
    except KeyboardInterrupt:pass
    finally:stop.set();thread.join(timeout=2);server.shutdown();server.server_close();worker.join(timeout=2)
