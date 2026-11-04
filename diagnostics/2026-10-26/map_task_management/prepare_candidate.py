"""Validate map workspace and cloud reader without changing live services."""
import base64
import argparse
import json
from pathlib import Path
import subprocess

FOLDER=Path(__file__).resolve().parent;ROOT=FOLDER.parents[2]
parser=argparse.ArgumentParser();parser.add_argument('--allow-offline-fixture',action='store_true');args=parser.parse_args()
deploy=['car_base/map_store.py','car_base/web_server.py','car_base/api_contract.py','car_base/navigation_data.py',
        'scripts/navigation_view_bridge.py','config/navigation_view.json','web/index.html','web/style.css','web/console.js','web/app.js','web/navigation.js','web/map_manager.js']
names=set(deploy);names.update(str(p.relative_to(ROOT)) for p in (ROOT/'car_base').glob('*.py'));names.update(str(p.relative_to(ROOT)) for p in (ROOT/'config').glob('*.json'));names.add('config/lidar_fastdds.xml')
files={name:base64.b64encode((ROOT/name).read_bytes()).decode() for name in names}
if args.allow_offline_fixture:
    for p in (FOLDER.parent/'navigation_link/captured_map').iterdir():
        if p.suffix in ('.png','.json'):files['fixtures/'+p.name]=base64.b64encode(p.read_bytes()).decode()
