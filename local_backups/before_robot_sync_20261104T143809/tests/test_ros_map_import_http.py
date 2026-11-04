import http.cookiejar
import json
from pathlib import Path
import urllib.error
import urllib.request
import unittest

from web_test_support import Simulation

class RosMapImportHttpTests(unittest.TestCase):
    def test_authenticated_import_does_not_move_chassis_or_change_sources(self):
        with Simulation() as sim:
            opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),urllib.request.ProxyHandler({}))
            def call(path,body=None):
                request=urllib.request.Request(sim.url+path,None if body is None else json.dumps(body).encode(),
                                               {} if body is None else {'Content-Type':'application/json'})
                try:
                    with opener.open(request,timeout=3) as response:return response.status,json.load(response)
                except urllib.error.HTTPError as response:return response.code,json.load(response)
            self.assertEqual(call('/api/v1/maps/importable')[0],401)
            status,login=call('/api/login',{'username':'norco','password':sim.password});self.assertEqual(status,200)
            folder=sim.tmp/'map_files';folder.mkdir(exist_ok=True)
            (folder/'demo.yaml').write_text('image: demo.pgm\nresolution: 0.05\norigin: [0, 0, 0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n')
            pgm=b'P5\n2 2\n255\n'+bytes([255,200,140,0]);(folder/'demo.pgm').write_bytes(pgm)
            self.assertEqual(call('/api/v1/maps/importable')[1]['maps'],['demo.yaml'])
            self.assertEqual(call('/api/v1/maps/import',{'filename':'demo.yaml','request_id':'import_http_1','csrf':'bad'})[0],403)
            status,result=call('/api/v1/maps/import',{'filename':'demo.yaml','request_id':'import_http_1','csrf':login['csrf']})
            self.assertEqual(status,200);self.assertTrue(result['map']['files']['available']);self.assertEqual((folder/'demo.pgm').read_bytes(),pgm)
            self.assertEqual(call('/api/v1/status')[1]['status']['state'],'DISABLED')

if __name__=='__main__':unittest.main()
