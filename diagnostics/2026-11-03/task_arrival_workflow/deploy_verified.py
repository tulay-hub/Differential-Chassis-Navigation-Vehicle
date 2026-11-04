"""Apply only after explicit approval; restore existing input services, never motion."""
import argparse,ast,hashlib,json,os,shutil,stat,subprocess,sys,tempfile,time,urllib.request,urllib.error,uuid,sqlite3
from pathlib import Path
ROOT=Path('/home/norco/car_controller');WEB='car-web-controller.service';PLATFORM='h7-platform.service'
ALLOW_STOP_MODES=False
ALLOWED={'/home/norco/car_controller/car_base/api_contract.py', '/home/norco/car_controller/web/map_manager.js', '/home/norco/algorithm_ws/src/web/h7_web_gateway/h7_web_gateway/h7_gateway_core.py', '/home/norco/car_controller/car_base/map_store.py', '/home/norco/car_controller/web/h7_gateway_ui.js', '/home/norco/car_controller/web/task_log.js', '/home/norco/car_controller/web/app.js', '/home/norco/algorithm_ws/build/h7_web_gateway/h7_web_gateway/h7_gateway_runtime.py', '/home/norco/car_controller/web/style.css', '/home/norco/algorithm_ws/build/h7_web_gateway/h7_web_gateway/h7_gateway_core.py', '/home/norco/car_controller/car_base/web_server.py', '/home/norco/car_controller/web/index.html', '/home/norco/algorithm_ws/src/web/h7_web_gateway/h7_web_gateway/h7_gateway_runtime.py', '/home/norco/car_controller/car_base/task_steps.py'}
def run(args,timeout=60):
 r=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
 if r.returncode:raise RuntimeError('Command failed: '+' '.join(args)+'; '+r.stderr[-800:])
 return r.stdout
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
def unit(n):return dict(x.split('=',1) for x in run(['systemctl','show',n,'-p','MainPID','-p','ActiveState','-p','UnitFileState']).splitlines())
def ctl(op,n):run(['sudo','-n','systemctl',op,n])
def parked():
 from car_base.ipc import Client
 from car_base.model import load_config
 with Client(load_config(ROOT/'config/base_controller.json')['socket']) as c:s=c.call('status')
 if s['state']!='DISABLED' or s['owner'] is not None or not 0<=s.get('feedback_age_s',99)<=.3 or any(abs(x)>.2 for x in s['physical_feedback_rpm']) or any(abs(x)>.01 for x in s['physical_target_rpm']):raise RuntimeError('Chassis is not parked')
 return s
def gateway():
 from car_base.h7_gateway_client import GatewayClient
 return GatewayClient()
def quiet():
 s=gateway().call('status');m=s.get('managed_processes',{})
 if s.get('active_job') or s.get('operation_job') or m.get('mapping'):raise RuntimeError('Active navigation task, mapping or mode operation must not be interrupted')
 if not ALLOW_STOP_MODES and any(m.get(k) for k in ['localization','navigation']):raise RuntimeError('Explicit --allow-stop-modes approval is required for the current localization/navigation session')
 if any(m.get(k) for k in ['driver','fusion','scan']) and not all(m.get(k) for k in ['driver','fusion','scan']):raise RuntimeError('Partial input ownership requires separate recovery')
 return s
def approved_quiet(manifest):
 state=quiet();modes=state.get('managed_processes',{})
 if any(modes.get(n) for n in ['localization','navigation']):
  actual=state.get('active_map') or {};expected=manifest.get('expected_active_map') or {}
  if not expected or any(actual.get(k)!=expected.get(k) for k in ['map_id','map_revision']):raise RuntimeError('Active localization map changed since approval; refusing to end a new session')
 return state

def protected():
 names={line.split()[0] for line in run(['systemctl','list-units','--type=service','--no-pager','--no-legend','--plain']).splitlines() if line.split() and line.split()[0].startswith(('car-','h7-','livox','norco-car-'))}
 return {n:unit(n) for n in sorted(names-{WEB,PLATFORM})}
def network():
 return {'addr':{x['ifname']:[a['local']+'/'+str(a['prefixlen']) for a in x.get('addr_info',[])] for x in json.loads(run(['ip','-j','-4','addr']))},'routes':json.loads(run(['ip','-j','-4','route'])), 'config':{str(p):digest(p) for p in [ROOT/'config/base_controller.json',ROOT/'config/web_network.json',Path('/etc/avahi/avahi-daemon.conf')]}}
def maps():
 return {str(p):digest(p) for root in [Path('/home/norco/h7_mapping_ws/maps'),ROOT/'data/map_workspace',Path('/home/norco/algorithm_ws/data/maps')] for p in root.rglob('*') if p.is_file() and p.suffix in ['.yaml','.pgm','.png']}
def atomic(p,data,mode):
 fd,name=tempfile.mkstemp(prefix='.localization-v1-',dir=p.parent)
 try:
  with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
  os.chmod(name,mode);os.replace(name,p)
 finally:
  if os.path.exists(name):os.unlink(name)
