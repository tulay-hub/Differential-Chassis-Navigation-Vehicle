"""Boot the entire candidate gateway in an isolated ROS domain with no base socket."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

stage=Path(sys.argv[1]);app=stage/'app';sys.path.insert(0,str(app))
from car_base.h7_gateway_client import GatewayClient

runtime=stage/'run';cache=stage/'cache';maps=stage/'maps';store=stage/'store'
for path in (runtime,cache,maps,store):path.mkdir(parents=True,exist_ok=True)
cfg=json.loads((app/'config/base_controller.json').read_text());cfg['socket']=str(stage/'absent-base.sock')
config=stage/'config.json';config.write_text(json.dumps(cfg));log=(stage/'gateway.log').open('w')
command=['/usr/bin/python3','-B',str(app/'scripts/h7_web_gateway.py'),'--runtime',str(runtime),'--navigation-cache',str(cache),
         '--map-store',str(store),'--export-directory',str(maps),'--job-db',str(stage/'jobs.sqlite3'),
         '--log-directory',str(stage/'logs'),'--config',str(config),'--process-script',str(app/'scripts/h7_gateway_process.sh')]
process=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,env=os.environ.copy())
result={}
try:
    end=time.monotonic()+12
    while time.monotonic()<end and not (runtime/'gateway.sock').exists():
        if process.poll() is not None:raise RuntimeError('gateway exited; see gateway.log')
        time.sleep(.05)
    assert (runtime/'gateway.sock').exists()
    client=GatewayClient(runtime/'gateway.sock',timeout=2)
    status=client.call('status');assert not status['readiness']['can_send_goal'] and status['active_map'] is None
    job=client.call('mapping_start',{'request_id':'isolated_start_001','reset':False})
    end=time.monotonic()+6
    while time.monotonic()<end:
        value=client.call('job',{'job_id':job['job_id']})
        if value['state'] in ('FAILED','REJECTED'):break
        time.sleep(.05)
    assert value['state']=='FAILED' and '停车' in value['reason']
    result.update(gateway_socket=True,offline_base_rejected=True,no_nav_ready=True,
                  isolated_domain=os.environ['ROS_DOMAIN_ID'],real_hardware_used=False,motion_commands_sent=False)
finally:
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:process.wait(timeout=10)
        except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
    log.close()
assert process.returncode==0,(process.returncode,(stage/'gateway.log').read_text()[-3000:])
assert json.loads((runtime/'velocity_authority.json').read_text())['mode']=='stopped'
result['shutdown_interlock_stopped']=True
print(json.dumps(result))
