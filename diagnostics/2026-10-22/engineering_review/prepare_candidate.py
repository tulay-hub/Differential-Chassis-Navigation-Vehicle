import base64,hashlib,json,subprocess
from pathlib import Path
folder=Path(__file__).resolve().parent;root=folder.parents[2]
deploy=['car_base/web_server.py','car_base/api_contract.py','car_base/api_client.py',
        'web/index.html','web/app.js','web/style.css','web/telemetry.js','web/console.js',
        'scripts/navigation_preflight.py','examples/read_chassis_api.py','docs/openapi_v1.json','docs/api_v1.md','docs/engineering_review_20261022.md']
names=set(deploy)
for directory in ('car_base','scripts','tests','config'):
 names.update(str(p.relative_to(root)) for p in (root/directory).iterdir() if p.is_file() and p.suffix in ('.py','.json','.xml','.yaml','.sh'))
files={name:base64.b64encode((root/name).read_bytes()).decode() for name in sorted(names)}
program=r'''
import base64,datetime,hashlib,json,subprocess,sys
from pathlib import Path
root=Path('/home/norco/car_controller');deploy=DEPLOY;files=FILES
candidate=root/'logs'/('engineering_candidate_'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S'));candidate.mkdir()
expected={name:hashlib.sha256((root/name).read_bytes()).hexdigest() if (root/name).exists() else None for name in deploy}
for name,encoded in files.items():
 target=candidate/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(base64.b64decode(encoded))
commands=[['/usr/bin/python3','-B','-m','unittest','discover','-s','tests','-p','test_api_v1.py','-v'],
 ['/usr/bin/python3','-B','-m','unittest','discover','-s','tests','-p','test_network_status.py','-v'],
 ['/usr/bin/python3','-B','tests/integration_api_stream.py']]
checks=[]
for index,command in enumerate(commands):
 result=subprocess.run(command,cwd=candidate,capture_output=True,text=True,timeout=40)
 (candidate/('acceptance_'+str(index)+'.log')).write_text(result.stdout+result.stderr)
 checks.append({'command':command[-1],'returncode':result.returncode,'summary':(result.stdout+result.stderr)[-700:]})
 if result.returncode:print(json.dumps({'candidate':str(candidate),'checks':checks}));sys.exit(result.returncode)
manifest={'candidate':str(candidate),'expected':expected,'files':{name:hashlib.sha256((candidate/name).read_bytes()).hexdigest() for name in deploy},'checks':checks}
(candidate/'review_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');print(json.dumps(manifest))
'''.replace('DEPLOY',repr(deploy)).replace('FILES',repr(files))
result=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=4','norco@10.10.24.168','python3 -'],input=program,text=True,capture_output=True)
if result.stdout:(folder/'candidate_result.json').write_text(result.stdout)
print(result.stdout);print(result.stderr);raise SystemExit(result.returncode)