program=r'''
import base64,datetime,hashlib,http.cookiejar,json,os,signal,subprocess,sys,threading,time,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo
root=Path('/home/norco/car_controller');files=__CANDIDATE_FILES__;deploy=__CANDIDATE_DEPLOY__;allow_offline=__ALLOW_OFFLINE__
stage=root/'logs'/('map_workspace_candidate_'+datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'));stage.mkdir()
expected={};before={}
for name in deploy:
    data=(root/name).read_bytes() if (root/name).exists() else None
    expected[name]=hashlib.sha256(data).hexdigest() if data is not None else None
    if data is not None:before[name]=base64.b64encode(data).decode()
for name,data in files.items():
    p=stage/'app'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(base64.b64decode(data))
(stage/'live_before.json').write_text(json.dumps(before))
manifest={'candidate':str(stage),'expected':expected,'files':{name:hashlib.sha256((stage/'app'/name).read_bytes()).hexdigest() for name in deploy}}
(stage/'manifest.json').write_text(json.dumps(manifest,indent=2));print('STAGED '+str(stage),flush=True)
env=os.environ.copy();env.update(RMW_FASTRTPS_PUBLICATION_MODE='ASYNCHRONOUS',FASTRTPS_DEFAULT_PROFILES_FILE=str(stage/'app/config/lidar_fastdds.xml'),TULAY_NAVIGATION_NODE='tulay_map_workspace_candidate')
log=(stage/'reader.log').open('w');reader=subprocess.Popen(['/usr/bin/python3','-u',str(stage/'app/scripts/navigation_view_bridge.py'),'--config',str(stage/'app/config/navigation_view.json'),'--cache-dir',str(stage/'cache')],env=env,stdout=log,stderr=subprocess.STDOUT)
sys.path.insert(0,str(stage/'app'));from car_base import web_server
from car_base.navigation_data import NavigationCache
try:
    started=time.monotonic();cloud_samples=[]
    while time.monotonic()-started<30:
        if reader.poll() is not None:raise RuntimeError('Cloud reader exited: '+str(stage))
        if (stage/'cache/cloud.json').exists():
            cloud=NavigationCache(stage/'cache').pointcloud()
            if cloud['available']:cloud_samples.append({'points':len(cloud['points']),'age_s':cloud['age_s'],'sources':cloud.get('sources')})
        time.sleep(.5)
    assert cloud_samples or allow_offline,'No actual point cloud received'
    upstream=NavigationCache(stage/'cache').snapshot();web_cache=stage/'cache';fixture_used=False
    if not upstream['map'] and allow_offline:
        fixture_used=True;web_cache=stage/'http_fixture';web_cache.mkdir()
        captured=json.loads((stage/'app/fixtures/status.json').read_text())
        captured.update(generated_mono_s=time.monotonic()-100,pose=None,scan=None,checks=[],mapping={'running':False},bridge_error='OFFLINE_TEST_FIXTURE')
        (web_cache/'status.json').write_text(json.dumps(captured))
        for p in (stage/'app/fixtures').glob('*.png'):(web_cache/p.name).write_bytes(p.read_bytes())
        if (stage/'cache/cloud.json').exists():(web_cache/'cloud.json').write_bytes((stage/'cache/cloud.json').read_bytes())
    cfg=json.loads((stage/'app/config/base_controller.json').read_text());cfg['socket']=str(stage/'no-hardware.sock')
    app=web_server.WebApp(cfg,web_server.password_record('map-candidate-only'),network_config=stage/'app/config/web_network.json',navigation_cache=web_cache,map_store=stage/'test_workspace')
    server=web_server.Server(('127.0.0.1',0),app);worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));base='http://127.0.0.1:'+str(server.server_port)
    def get(path):
        with opener.open(base+path,timeout=4) as response:return json.load(response)
    def post(path,data):
        request=urllib.request.Request(base+path,json.dumps(data).encode(),{'Content-Type':'application/json'})
        with opener.open(request,timeout=4) as response:return json.load(response)
    try:
        for endpoint in ['/','/map_manager.js','/navigation.js','/console.js','/style.css']:
            with opener.open(base+endpoint,timeout=4) as response:assert response.status==200
        session=post('/api/v1/login',{'username':'norco','password':'map-candidate-only'});csrf=session['csrf']
        nav=get('/api/v1/navigation/status');assert nav['map'],'No real map'
        saved=post('/api/v1/maps',{'csrf':csrf,'name':'候选验证地图','source_version':nav['map']['version'],'request_id':'candidate_map_save'})['map']
        assert get('/api/v1/maps')['maps'][0]['id']==saved['id']
        with opener.open(base+'/api/v1/maps/'+saved['id']+'/export',timeout=4) as response:assert response.read().startswith(b'PK')
        actual_cloud=get('/api/v1/navigation/pointcloud')
        if cloud_samples:assert actual_cloud['available'] and actual_cloud['points']
        else:assert actual_cloud['available'] is False and actual_cloud['points']==[]
        result={'duration_s':30,'cloud_samples':len(cloud_samples),'last_cloud':cloud_samples[-1] if cloud_samples else None,
                'cloud_stream_verified':bool(cloud_samples),'cloud_unavailable_handled':not bool(cloud_samples),'offline_map_fixture_used':fixture_used,
                'upstream':{'map_received':bool(upstream['map']),'mapping':upstream['mapping'],'reasons':upstream['reasons']},
                'map':nav['map'],'catalog_write_verified':True,'http_verified':True,'production_services_modified':False,'motion_commands_sent':False}
        (stage/'acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
        print('RESULT '+json.dumps({'manifest':manifest,'acceptance':result},ensure_ascii=False),flush=True)
    finally:server.shutdown();server.server_close();worker.join(timeout=2);app.network.close()
finally:
    if reader.poll() is None:reader.send_signal(signal.SIGINT)
    try:reader.wait(timeout=8)
    except subprocess.TimeoutExpired:reader.kill();reader.wait()
    log.close()
'''.replace('__CANDIDATE_FILES__',repr(files)).replace('__CANDIDATE_DEPLOY__',repr(deploy)).replace('__ALLOW_OFFLINE__',repr(args.allow_offline_fixture))
cmd=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@norco.local',"bash -c 'source /opt/ros/humble/setup.bash && exec /usr/bin/python3 -'"]
result=subprocess.run(cmd,input=program,capture_output=True,text=True)
(FOLDER/'candidate_run.log').write_text(result.stdout+result.stderr)
for line in result.stdout.splitlines():
    if line.startswith('RESULT '):
        v=json.loads(line[7:]);(FOLDER/'candidate.json').write_text(json.dumps(v['manifest'],indent=2)+'\n');(FOLDER/'candidate_acceptance.json').write_text(json.dumps(v['acceptance'],ensure_ascii=False,indent=2)+'\n');print(json.dumps(v['acceptance'],ensure_ascii=False),flush=True)
    else:print(line,flush=True)
if result.stderr:print(result.stderr,flush=True)
raise SystemExit(result.returncode)
