"""Stage and test candidate on a simulated controller; never touch production services."""
import base64
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
from zoneinfo import ZoneInfo

folder=Path(__file__).resolve().parent
root=folder.parents[2]
names=['config/web_motion.json','car_base/point_goal.py','car_base/web_server.py','car_base/api_contract.py',
       'web/app.js','web/index.html','web/console.js','web/style.css','docs/api_v1.md','docs/openapi_v1.json']
tests=['tests/web_test_support.py','tests/test_manual_sequence.py',
       'tests/test_manual_sequence_integration.py','tests/test_manual_network_jitter.py',
       'tests/test_point_goal.py','tests/test_route_goal.py','tests/benchmark_point_tracking.py',
       'tests/test_web_supervision.py','tests/test_api_v1.py']
digest=lambda b:hashlib.sha256(b).hexdigest()
before=folder/'before';color_before=root/'diagnostics/2026-10-27/trail_color/before'
expected={n:digest(((color_before if n in ('web/console.js','web/style.css') else before)/n).read_bytes()) for n in names}
files={n:digest((root/n).read_bytes()) for n in names}
stage='/home/norco/car_controller/logs/teleop_5m_candidate_'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S')
manifest={'candidate':stage,'expected':expected,'files':files}
payload={'manifest':manifest,'content':{n:base64.b64encode((root/n).read_bytes()).decode() for n in names},
         'tests':{n:base64.b64encode((root/n).read_bytes()).decode() for n in tests}}
program=r'''import base64,hashlib,json,re,shutil,subprocess,sys
from pathlib import Path
p=json.load(sys.stdin);m=p['manifest'];root=Path('/home/norco/car_controller');stage=Path(m['candidate']);app=stage/'app'
sha=lambda b:hashlib.sha256(b).hexdigest()
for n,h in m['expected'].items():assert sha((root/n).read_bytes())==h,'Production source changed: '+n
stage.mkdir(parents=True,mode=0o700,exist_ok=False);app.mkdir()
for d in ['car_base','web']:
 shutil.copytree(root/d,app/d,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
(app/'config').mkdir();(app/'scripts').mkdir()
(app/'tests').mkdir();(app/'tests/__init__.py').touch()
for f in ['base_controller.json','web_motion.json','web_network.json']:
 shutil.copy2(root/'config'/f,app/'config'/f)
for f in ['car_base_controller.py','car_base_web.py','zlac_readonly_probe.py','zlac_wheel_control.py']:
 shutil.copy2(root/'scripts'/f,app/'scripts'/f)
for group in ['content','tests']:
 for n,encoded in p[group].items():
  data=base64.b64decode(encoded,validate=True)
  if group=='content':assert sha(data)==m['files'][n]
  dest=app/n;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
(stage/'manifest.json').write_text(json.dumps(m,indent=2))
patterns=['test_manual_sequence.py','test_manual_sequence_integration.py','test_manual_network_jitter.py',
          'test_point_goal.py','test_route_goal.py','test_web_supervision.py','test_api_v1.py']
results={}
for pattern in patterns:
 run=subprocess.run(['/usr/bin/python3','-B','-m','unittest','discover','-s','tests','-p',pattern],cwd=app,text=True,capture_output=True,timeout=60)
 (stage/(pattern+'.log')).write_text(run.stdout+'\n'+run.stderr)
 if run.returncode:raise RuntimeError('Candidate test failed: '+pattern+'\n'+run.stderr[-2500:])
 match=re.search(r'Ran (\d+) tests?',run.stderr);results[pattern]=int(match.group(1)) if match else 0
report={'production_modified':False,'real_hardware_used':False,'tests':results,'total':sum(results.values()),'stage':str(stage)}
(stage/'acceptance.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))'''
ssh=['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1',
     '-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=8','norco@norco.local',
     '/usr/bin/python3 -c '+shlex.quote(program)]
result=subprocess.run(ssh,input=json.dumps(payload),capture_output=True,text=True)
if result.returncode:
    print(result.stderr);raise SystemExit(result.returncode)
report=json.loads(result.stdout)
(folder/'candidate.json').write_text(json.dumps(manifest,indent=2)+'\n')
(folder/'candidate_acceptance.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report))
