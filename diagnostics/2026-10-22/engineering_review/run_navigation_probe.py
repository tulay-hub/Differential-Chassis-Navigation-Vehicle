import base64,json,subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[3]
script=base64.b64encode((root/'scripts/navigation_preflight.py').read_bytes()).decode()
program="""import base64,json,subprocess,tempfile,sys
from pathlib import Path
sys.path.insert(0,'/home/norco/car_controller');from car_base.ipc import Client
with Client('/tmp/norco_car_base.sock') as client:before=client.call('status')
with tempfile.TemporaryDirectory(prefix='tulay_nav_audit_') as folder:
 p=Path(folder)/'preflight.py';out=Path(folder)/'report.json';p.write_bytes(base64.b64decode(SCRIPT))
 r=subprocess.run(['/bin/bash','-c','source /opt/ros/humble/setup.bash && /usr/bin/python3 \"$1\" --seconds 4 --config /home/norco/car_controller/config/base_controller.json --output \"$2\"','probe',str(p),str(out)],capture_output=True,text=True,timeout=30)
 if r.returncode:print(r.stderr);sys.exit(r.returncode)
 report=json.loads(out.read_text())
with Client('/tmp/norco_car_base.sock') as client:after=client.call('status')
for key,value in [('base_before',before),('base_after',after)]:report[key]={k:value.get(k) for k in ('process_id','state','owner','physical_target_rpm')}
print(json.dumps(report,ensure_ascii=False))""".replace('SCRIPT',repr(script))
r=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=4','norco@10.10.24.168','python3 -'],input=program,text=True,capture_output=True)
if r.returncode:print(r.stdout,r.stderr);raise SystemExit(r.returncode)
report=json.loads(r.stdout);(Path(__file__).parent/'navigation_current.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:report[k] for k in ('checks','nodes','odometry_topics','scan_topics','cmd_vel_publishers','base_before','base_after')},ensure_ascii=False,indent=2))
print(json.dumps({t:{k:o.get(k) for k in ('hz','age_s','frame_id','points')} for t,o in report['topics'].items() if t not in ('/tf','/tf_static')},ensure_ascii=False))
