"""Read-only ROS sampling and isolated map-file persistence validation."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess

FOLDER=Path(__file__).resolve().parent;ROOT=FOLDER.parents[2]
deploy=['car_base/map_store.py','car_base/web_server.py','car_base/navigation_data.py','scripts/navigation_view_bridge.py',
        'scripts/sync_web_maps.py','config/navigation_view.json','config/web_maps.json','web/app.js','web/navigation.js','web/map_manager.js','web/index.html']
prior=json.loads((FOLDER/'prior_static_manifest.json').read_text())['files'];expected={}
for name in deploy:
    before=FOLDER/'before'/name
    expected[name]=hashlib.sha256(before.read_bytes()).hexdigest() if before.exists() else prior.get(name)
names=set(deploy);names.update(str(p.relative_to(ROOT)) for p in (ROOT/'car_base').glob('*.py'));names.update(str(p.relative_to(ROOT)) for p in (ROOT/'config').glob('*.json'));names.add('config/lidar_fastdds.xml');names.add('web/style.css');names.add('web/console.js')
files={name:base64.b64encode((ROOT/name).read_bytes()).decode() for name in names}
program=r'''
import base64,datetime,hashlib,http.cookiejar,json,os,signal,sqlite3,subprocess,sys,threading,time,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo
files=__FILES__;expected=__EXPECTED__;deploy=__DEPLOY__;root=Path('/home/norco/car_controller')
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
for name,value in expected.items():assert digest(root/name)==value,'Production source changed: '+name
stage=root/'logs'/('scan_map_files_candidate_'+datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'));stage.mkdir()
for name,data in files.items():
    target=stage/'app'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(base64.b64decode(data))
manifest={'candidate':str(stage),'expected':expected,'files':{name:digest(stage/'app'/name) for name in deploy}}
(stage/'manifest.json').write_text(json.dumps(manifest,indent=2));print('STAGED '+str(stage),flush=True)
sys.path.insert(0,str(stage/'app'));from car_base.navigation_data import NavigationCache
from car_base.map_store import MapStore,read_gray_png
from car_base import web_server
'''
program+=r'''
env=os.environ.copy();env.update(RMW_FASTRTPS_PUBLICATION_MODE='ASYNCHRONOUS',FASTRTPS_DEFAULT_PROFILES_FILE=str(stage/'app/config/lidar_fastdds.xml'),TULAY_NAVIGATION_NODE='tulay_scan_map_candidate')
log=(stage/'reader.log').open('w');reader=subprocess.Popen(['/usr/bin/python3','-u',str(stage/'app/scripts/navigation_view_bridge.py'),'--config',str(stage/'app/config/navigation_view.json'),'--cache-dir',str(stage/'cache')],env=env,stdout=log,stderr=subprocess.STDOUT)
try:
    started=time.monotonic();samples=[];cache=NavigationCache(stage/'cache')
    while time.monotonic()-started<25:
        if reader.poll() is not None:raise RuntimeError('Candidate reader exited')
        cloud=cache.pointcloud()
        if cloud['available']:
            assert cloud['sources']==['/scan_merged'] and cloud['kind']=='laser_scan_2d'
            samples.append({'points':len(cloud['points']),'age_s':cloud['age_s'],'beams':cloud['beam_count']})
        time.sleep(.5)
    assert samples and any(s['points'] for s in samples),'No valid actual scan samples'
    import rclpy
    rclpy.init();audit=rclpy.create_node('tulay_scan_map_audit')
    for _ in range(10):rclpy.spin_once(audit,timeout_sec=.2)
    subscriptions=audit.get_subscriber_names_and_types_by_node('tulay_scan_map_candidate','/')
    sensors={name:types for name,types in subscriptions if any(t.startswith('sensor_msgs/') for t in types)}
    assert sensors=={'/scan_merged':['sensor_msgs/msg/LaserScan']},sensors
    audit.destroy_node();rclpy.shutdown()
finally:
    if reader.poll() is None:reader.send_signal(signal.SIGINT)
    try:reader.wait(timeout=8)
    except subprocess.TimeoutExpired:reader.kill();reader.wait()
    log.close()
store_dir=stage/'store';store_dir.mkdir();source=root/'data/map_workspace/workspace.sqlite3'
with sqlite3.connect('file:'+str(source)+'?mode=ro',uri=True) as source_db,sqlite3.connect(store_dir/'workspace.sqlite3') as target_db:source_db.backup(target_db)
export_dir=stage/'map_files';store=MapStore(store_dir,export_dir);backfill=store.sync_artifacts()
cfg=json.loads((stage/'app/config/base_controller.json').read_text());cfg['socket']=str(stage/'no-hardware.sock')
app=web_server.WebApp(cfg,web_server.password_record('candidate-only'),network_config=stage/'app/config/web_network.json',navigation_cache=stage/'cache',map_store=store_dir,map_export_dir=export_dir)
server=web_server.Server(('127.0.0.1',0),app);worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));base='http://127.0.0.1:'+str(server.server_port)
def get(path):
    with opener.open(base+path,timeout=4) as response:return json.load(response)
def post(path,value):
    request=urllib.request.Request(base+path,json.dumps(value).encode(),{'Content-Type':'application/json'})
    with opener.open(request,timeout=5) as response:return json.load(response)
try:
    session=post('/api/v1/login',{'username':'norco','password':'candidate-only'});nav=get('/api/v1/navigation/status');assert nav['map']
    saved=post('/api/v1/maps',{'csrf':session['csrf'],'name':'候选目录验证','source_version':nav['map']['version'],'request_id':'scan_map_candidate'})['map'];assert saved['files']['available']
    image=Path(saved['files']['png']).read_bytes();w,h,pixels=read_gray_png(image);pgm=Path(saved['files']['pgm']).read_bytes()
    assert pgm==('P5\n'+str(w)+' '+str(h)+'\n255\n').encode()+pixels
    import yaml
    metadata=yaml.safe_load(Path(saved['files']['yaml']).read_text());assert (export_dir/metadata['image']).is_file() and metadata['resolution']==saved['resolution_m']
    assert all(Path(saved['files'][k]).is_relative_to(stage) for k in ['yaml','pgm','png'])
    acceptance={'scan_duration_s':25,'scan_samples':len(samples),'last_scan':samples[-1],'sensor_subscriptions':sensors,'backfilled_versions':backfill['versions'],
                'map_file_formats_verified':['yaml','pgm','png'],'map_export_directory':str(export_dir),'map_save_http_verified':True,'production_modified':False,'motion_commands_sent':False}
    (stage/'acceptance.json').write_text(json.dumps(acceptance,ensure_ascii=False,indent=2));print('RESULT '+json.dumps({'manifest':manifest,'acceptance':acceptance},ensure_ascii=False),flush=True)
finally:server.shutdown();server.server_close();worker.join(timeout=2);app.network.close()
'''
program=program.replace('__FILES__',repr(files)).replace('__EXPECTED__',repr(expected)).replace('__DEPLOY__',repr(deploy));compile(program,'candidate_remote','exec')
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@norco.local',"bash -c 'source /opt/ros/humble/setup.bash && exec /usr/bin/python3 -'"]
result=subprocess.run(ssh,input=program,capture_output=True,text=True);(FOLDER/'candidate_run.log').write_text(result.stdout+result.stderr)
for line in result.stdout.splitlines():
    if line.startswith('RESULT '):
        value=json.loads(line[7:]);(FOLDER/'candidate.json').write_text(json.dumps(value['manifest'],indent=2)+'\n');(FOLDER/'candidate_acceptance.json').write_text(json.dumps(value['acceptance'],ensure_ascii=False,indent=2)+'\n');print(json.dumps(value['acceptance'],ensure_ascii=False))
    else:print(line)
if result.stderr:print(result.stderr)
raise SystemExit(result.returncode)