def wait(check,timeout=30):
 end=time.monotonic()+timeout;last=None
 while time.monotonic()<end:
  try:return check()
  except Exception as e:last=e;time.sleep(.25)
 raise RuntimeError('Wait failed: '+str(last))
def restore_inputs(before):
 wait(quiet)
 expected=before.get('managed_processes',{})
 if all(expected.get(n) for n in ['driver','fusion','scan']):
  job=gateway().call('inputs_start',{'request_id':'deploy_inputs_'+uuid.uuid4().hex})
  def finished():
   j=gateway().call('job',{'job_id':job['job_id']})
   if j['state']!='SUCCEEDED':raise RuntimeError(j.get('reason') or j['state'])
   s=quiet()
   if not all(s.get('managed_processes',{}).get(n) for n in ['driver','fusion','scan']):raise RuntimeError('Inputs not restored')
   if not s.get('readiness',{}).get('inputs_ready'):raise RuntimeError('Input data are not fresh')
   return s
  return wait(finished,75)
 return quiet()
def http_verify(manifest,addresses):
 op=urllib.request.build_opener(urllib.request.ProxyHandler({}));out=[]
 for host in addresses:
  origin='http://'+host+':8080'
  for n,row in manifest['files'].items():
   if n.startswith(str(ROOT/'web')+'/'):
    resource=Path(n).name
    with op.open(origin+('/' if resource=='index.html' else '/'+resource),timeout=4) as r:data=r.read()
    if hashlib.sha256(data).hexdigest()!=row['candidate_sha256']:raise RuntimeError('HTTP resource mismatch: '+n)
  for endpoint in ['/api/v1/navigation/runs','/api/v1/navigation/log']:
   try:op.open(origin+endpoint,timeout=4)
   except urllib.error.HTTPError as error:
    if error.code!=401:raise
   else:raise RuntimeError('Unauthenticated read API unexpectedly allowed')
  out.append(origin)
 return out
def installation_plan(manifest,payload,modes):
 plan={};aliases={}
 for name,row in manifest['files'].items():
  target=str(Path(name).resolve(strict=False));aliases[name]=target
  if target in plan:
   old=plan[target]
   if old['baseline_sha256']!=row['baseline_sha256'] or old['data']!=payload[name]:raise RuntimeError('Conflicting candidates for one actual file: '+target)
  else:plan[target]={'data':payload[name],'mode':modes[name],'baseline_sha256':row['baseline_sha256']}
 return plan,aliases


DATABASES={'workspace':ROOT/'data/map_workspace/workspace.sqlite3','jobs':ROOT/'data/h7_gateway/jobs.sqlite3'}
def connect_readonly(path):return sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True)
def table_hash(connection,table):
 h=hashlib.sha256()
 for row in connection.execute('SELECT * FROM '+table+' ORDER BY rowid'):
  values=[{'blob_sha256':hashlib.sha256(v).hexdigest()} if isinstance(v,bytes) else v for v in row]
  h.update(json.dumps(values,ensure_ascii=False,allow_nan=False).encode());h.update(b'\n')
 return h.hexdigest()
