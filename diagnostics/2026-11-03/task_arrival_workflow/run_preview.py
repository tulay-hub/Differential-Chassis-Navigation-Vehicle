"""Local simulated UI review. No robot gateway or physical bus is used."""
from pathlib import Path
import sys,json,time,shutil
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'))
from web_test_support import Simulation
from car_base.map_store import MapStore
from car_base.navigation_data import map_resource
sim=Simulation(18785)
store=MapStore(sim.tmp/'maps',sim.tmp/'map_files');grid=[0]*(80*60)
for y in range(60):
 for x in range(80):
  if x in (0,79) or y in (0,59):grid[y*80+x]=100
meta,png=map_resource(80,60,.05,[0,0,0],'map',grid);m=store.save_snapshot('本地仿真地图',meta,png)
ids=[store.save_waypoint({'map_id':m['id'],'map_revision':1,'name':name,'x_m':x,'y_m':y,'yaw_rad':0.})['id'] for name,x,y in [('工作台 A',.6,.5),('工作台 B',1.6,1.)]]
store.save_task({'map_id':m['id'],'map_revision':1,'name':'仿真巡检任务','waypoint_ids':ids,'steps':[{'waypoint_id':ids[0],'wait_s':5},{'waypoint_id':ids[1],'require_continue':True}]})
now=time.time();identity='job-'+'d'*32
job={'job_id':identity,'kind':'navigate','task_name':'仿真巡检任务','map_name':m['name'],'map_id':m['id'],'map_revision':1,'created_at':now-90,'started_at':now-85,'finished_at':now-10,'state':'CANCELED','lap':1,'point_index':2,'point_count':2,'target_name':'工作台 B','reason':'仿真示例：等待人工继续时网页监督超时','stop_context':{'code':'SUPERVISION_TIMEOUT','base':{'state':'DISABLED','reason':'零速停止'}}}
events=[{'event_id':i+1,'at_s':now-80+i*10,'state':state,'point_index':1 if i<4 else 2,'target_name':'工作台 A' if i<4 else '工作台 B','reason':reason} for i,(state,reason) in enumerate([('GOAL_PENDING','提交第一个目标'),('EXECUTING','正在导航'),('ARRIVED','已到达工作台 A'),('WAITING_TIME','停留5秒'),('ARRIVED','已到达工作台 B'),('WAITING_OPERATOR','等待人工继续'),('CANCELED',job['reason'])])]
status={'available':True,'mode':'IDLE','active_map':{'map_id':m['id'],'map_revision':1},'active_job':None,'operation_job':None,'managed_processes':{},'localization':{'initialized':True,'covariance_ok':True,'stable':True,'operator_confirmed':True,'scan_alignment':{'passes':True,'ratio':.96}},'readiness':{'inputs_ready':True,'map_loaded':True,'localization_initialized':True,'localization_converged':True,'navigation_nodes_active':False,'can_send_goal':False,'reasons':['本地仿真：不启动真实导航']}}
static=sim.tmp/'static';shutil.copytree(ROOT/'web',static);index=static/'index.html';index.write_text(index.read_text().replace('<main>','<main><div class="preview-banner"><b>本地仿真预览：地图、任务、日志和数值均为示例，不连接实车。</b></div>',1))
entry=sim.tmp/'preview_web.py';entry.write_text("import sys\nsys.path.insert(0,"+repr(str(ROOT))+ ")\nimport car_base.web_server as ws\nws.STATIC=__import__('pathlib').Path("+repr(str(static))+")\nSTATUS="+repr(status)+"\nJOB="+repr(job)+"\nEVENTS="+repr(events)+"\n"+'''
class PreviewGateway:
 def __init__(self,*a,**kw):pass
 def call(self,op,value=None):
  if op=='status':return STATUS
  if op=='activity':return {'active_job':None,'operation_job':None,'unresolved':False}
  if op=='run_history':return {'runs':[JOB],'next_cursor':None}
  if op=='run_detail':return {'job':JOB,'events':EVENTS,'events_truncated':False}
  if op=='navigation_log':return {'available':True,'source':'navigation.log · 仿真示例','text':'[仿真][INFO] 目标1到达，停留5秒\\n[仿真][INFO] 目标2到达，等待人工继续\\n[仿真][ERROR] 等待期间网页监督超时，已关闭运动授权','truncated':False}
  if op=='manual_control':return {'accepted':True}
  return {'state':'REJECTED','reason':'本地预览不启动导航任务'}
ws.GatewayClient=PreviewGateway
ws.main()
''')
sim.web_entrypoint=entry
with sim:
 print(json.dumps({'url':sim.url,'username':'norco','password':sim.password,'simulated_only':True}),flush=True)
 try:
  while True:time.sleep(1)
 except KeyboardInterrupt:pass
