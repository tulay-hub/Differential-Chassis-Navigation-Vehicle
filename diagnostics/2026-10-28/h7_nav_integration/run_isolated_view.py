"""Copy the view candidate to a private directory and run an isolated ROS test."""
import base64
from datetime import datetime
import json
from pathlib import Path
import shlex
import subprocess
from zoneinfo import ZoneInfo

folder=Path(__file__).resolve().parent;root=folder.parents[2]
files=['config/navigation_view.json','scripts/navigation_view_bridge.py','car_base/navigation_data.py']
payload={'files':{n:base64.b64encode((root/n).read_bytes()).decode() for n in files},
         'test':base64.b64encode((folder/'test_isolated_view.py').read_bytes()).decode()}
stage='/home/norco/car_controller/logs/h7_nav_view_candidate_'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S')
program=r'''import base64,json,os,shutil,subprocess,sys
from pathlib import Path
p=json.load(sys.stdin);stage=Path(STAGE);stage.mkdir(parents=True,mode=0o700,exist_ok=False);app=stage/'app'
for n,data in p['files'].items():
 path=app/n;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(base64.b64decode(data,validate=True))
(app/'car_base/__init__.py').touch();shutil.copy2('/home/norco/car_controller/config/chassis_outline.json',app/'config/chassis_outline.json')
test=stage/'test_isolated_view.py';test.write_bytes(base64.b64decode(p['test'],validate=True))
env=os.environ.copy();env.update(ROS_DOMAIN_ID=str(150+os.getpid()%60),ROS_LOCALHOST_ONLY='1',PYTHONUNBUFFERED='1')
cmd=['/bin/bash','-c','source /opt/ros/humble/setup.bash && exec /usr/bin/python3 -B "$1" "$2"','isolated-view',str(test),str(stage)]
r=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=75)
(stage/'test.log').write_text(r.stdout+'\n'+r.stderr)
if r.returncode:print('Isolated test failed in '+str(stage)+'\n'+r.stderr[-3500:],file=sys.stderr);sys.exit(r.returncode)
print(r.stdout.strip())'''.replace('STAGE',repr(stage))
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1',
     '-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=6','norco@norco.local',
     '/usr/bin/python3 -c '+shlex.quote(program)]
r=subprocess.run(ssh,input=json.dumps(payload),capture_output=True,text=True)
if r.returncode:print(r.stderr);raise SystemExit(r.returncode)
result=json.loads(r.stdout);result['stage']=stage
(folder/'isolated_view_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False))
