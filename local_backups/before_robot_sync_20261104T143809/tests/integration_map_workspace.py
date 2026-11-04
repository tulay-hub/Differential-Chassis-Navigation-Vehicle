"""Map workspace end-to-end contract against simulated hardware only."""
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
        def request(path,body=None,token=True,expected=200):
            if body is not None:
                body=dict(body)
                if token:body['csrf']=csrf
            req=urllib.request.Request(sim.url+path,None if body is None else json.dumps(body).encode(),{} if body is None else {'Content-Type':'application/json'})
            try:
                with opener.open(req) as response:
                    assert response.status==expected
                    return response.read() if response.headers.get_content_type()!='application/json' else json.load(response)
            except urllib.error.HTTPError as error:
                assert error.code==expected,(path,error.code,error.read());return None
        csrf=''
        request('/api/v1/maps',expected=401)
        login=request('/api/v1/login',{'username':'norco','password':sim.password},token=False);csrf=login['csrf']
        cache=sim.tmp/'navigation';cache.mkdir()
        meta,png=map_resource(40,40,.1,[-1,-1,0],'map',[0]*1600)
        (cache/('map-'+meta['version']+'.png')).write_bytes(png)
        (cache/'status.json').write_text(json.dumps({'schema_version':1,'generated_mono_s':time.monotonic(),'map':meta,'checks':[],'pose':None,'scan':None,'mapping':{'running':True}}))
        (cache/'cloud.json').write_text(json.dumps({'generated_mono_s':time.monotonic(),'age_s':.01,'points':[[1,2,3]],'frame_id':'base_footprint'}))
        request('/api/v1/maps',{'name':'A','source_version':meta['version']},token=False,expected=403)
        first=request('/api/v1/maps',{'name':'工厂A','source_version':meta['version'],'request_id':'workspace_test_01'})['map'];identity=first['id']
        assert first['files']['directory']==str(sim.tmp/'map_files') and first['files']['available']
        assert Path(first['files']['pgm']).read_bytes().startswith(b'P5\n40 40\n255\n')
        assert Path(first['files']['png']).read_bytes()==png
        same=request('/api/v1/maps',{'name':'工厂A','source_version':meta['version'],'request_id':'workspace_test_01'})['map'];assert same['id']==identity
        assert len(request('/api/v1/maps')['maps'])==1
        assert request('/api/v1/maps/'+identity+'/image')==png
        point=request('/api/v1/waypoints',{'map_id':identity,'map_revision':1,'name':'工位A','x_m':.5,'y_m':.5,'yaw_rad':None})['waypoint']
        request('/api/v1/tasks',{'map_id':identity,'map_revision':1,'name':'巡检','waypoint_ids':[point['id']],'loops':2})
        tasks=request('/api/v1/maps/'+identity+'/tasks')['tasks'];assert not tasks[0]['needs_review'] and not tasks[0]['execution_enabled']
        edited=request('/api/v1/maps/'+identity+'/edits',{'expected_revision':1,'strokes':[{'x_m':0,'y_m':0,'radius_m':.2,'kind':'occupied'}]})['map'];assert edited['revision']==2
        assert edited['files']['available'] and edited['files']['yaml']!=first['files']['yaml']
        assert Path(first['files']['png']).read_bytes()==png
        assert request('/api/v1/maps/'+identity+'/image?revision=1')==png
        request('/api/v1/maps/'+identity+'/edits',{'expected_revision':1,'strokes':[{'x_m':0,'y_m':0,'radius_m':.2,'kind':'free'}]},expected=409)
        assert request('/api/v1/maps/'+identity+'/tasks')['tasks'][0]['needs_review']
        strokes=[{'x_m':0.123456789,'y_m':0.123456789,'radius_m':.123456789,'kind':'free'} for _ in range(100)]
        assert len(json.dumps({'expected_revision':2,'strokes':strokes}).encode())>8192
        assert request('/api/v1/maps/'+identity+'/edits',{'expected_revision':2,'strokes':strokes})['map']['revision']==3
        assert request('/api/v1/maps/'+identity+'/export').startswith(b'PK')
        assert request('/api/v1/navigation/pointcloud')['points']==[[1,2,3]]
        assert request('/api/v1/mapping/status')['running']
        status=request('/api/v1/status')['status'];assert status['owner'] is None and status['state']=='DISABLED'
        print(json.dumps({'passed':19,'hardware_connected':False,'map_writes_do_not_control_chassis':True}))


if __name__=='__main__':main()
