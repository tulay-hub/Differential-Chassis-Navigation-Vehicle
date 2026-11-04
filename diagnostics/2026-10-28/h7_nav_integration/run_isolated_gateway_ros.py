"""Stage the ROS adapter in a private remote directory and run isolated fake servers."""
import base64
from datetime import datetime
import json
from pathlib import Path
import shlex
import subprocess
from zoneinfo import ZoneInfo

folder=Path(__file__).resolve().parent;root=folder.parents[2]
payload={'adapter':base64.b64encode((root/'car_base/h7_ros_adapter.py').read_bytes()).decode(),
         'test':base64.b64encode((folder/'test_isolated_gateway_ros.py').read_bytes()).decode()}
stage='/home/norco/car_controller/logs/h7_nav_gateway_test_'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S')
program=r'''import base64,json,os,subprocess,sys
from pathlib import Path
p=json.load(sys.stdin);stage=Path(STAGE);(stage/'app/car_base').mkdir(parents=True,mode=0o700,exist_ok=False)
(stage/'app/car_base/__init__.py').touch()
(stage/'app/car_base/h7_ros_adapter.py').write_bytes(base64.b64decode(p['adapter'],validate=True))
test=stage/'test.py';test.write_bytes(base64.b64decode(p['test'],validate=True))
env=os.environ.copy();env.update(ROS_DOMAIN_ID=str(150+os.getpid()%60),ROS_LOCALHOST_ONLY='1',PYTHONUNBUFFERED='1')
cmd=['/bin/bash','-c','source /opt/ros/humble/setup.bash && exec /usr/bin/python3 -B "$1" "$2"','isolated-gateway',str(test),str(stage)]
r=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=45)
(stage/'test.log').write_text(r.stdout+'\n'+r.stderr)
if r.returncode:print('Isolated test failed in '+str(stage)+'\n'+r.stderr[-5000:],file=sys.stderr);sys.exit(r.returncode)
print(r.stdout.strip())'''.replace('STAGE',repr(stage))
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1',
     '-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=6','norco@norco.local',
     '/usr/bin/python3 -c '+shlex.quote(program)]
r=subprocess.run(ssh,input=json.dumps(payload),capture_output=True,text=True)
if r.returncode:print(r.stderr);raise SystemExit(r.returncode)
result=json.loads(r.stdout);result['stage']=stage
(folder/'isolated_gateway_ros_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False))
