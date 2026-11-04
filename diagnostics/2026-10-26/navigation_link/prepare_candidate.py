"""Stage and test isolated readers/estimator; never replaces production files."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess

FOLDER=Path(__file__).resolve().parent
ROOT=FOLDER.parents[2]
deploy=['car_base/navigation_data.py','car_base/web_server.py','car_base/api_contract.py',
        'web/index.html','web/style.css','web/console.js','web/app.js','web/navigation.js',
        'config/navigation_view.json','scripts/navigation_view_bridge.py','scripts/start_navigation_view.sh']
names=set(deploy)
names.update(str(p.relative_to(ROOT)) for p in (ROOT/'car_base').glob('*.py'))
names.update(str(p.relative_to(ROOT)) for p in (ROOT/'config').glob('*.json'))
names.add('config/lidar_fastdds.xml');names.add('config/chassis_outline.json')
payload={'app/'+name:base64.b64encode((ROOT/name).read_bytes()).decode() for name in names}
for p in (ROOT/'integration/encoder_imu_fusion').rglob('*'):
    if p.is_file() and p.suffix in ('.py','.yaml','.json'):
        payload['fusion/'+str(p.relative_to(ROOT/'integration/encoder_imu_fusion'))]=base64.b64encode(p.read_bytes()).decode()
payload['car-navigation-view.service']=base64.b64encode((ROOT/'deployment/car-navigation-view.service').read_bytes()).decode()
original=hashlib.sha256((FOLDER/'before/fusion/scripts/fusion_io.py').read_bytes()).hexdigest()
program=r'''
import base64,datetime,hashlib,http.cookiejar,json,os,signal,subprocess,sys,threading,time,urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo
import yaml
payload=PAYLOAD;deploy=DEPLOY;original=ORIGINAL
root=Path('/home/norco/car_controller');fusion=Path('/home/norco/encoder_imu_fusion')
assert hashlib.sha256((fusion/'scripts/fusion_io.py').read_bytes()).hexdigest()==original,'Live fusion changed since inspection'
stage=root/'logs'/('navigation_candidate_'+datetime.datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'));stage.mkdir()
for name,data in payload.items():
    p=stage/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(base64.b64decode(data))
expected={};before={}
for name in deploy:
    p=root/name;data=p.read_bytes() if p.exists() else None
    expected[name]=hashlib.sha256(data).hexdigest() if data is not None else None
    if data is not None:before[name]=base64.b64encode(data).decode()
(stage/'live_before.json').write_text(json.dumps(before))
manifest={'candidate':str(stage),'expected':expected,'files':{name:hashlib.sha256((stage/'app'/name).read_bytes()).hexdigest() for name in deploy},
          'fusion_expected':original,'fusion_files':{name:hashlib.sha256((stage/'fusion/scripts'/name).read_bytes()).hexdigest() for name in ['fusion_io.py','fusion_watchdog.py']},
          'unit_sha256':hashlib.sha256((stage/'car-navigation-view.service').read_bytes()).hexdigest()}
(stage/'manifest.json').write_text(json.dumps(manifest,indent=2))
print('STAGED '+str(stage),flush=True)
sys.path.insert(0,str(stage/'app'))
from car_base.ipc import Client
with Client('/tmp/norco_car_base.sock') as c:base_before=c.call('status')
cfg=json.loads((stage/'fusion/config/settings.json').read_text())
cfg.update(output_topic='/fusion_shadow/odom',publish_tf=False,candidate_topic='/fusion_shadow/odom_candidate',
           status_topic='/fusion_shadow/status',imu_output_topic='/fusion_shadow/imu',wheel_measurement_topic='/fusion_shadow/wheel')
assert not cfg['publish_tf'] and cfg['output_topic'].startswith('/fusion_shadow/')
shadow=stage/'fusion/config/shadow.json';shadow.write_text(json.dumps(cfg))
ekf=yaml.safe_load((stage/'fusion/config/ekf_runtime.yaml').read_text());params=ekf['/**']['ros__parameters']
params.update(imu0='/fusion_shadow/imu',odom0='/fusion_shadow/wheel',publish_tf=False)
ekf_file=stage/'fusion/config/ekf_shadow.yaml';ekf_file.write_text(yaml.safe_dump(ekf))
environment=os.environ.copy();environment.update(RMW_FASTRTPS_PUBLICATION_MODE='ASYNCHRONOUS',
    FASTRTPS_DEFAULT_PROFILES_FILE=str(fusion/'config/fastdds_local_udp.xml'),
    TULAY_FUSION_CONFIG=str(shadow),TULAY_FUSION_NODE='encoder_imu_io_candidate')
processes=[];logs=[]
def start(args,env,name):
    log=(stage/(name+'.log')).open('w');logs.append(log)
    p=subprocess.Popen(args,env=env,stdout=log,stderr=subprocess.STDOUT);processes.append(p);return p
try:
    start(['/usr/bin/python3','-u',str(stage/'fusion/scripts/fusion_io.py')],environment,'fusion_shadow')
    start(['/opt/ros/humble/lib/robot_localization/ekf_node','--ros-args','-r','__node:=encoder_imu_ekf_candidate',
           '-r','__ns:=/fusion_shadow','--params-file',str(ekf_file),'-r','odometry/filtered:=/fusion_shadow/odom_candidate'],environment,'ekf_shadow')
    view_env=os.environ.copy();view_env.update(RMW_FASTRTPS_PUBLICATION_MODE='ASYNCHRONOUS',FASTRTPS_DEFAULT_PROFILES_FILE=str(stage/'app/config/lidar_fastdds.xml'))
    start(['/usr/bin/python3','-u',str(stage/'app/scripts/navigation_view_bridge.py'),'--config',str(stage/'app/config/navigation_view.json'),'--cache-dir',str(stage/'nav_cache')],view_env,'navigation_view')
    import rclpy
    from nav_msgs.msg import Odometry
    from std_msgs.msg import String
    from rclpy.qos import qos_profile_sensor_data
    rclpy.init();node=rclpy.create_node('tulay_shadow_acceptance');states=[];times=[];ages=[]
    def status(msg):states.append(json.loads(msg.data))
    def odom(msg):
        times.append(time.monotonic());ages.append(node.get_clock().now().nanoseconds/1e9-msg.header.stamp.sec-msg.header.stamp.nanosec/1e9)
    a=node.create_subscription(String,'/fusion_shadow/status',status,10)
    b=node.create_subscription(Odometry,'/fusion_shadow/odom',odom,qos_profile_sensor_data)
    start_time=time.monotonic();last_report=0
    while time.monotonic()-start_time<60:
        if any(p.poll() is not None for p in processes):raise RuntimeError('Candidate worker exited; inspect '+str(stage))
        rclpy.spin_once(node,timeout_sec=.05)
        elapsed=time.monotonic()-start_time
        if elapsed-last_report>=15:
            print('SHADOW '+json.dumps({'seconds':round(elapsed),'odom_received':len(times),'healthy':states[-1].get('healthy') if states else None}),flush=True);last_report=elapsed
    node.destroy_node();rclpy.shutdown()
    assert len(times)>500 and states,'No sustained shadow odometry'
    assert not any(s['restart_required'] for s in states),'Shadow fault latched'
    assert states[-1]['healthy'],'Shadow inputs not healthy'
    result={'duration_s':60,'shadow_odom_count':len(times),'shadow_hz':(len(times)-1)/(times[-1]-times[0]),
            'max_output_gap_s':max(y-x for x,y in zip(times,times[1:])),
            'last_stamp_age_s':ages[-1],'shadow_status':states[-1],'published_live_tf':False,'motion_commands_sent':False}
    from car_base import web_server
    web_cfg=json.loads((stage/'app/config/base_controller.json').read_text());web_cfg['socket']=str(stage/'no-hardware.sock')
    app=web_server.WebApp(web_cfg,web_server.password_record('candidate-http-only'),network_config=stage/'app/config/web_network.json',navigation_cache=stage/'nav_cache')
    server=web_server.Server(('127.0.0.1',0),app);worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    base='http://127.0.0.1:'+str(server.server_port);checks={}
    try:
        for endpoint in ['/','/navigation.js','/style.css','/console.js','/app.js']:
            with opener.open(base+endpoint,timeout=3) as response:checks[endpoint]=response.status
        req=urllib.request.Request(base+'/api/v1/login',json.dumps({'username':'norco','password':'candidate-http-only'}).encode(),{'Content-Type':'application/json'})
        with opener.open(req,timeout=3):pass
        for endpoint in ['/api/v1/navigation/status','/api/v1/navigation/pose','/api/v1/maps/current']:
            with opener.open(base+endpoint,timeout=3) as response:checks[endpoint]=response.status
        with opener.open(base+'/api/v1/navigation/status',timeout=3) as response:view=json.load(response)
        if view['map']:
            with opener.open(base+'/api/v1/maps/current/image?version='+view['map']['version'],timeout=3) as response:
                assert response.read().startswith(b'\x89PNG');checks['map_image']=200
        result['candidate_http']=checks;result['live_map_view']=view
    finally:server.shutdown();server.server_close();worker.join(timeout=2);app.network.close()
    with Client('/tmp/norco_car_base.sock') as c:base_after=c.call('status')
    result['base_before']={k:base_before.get(k) for k in ['process_id','state','owner','physical_target_rpm']}
    result['base_after']={k:base_after.get(k) for k in ['process_id','state','owner','physical_target_rpm']}
    assert result['base_before']==result['base_after'],'Chassis changed during shadow acceptance'
    (stage/'acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print('RESULT '+json.dumps({'manifest':manifest,'acceptance':result},ensure_ascii=False),flush=True)
finally:
    for p in reversed(processes):
        if p.poll() is None:p.send_signal(signal.SIGINT)
    for p in reversed(processes):
        try:p.wait(timeout=10)
        except subprocess.TimeoutExpired:p.kill();p.wait()
    for log in logs:log.close()
'''.replace('PAYLOAD',repr(payload)).replace('DEPLOY',repr(deploy)).replace('ORIGINAL',repr(original))
command=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@norco.local',"bash -c 'source /opt/ros/humble/setup.bash && exec /usr/bin/python3 -'"]
log=FOLDER/'candidate_run.log'
with log.open('w') as stream:
    p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    p.stdin.write(program);p.stdin.close()
    for line in p.stdout:
        stream.write(line);stream.flush()
        if line.startswith('RESULT '):
            value=json.loads(line[7:]);(FOLDER/'candidate.json').write_text(json.dumps(value['manifest'],indent=2)+'\n')
            (FOLDER/'candidate_acceptance.json').write_text(json.dumps(value['acceptance'],ensure_ascii=False,indent=2)+'\n')
            print(json.dumps({'candidate':value['manifest']['candidate'],'shadow_hz':value['acceptance']['shadow_hz'],'live_map_available':bool(value['acceptance']['live_map_view']['map'])},ensure_ascii=False),flush=True)
        else:print(line.rstrip(),flush=True)
    raise SystemExit(p.wait())
