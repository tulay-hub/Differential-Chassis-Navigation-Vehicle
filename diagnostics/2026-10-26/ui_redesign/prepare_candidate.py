import base64,hashlib,json,subprocess
from pathlib import Path
folder=Path(__file__).resolve().parent;root=folder.parents[2]
names=['web/index.html','web/style.css','web/console.js','web/app.js']
files={name:base64.b64encode((root/name).read_bytes()).decode() for name in names}
baseline=json.loads((folder/'before_hashes.json').read_text())
program=r'''import base64,datetime,hashlib,json,shutil,sys,tempfile,threading,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo
root=Path('/home/norco/car_controller');files=FILES;baseline=BASELINE
expected={name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in files}
changes=[name for name in expected if expected[name]!=baseline[name]]
if changes:raise RuntimeError('Live UI changed since local baseline; refusing unreviewed overwrite: '+repr(changes))
stamp=datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S');candidate=root/'logs'/('ui_candidate_'+stamp);candidate.mkdir()
for name,encoded in files.items():
 target=candidate/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(base64.b64decode(encoded))
shutil.copy2(root/'web/telemetry.js',candidate/'web/telemetry.js')
sys.path.insert(0,str(root));from car_base import web_server
web_server.STATIC=candidate/'web'
with tempfile.TemporaryDirectory(prefix='tulay_ui_acceptance_') as temp:
 cfg=json.loads((root/'config/base_controller.json').read_text());cfg['socket']=str(Path(temp)/'no-hardware.sock')
 network=Path(temp)/'network.json';network.write_bytes((root/'config/web_network.json').read_bytes())
 app=web_server.WebApp(cfg,web_server.password_record('ui-candidate-only'),network_config=network)
 server=web_server.Server(('127.0.0.1',0),app);worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
 checks={};opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
 try:
  for name in files:
   endpoint='/' if name.endswith('index.html') else '/'+name.split('/')[-1]
   with opener.open('http://127.0.0.1:'+str(server.server_port)+endpoint,timeout=3) as response:
    data=response.read();assert response.status==200
   assert hashlib.sha256(data).hexdigest()==hashlib.sha256((candidate/name).read_bytes()).hexdigest()
   checks[endpoint]=200
 finally:server.shutdown();server.server_close();worker.join(timeout=1);app.network.close()
manifest={'candidate':str(candidate),'expected':expected,'files':{name:hashlib.sha256((candidate/name).read_bytes()).hexdigest() for name in files},'static_http':checks,'restart_required':False,'real_hardware_connected':False}
(candidate/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');print(json.dumps(manifest))
'''.replace('FILES',repr(files)).replace('BASELINE',repr(baseline))
r=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@norco.local','python3 -'],input=program,text=True,capture_output=True)
print(r.stdout,r.stderr)
if r.returncode==0:(folder/'candidate.json').write_text(r.stdout)
raise SystemExit(r.returncode)
