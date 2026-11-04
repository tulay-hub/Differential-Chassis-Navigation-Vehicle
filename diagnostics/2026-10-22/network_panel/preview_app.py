"""Local UI review with captured network data and no real chassis connection."""
import copy
import json
from pathlib import Path
import signal
import sys
import tempfile
import threading

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from car_base.model import load_config
from car_base.web_server import Server, WebApp, password_record

folder=tempfile.TemporaryDirectory(prefix='car-network-preview-')
config=Path(folder.name)/'network.json'
config.write_text((ROOT/'config/web_network.json').read_text())
cfg=load_config(ROOT/'config/base_controller.json')
cfg['socket']=str(Path(folder.name)/'no-hardware.sock')
app=WebApp(cfg,password_record('preview-network-only'),network_config=config)
snapshot=json.loads((Path(__file__).parent/'candidate_v2.json').read_text())['network']
snapshot.pop('access',None)
app.network.cached=copy.deepcopy(snapshot)


class ReadonlyPreview:
    configurable=False
    required=['192.168.66.1','192.168.30.66']
    def snapshot(self):
        return {'configurable':False,'required_addresses':self.required,
                'listening_addresses':self.required,'port':8080,'waiting_addresses':[]}


app.listener_manager=ReadonlyPreview()
server=Server(('127.0.0.1',0),app)
worker=threading.Thread(target=server.serve_forever,daemon=True)
worker.start()
stop=threading.Event()
signal.signal(signal.SIGTERM,lambda *_:stop.set())
signal.signal(signal.SIGINT,lambda *_:stop.set())
print(json.dumps({'url':'http://127.0.0.1:'+str(server.server_port)+'/',
                  'real_hardware_control':False,'network_data':'captured snapshot'}),flush=True)
stop.wait()
server.shutdown();server.server_close();folder.cleanup()
