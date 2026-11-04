#!/usr/bin/env python3
"""Save an operator-owned live map, then validate AMCL without moving the car."""
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import time
import uuid

from car_base.h7_gateway_client import GatewayClient
from car_base.ipc import Client
from car_base.map_store import MapStore, MapWorkspaceAPI, MapConflict, read_gray_png
from car_base.navigation_data import NavigationCache
from h7_web_gateway.h7_gateway_core import require_free

root=Path(os.environ['H7_PLATFORM_ROOT'])
folder=root/'validation/cartographer_migration_20261103'
gateway=GatewayClient(timeout=4)
cache=NavigationCache('/run/norco-navigation-view')
store=MapStore(Path(os.environ['H7_CAR_ROOT'])/'data/map_workspace',root/'data/maps')
api=MapWorkspaceAPI(store,cache)
events=[]
report={'scenario':'Save the current operator mapping session and initialize AMCL',
        'motion_goals_sent':False,'events':events,'saved_map_retained':True,'passed':False}


def operation(name,value=None):
    job=gateway.call(name,{**(value or {}),'request_id':'carto_final_'+uuid.uuid4().hex})
    end=time.monotonic()+65
    while job['state'] not in ('SUCCEEDED','FAILED','REJECTED','ABORTED','CANCELED'):
        assert time.monotonic()<end,name+' timed out'
        time.sleep(.25)
        job=gateway.call('job',{'job_id':job['job_id']})
    events.append({'operation':name,'job':job})
    print('RESULT',name,json.dumps(job,ensure_ascii=False),flush=True)
    assert job['state']=='SUCCEEDED',str(job)


def parked():
    with Client('/tmp/norco_car_base.sock') as client:state=client.call('status')
    assert state['state']=='DISABLED' and state['owner'] is None
    assert state['feedback_age_s']<=.3 and all(abs(v)<=.2 for v in state['physical_feedback_rpm'])
    return state['odometry']


def same_position():
    current=parked()
    assert math.hypot(current['x_m']-before['x_m'],current['y_m']-before['y_m'])<.01
    angle=current['yaw_rad']-before['yaw_rad']
    assert abs(math.atan2(math.sin(angle),math.cos(angle)))<.02


before=parked()
status=gateway.call('status')
assert status['managed_processes']['mapping'] and not status.get('active_job') and not status.get('operation_job')
maps_before={m['id']:m['revision'] for m in store.list()}
try:
    # Preserve the earlier complete lifecycle evidence, including its rejected
    # initial pose on an immature map, instead of rewriting that result.
    previous=json.loads((folder/'attempt5_early_map_live_acceptance.json').read_text())
    report['prior_lifecycle_events']=[e for e in previous['events']
                                    if e['operation']!='initial_pose' and e['job']['state']=='SUCCEEDED']
    end=time.monotonic()+55
    while True:
        view=cache.snapshot()
        assert view.get('mapping',{}).get('engine')=='cartographer'
        ready=False
        if view.get('data_ready') and view.get('map') and view.get('pose'):
            _,_,pixels=read_gray_png(cache.image(view['map']['version']))
            try:
                require_free(view['map'],pixels,view['pose'])
                ready=True
            except ValueError:pass
        if ready:break
        assert time.monotonic()<end,'Current map still lacks a known free robot position'
        time.sleep(.25)
    pose={k:view['pose'][k] for k in ['x_m','y_m','yaw_rad']}
    report['mapping_pose']=pose
    report['known_free_cells']=sum(value>=206 for value in pixels)
    name='cartographer_'+datetime.now().strftime('%Y%m%d_%H%M%S')
    saved=None
    for _ in range(8):
        view=cache.snapshot()
        try:
            code,result=api.write('/api/v1/maps',{'name':name,'source_version':view['map']['version'],
                                                'request_id':'carto_save_'+uuid.uuid4().hex})
            assert code==200
            saved=result['map']
            break
        except MapConflict as error:
            if '地图已更新' not in str(error):raise
    assert saved,'Could not save the current map'
    report['saved_map']=saved
    image_hash=hashlib.sha256(store.image(saved['id'],saved['revision'])).hexdigest()
    print('SAVED_CURRENT_MAP',saved['name'],saved['id'],flush=True)
    same_position()
    operation('mapping_stop')
    identity={'map_id':saved['id'],'map_revision':saved['revision']}
    operation('localization_start',identity)
    same_position()
    operation('initial_pose',{**identity,'pose':pose,'std':{'x_m':.25,'y_m':.25,'yaw_rad':.2}})
    end=time.monotonic()+20
    while True:
        state=gateway.call('status')
        if state['localization']['initialized'] and state['readiness']['map_loaded']:break
        assert time.monotonic()<end,'AMCL did not initialize'
        time.sleep(.25)
    same_position()
    report['localization']=state['localization']
    report['original_maps_preserved']=all(store.get(m)['revision']==r for m,r in maps_before.items())
    report['saved_map_unchanged']=hashlib.sha256(store.image(saved['id'],saved['revision'])).hexdigest()==image_hash
    assert report['original_maps_preserved'] and report['saved_map_unchanged']
    assert not state['managed_processes']['mapping'] and state['managed_processes']['localization']
    assert not state['managed_processes']['navigation'] and not state['localization']['operator_confirmed']
    report['passed']=True
finally:
    report['after']=gateway.call('status')
    (folder/'live_acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('CURRENT_MAP_ACCEPTANCE',json.dumps({'passed':report['passed'],
          'mode':report['after']['mode'],'saved_map':report.get('saved_map',{}).get('name')},ensure_ascii=False),flush=True)
