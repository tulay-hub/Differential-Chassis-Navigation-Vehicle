"""Browser fixture: simulated encoder daemon plus synthetic read-only map and scan."""
import json
from contextlib import ExitStack
import math
from pathlib import Path
import sys
import signal
import threading
import time

folder=Path(__file__).resolve().parent;root=folder.parents[2];sys.path.insert(0,str(root/'tests'));sys.path.insert(0,str(root))
from web_test_support import Simulation
from car_base.map_store import MapStore
from car_base.navigation_data import map_resource
from car_base.ipc import Client

fixture=Simulation(0)
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
fixture.web_entrypoint=folder/'preview_web.py'
with ExitStack() as cleanup:
    cleanup.callback(fixture.__exit__,None,None,None)
    sim=fixture.__enter__()
    store=MapStore(sim.tmp/'maps',export_directory=sim.tmp/'map_files')
    cells=[0]*8000
    for y in range(80):
        for x in range(100):
            if x in (0,99) or y in (0,79) or (60<=x<=63 and 32<=y<=47):cells[y*100+x]=100
    old,png=map_resource(100,80,.1,[-5.,-4.,0.],'map',cells);saved=store.save_snapshot('旧车间图（模拟）',old,png)
    points=[store.save_waypoint({'map_id':saved['id'],'map_revision':1,'name':name,'x_m':x,'y_m':y,'yaw_rad':yaw}) for name,x,y,yaw in [('位置点（无朝向）',.8,.8,None),('工位 A（90°）',.8,-.8,math.pi/2)]]
    store.save_task({'map_id':saved['id'],'map_revision':1,'name':'巡检路线（模拟）','waypoint_ids':[p['id'] for p in points],'loops':1})
    task=store.save_task({'map_id':saved['id'],'map_revision':1,'name':'可恢复任务（模拟）','waypoint_ids':[points[0]['id']]});store.archive_task(saved['id'],task)
    deleted=store.save_snapshot('回收站地图（模拟）',old,png);store.archive_map(deleted['id'],1)
    current,current_png=map_resource(80,80,.1,[-4.,-4.,0.],'map',[0]*6400)
    current.update(source_reference='a'*64,source_topic='/cartographer/map')
    cache=sim.tmp/'navigation';cache.mkdir(exist_ok=True);(cache/('map-'+current['version']+'.png')).write_bytes(current_png)
    stopped=threading.Event();cloud_points=[[1.6*math.cos(i*math.pi/90),1.2*math.sin(i*math.pi/90),0.] for i in range(180)]
    def atomic(name,value):
        path=cache/name;temporary=path.with_suffix('.new');temporary.write_text(json.dumps(value));temporary.replace(path)
    def produce():
        while not stopped.is_set():
            try:
                with Client(sim.cfg['socket']) as client:base=client.call('status')
                pose=base['odometry'];now=time.monotonic();x,y,yaw=pose['x_m']+2.,pose['y_m']+1.,pose['yaw_rad'];c,s=math.cos(yaw),math.sin(yaw)
                rows=[{'id':key,'label':key,'ok':True,**({'age_s':.01} if key!='map' else {})} for key in ['odom','odom_tf','localization','map','scan']]
                value={'schema_version':1,'generated_mono_s':now,'odom_source':'raw_encoder','map':current,
                    'pose':{'x_m':x,'y_m':y,'yaw_rad':yaw,'frame_id':'map','age_s':.01},'scan':{'points':[[x+c*a-s*b,y+s*a+c*b] for a,b,_ in cloud_points],'frame_id':'map','age_s':.01},
                    'checks':rows,'inputs':{key:{'ok':True,'age_s':.01} for key in ['odom','odom_tf','scan']},'mapping':{'running':True,'engine':'cartographer'},
                    'map_source':{'topic':'/cartographer/map','reference':'a'*64},'publishers':{'/odom':[{'node':'raw_encoder_odom'}]},'nodes':[]}
                atomic('status.json',value);atomic('cloud.json',{'generated_mono_s':now,'age_s':.01,'frame_id':'base_footprint','points':cloud_points,'sources':['/scan_merged'],'kind':'laser_scan_2d','beam_count':180})
            except Exception:pass
            stopped.wait(.1)
    worker=threading.Thread(target=produce,daemon=True);worker.start()
    print(json.dumps({'url':sim.url,'map_id':saved['id'],'folder':str(sim.tmp),'simulation_only':True}),flush=True)
    try:
        while True:time.sleep(1)
    except KeyboardInterrupt:pass
    finally:stopped.set();worker.join(timeout=2)
