import base64
from datetime import datetime
import json
from pathlib import Path
import shlex
import subprocess
from zoneinfo import ZoneInfo

folder=Path(__file__).resolve().parent;root=folder.parents[2]
files=list((root/'car_base').glob('*.py'))+[root/'scripts/h7_web_gateway.py',root/'scripts/h7_gateway_process.sh',root/'config/base_controller.json']
payload={'files':{str(p.relative_to(root)):base64.b64encode(p.read_bytes()).decode() for p in files},
         'test':base64.b64encode((folder/'test_isolated_gateway_boot.py').read_bytes()).decode()}
stage='/home/norco/car_controller/logs/h7_gateway_boot_test_'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S')
program=r'''import base64,json,os,subprocess,sys
from pathlib import Path
p=json.load(sys.stdin);stage=Path(STAGE);stage.mkdir(parents=True,mode=0o700,exist_ok=False)
for name,data in p['files'].items():
 f=stage/'app'/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(base64.b64decode(data,validate=True))
test=stage/'test.py';test.write_bytes(base64.b64decode(p['test'],validate=True))
env=os.environ.copy();env.update(ROS_DOMAIN_ID=str(150+os.getpid()%60),ROS_LOCALHOST_ONLY='1',PYTHONUNBUFFERED='1')
cmd=['/bin/bash','-c','source /opt/ros/humble/setup.bash && exec /usr/bin/python3 -B "$1" "$2"','isolated-boot',str(test),str(stage)]
r=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=40)
(stage/'test.log').write_text(r.stdout+'\n'+r.stderr)
if r.returncode:print('Isolated gateway boot failed in '+str(stage)+'\n'+r.stderr[-4000:],file=sys.stderr);sys.exit(r.returncode)
print(r.stdout.strip())'''.replace('STAGE',repr(stage))
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes',
     '-o','BatchMode=yes','-o','ConnectTimeout=6','norco@norco.local','/usr/bin/python3 -c '+shlex.quote(program)]
r=subprocess.run(ssh,input=json.dumps(payload),capture_output=True,text=True)
if r.returncode:print(r.stderr);raise SystemExit(r.returncode)
result=json.loads(r.stdout);result['stage']=stage
(folder/'isolated_gateway_boot_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False))
