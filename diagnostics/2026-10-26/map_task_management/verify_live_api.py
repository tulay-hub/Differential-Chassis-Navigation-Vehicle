"""Authenticated GET verification of deployed map workspace; never sends motion."""
import argparse
import getpass
import http.cookiejar
import json
from pathlib import Path
import time
import urllib.request

parser=argparse.ArgumentParser();parser.add_argument('--base',default='http://norco.local:8080');parser.add_argument('--output',type=Path);args=parser.parse_args()
base=args.base.rstrip('/');folder=Path(__file__).resolve().parent
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def get(path):
    with opener.open(base+path,timeout=5) as response:return json.load(response)
def post(path,value):
    request=urllib.request.Request(base+path,json.dumps(value).encode(),{'Content-Type':'application/json'})
    with opener.open(request,timeout=5) as response:return json.load(response)
password=getpass.getpass('Web password: ')
session=post('/api/v1/login',{'username':'norco','password':password});del password
try:
    catalog=get('/api/v1/maps');cloud=get('/api/v1/navigation/pointcloud');mapping=get('/api/v1/mapping/status')
    document=get('/api/v1/openapi.json');expected=['/api/v1/maps','/api/v1/maps/{map_id}/edits','/api/v1/navigation/pointcloud','/api/v1/waypoints','/api/v1/tasks']
    assert all(path in document['paths'] for path in expected)
    assert isinstance(catalog['maps'],list)
    assert cloud['available'] or (cloud['points']==[] and cloud['reason'])
    samples=[]
    for _ in range(12):
        nav=get('/api/v1/navigation/status');assert nav['available'] and nav['execution_enabled'] is False
        samples.append({'bridge_age_s':nav['bridge_age_s'],'data_ready':nav['data_ready'],'map_received':bool(nav['map']),'pose_received':bool(nav['pose'])})
        time.sleep(.2)
    state=get('/api/v1/status')['status'];assert state['state']=='DISABLED' and state['owner'] is None
    assert all(abs(value)<.1 for value in state['physical_target_rpm'])
    result={'authenticated_api_verified':True,'base_url':base,'catalog_count':len(catalog['maps']),
            'mapping':mapping,'pointcloud':{key:value for key,value in cloud.items() if key!='points'},
            'documented_paths_verified':expected,'status_samples':samples,
            'base':{key:state.get(key) for key in ['state','owner','physical_target_rpm','process_id']},
            'map_writes_sent':False,'motion_commands_sent':False}
    (args.output or folder/'live_api.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'authenticated_api_verified':True,'catalog_count':result['catalog_count'],
                      'map_received':bool(nav['map']),'cloud_available':cloud['available'],'bridge_samples':len(samples),
                      'base':result['base'],'motion_commands_sent':False},ensure_ascii=False))
finally:post('/api/v1/logout',{'csrf':session['csrf']})
