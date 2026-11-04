"""Authenticated read-only HTTP map contract against a simulated chassis."""
import http.cookiejar
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests.web_test_support import Simulation
from car_base.navigation_data import map_resource


def main():
    with Simulation() as sim:
        opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),urllib.request.ProxyHandler({}))
        for path in ['/api/v1/navigation/status','/api/v1/navigation/pose','/api/v1/maps/current','/api/v1/maps/current/image']:
            try:urllib.request.urlopen(sim.url+path)
            except urllib.error.HTTPError as exc:assert exc.code==401
            else:raise AssertionError('Read-only map API must still require authentication')
        login=urllib.request.Request(sim.url+'/api/v1/login',json.dumps({'username':'norco','password':sim.password}).encode(),{'Content-Type':'application/json'})
        with opener.open(login) as response:assert response.status==200
        folder=sim.tmp/'navigation';folder.mkdir()
        meta,png=map_resource(2,2,.05,[0,0,0],'map',[0,0,-1,100]);(folder/('map-'+meta['version']+'.png')).write_bytes(png)
        value={'schema_version':1,'generated_mono_s':time.monotonic(),'map':meta,'pose':None,'scan':None,'checks':[]}
        (folder/'status.json').write_text(json.dumps(value))
        with opener.open(sim.url+'/api/v1/maps/current') as response:assert json.load(response)['map']['version']==meta['version']
        with opener.open(sim.url+'/api/v1/maps/current/image?version='+meta['version']) as response:assert response.read()==png
        with opener.open(sim.url+'/api/v1/navigation/status') as response:
            nav=json.load(response);assert nav['pose'] is None and not nav['execution_enabled']
        with opener.open(sim.url+'/api/v1/status') as response:
            status=json.load(response)['status'];assert status['state']=='DISABLED' and status['owner'] is None
        print(json.dumps({'passed':8,'hardware_connected':False,'authenticated_map_reads_do_not_control_chassis':True}))


if __name__=='__main__':main()
