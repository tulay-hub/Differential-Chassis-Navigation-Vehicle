"""Read-only authenticated verification; password is entered transiently, never saved."""
import getpass
import hashlib
import http.cookiejar
import json
from pathlib import Path
import urllib.request

folder=Path(__file__).resolve().parent
base='http://norco.local:8080'
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
password=getpass.getpass('Web password: ')
req=urllib.request.Request(base+'/api/v1/login',json.dumps({'username':'norco','password':password}).encode(),{'Content-Type':'application/json'})
with opener.open(req,timeout=5) as response:session=json.load(response)
del password
try:
    values={}
    for path in ['/api/v1/navigation/status','/api/v1/navigation/pose','/api/v1/maps/current']:
        with opener.open(base+path,timeout=5) as response:values[path]=json.load(response)
    nav=values['/api/v1/navigation/status'];assert nav['data_ready'] and nav['pose'] and nav['scan']
    assert not nav['execution_enabled']
    with opener.open(base+'/api/v1/maps/current/image?version='+nav['map']['version'],timeout=5) as response:
        image=response.read();assert image.startswith(b'\x89PNG')
    (folder/'live_map.png').write_bytes(image)
    with opener.open(base+'/api/v1/status',timeout=5) as response:status=json.load(response)['status']
    assert status['state']=='DISABLED' and status['owner'] is None
    result={'navigation':nav,'pose_endpoint':values['/api/v1/navigation/pose'],
            'map_endpoint':values['/api/v1/maps/current'],'base':{k:status[k] for k in ['state','owner','physical_target_rpm']},
            'map_png_bytes':len(image),'read_only':True}
    (folder/'live_api.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'data_ready':nav['data_ready'],'pose':nav['pose'],'map':nav['map'],'scan_points':len(nav['scan']['points']),'base':result['base']},ensure_ascii=False,indent=2))
finally:
    req=urllib.request.Request(base+'/api/v1/logout',json.dumps({'csrf':session['csrf']}).encode(),{'Content-Type':'application/json'})
    with opener.open(req,timeout=5):pass