def database_state():
 result={'map_tables':{},'terminal_jobs':{}}
 if DATABASES['workspace'].exists():
  with connect_readonly(DATABASES['workspace']) as c:
   names={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
   result['map_tables']={n:table_hash(c,n) for n in ['maps','versions','waypoints','tasks','map_archives'] if n in names}
 if DATABASES['jobs'].exists():
  with connect_readonly(DATABASES['jobs']) as c:
   for identity,state,record in c.execute('SELECT job_id,state,record FROM jobs'):
    if state in ['SUCCEEDED','CANCELED','ABORTED','FAILED','REJECTED']:result['terminal_jobs'][identity]=hashlib.sha256(record.encode()).hexdigest()
 return result
def backup_databases(backup):
 folder=backup/'databases';folder.mkdir(mode=0o700)
 for name,path in DATABASES.items():
  if not path.exists():continue
  destination=folder/(name+'.sqlite3')
  with connect_readonly(path) as src,sqlite3.connect(destination) as dst:src.backup(dst)
  destination.chmod(0o600)
def ensure_map_schema():
 from car_base.map_store import MapStore
 with MapStore(ROOT/'data/map_workspace',Path('/home/norco/algorithm_ws/data/maps')).db():pass
def verify_database_state(before):
 after=database_state()
 if after['map_tables']!=before['map_tables']:raise RuntimeError('Existing map/waypoint/task records changed')
 if any(after['terminal_jobs'].get(k)!=v for k,v in before['terminal_jobs'].items()):raise RuntimeError('Existing terminal task history changed')
 for name,table in [('workspace','task_step_options'),('jobs','job_events')]:
  with connect_readonly(DATABASES[name]) as c:
   if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():raise RuntimeError('New compatible table missing: '+table)

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--directory',required=True);parser.add_argument('--apply',action='store_true');parser.add_argument('--allow-stop-modes',action='store_true');a=parser.parse_args();globals()['ALLOW_STOP_MODES']=a.allow_stop_modes;folder=Path(a.directory);sys.path.insert(0,str(ROOT))
 m=json.loads((folder/'deployment_manifest.json').read_text());assert set(m['files'])==ALLOWED
 payload={};modes={}
 for n,row in m['files'].items():
  p=Path(n);assert not p.is_symlink() and digest(p)==row['baseline_sha256'],'Baseline changed: '+n
  data=(folder/'candidate'/n.lstrip('/')).read_bytes();assert hashlib.sha256(data).hexdigest()==row['candidate_sha256']
  if n.endswith('.py'):ast.parse(data,filename=n)
  payload[n]=data;modes[n]=stat.S_IMODE(p.stat().st_mode) if p.exists() else 0o644
 plan,aliases=installation_plan(m,payload,modes)
 if not set(plan)<=ALLOWED:raise RuntimeError('Unexpected resolved deployment target')
 before={'base':parked(),'gateway':approved_quiet(m),'protected':protected(),'network':network(),'maps':maps(),'services':{n:unit(n) for n in [WEB,PLATFORM]}}
 if any(v['ActiveState']!='active' for v in before['services'].values()):raise RuntimeError('Required service inactive')
 (folder/'precheck.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n');print(json.dumps({'event':'precheck_passed','apply':a.apply,'logical_paths':len(payload),'actual_files':len(plan)}),flush=True)
 if not a.apply:return
 backup=ROOT/'logs/source_backups'/('task_arrival_workflow_'+time.strftime('%Y%m%dT%H%M%S'));backup.mkdir(parents=True,mode=0o700)
 for n in payload:
  d=backup/n.lstrip('/');d.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(n,d) if Path(n).exists() else None
 (backup/'before.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n');changed=[];web_stopped=False;platform_stopped=False
 try:
  approved_quiet(m);parked();ctl('stop',WEB);web_stopped=True;approved_quiet(m);parked();platform_stopped=True;ctl('stop',PLATFORM)
  before['database']=database_state();backup_databases(backup)
  (backup/'before.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n')
  if protected()!=before['protected'] or network()!=before['network']:raise RuntimeError('Protected state changed')
  if any(str(Path(n).resolve(strict=False))!=target for n,target in aliases.items()):raise RuntimeError('Deployment path alias changed')
  for n,row in plan.items():
   if digest(Path(n))!=row['baseline_sha256']:raise RuntimeError('Concurrent change: '+n)
   atomic(Path(n),row['data'],row['mode']);changed.append(n)
  ensure_map_schema()
  ctl('start',PLATFORM);after_gateway=restore_inputs(before['gateway']);ctl('start',WEB)
  addresses=['192.168.66.1','192.168.30.66']+[ip.split('/')[0] for ip in before['network']['addr'].get('p2p0',[])]
  http=wait(lambda:http_verify(m,addresses));after_base=parked()
  if after_base['process_id']!=before['base']['process_id'] or after_base['odometry']!=before['base']['odometry']:raise RuntimeError('Base/odometry changed')
  if protected()!=before['protected'] or network()!=before['network'] or maps()!=before['maps']:raise RuntimeError('Protected state or map exports changed')
  verify_database_state(before['database'])
  history=gateway().call('run_history',{'limit':1});log=gateway().call('navigation_log',{})
  if 'runs' not in history or 'text' not in log:raise RuntimeError('New read API schema mismatch')
  for n,row in m['files'].items():
   if digest(Path(n))!=row['candidate_sha256']:raise RuntimeError('Installed checksum mismatch: '+n)
  result={'status':'deployed_verified_no_motion_test','backup':str(backup),'http':http,'inputs_restored':True,'other_services_preserved':True,'network_preserved':True,'map_exports_preserved':True,'odometry_preserved':True,'motion_requests_sent':False,'gateway_mode':after_gateway['mode'],'database_backups':str(backup/'databases'),'existing_map_and_terminal_job_data_preserved':True,'new_read_apis_verified':True,'ended_localization_navigation':bool(before['gateway'].get('managed_processes',{}).get('localization') or before['gateway'].get('managed_processes',{}).get('navigation'))}
 except Exception as error:
  errors=[]
  if platform_stopped:
   for n in [WEB,PLATFORM]:
    try:ctl('stop',n)
    except Exception as e:errors.append(str(e))
  for n in reversed(changed):
   try:
    if digest(Path(n))!=m['files'][n]['candidate_sha256']:raise RuntimeError('Concurrent edit blocks rollback: '+n)
    if m['files'][n]['baseline_sha256'] is None:Path(n).unlink()
    else:atomic(Path(n),(backup/n.lstrip('/')).read_bytes(),modes[n])
   except Exception as e:errors.append(str(e))
  if platform_stopped:
   try:ctl('start',PLATFORM);restore_inputs(before['gateway'])
   except Exception as e:errors.append(str(e))
  if web_stopped:
   try:ctl('start',WEB)
   except Exception as e:errors.append(str(e))
  result={'status':'failed_rolled_back' if not errors else 'failed_recovery_required','error':str(error),'rollback_errors':errors,'backup':str(backup),'database_rollback':'No database file is overwritten; compatible additive tables and existing data are retained'}
  (folder/'deployment_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False),flush=True);raise
 (folder/'deployment_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');(backup/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False),flush=True)
if __name__=='__main__':main()
