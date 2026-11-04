"""Bound reconnect payloads without losing trajectory or changing control state."""
from collections import deque
import http.client,json,threading,time,unittest
from pathlib import Path
from car_base.web_server import WebApp,Server,password_record
from car_base.model import load_config
ROOT=Path(__file__).resolve().parents[1]
class StatusPagingTests(unittest.TestCase):
 def setUp(self):
  self.app=WebApp(load_config(ROOT/'config/base_controller.json'),password_record('simulation-only'))
  self.app.latest={'state':'DISABLED','owner':None,'feedback_age_s':.01,'odometry':{'x_m':0.,'y_m':0.,'yaw_rad':0.}}
  self.app.updated=time.monotonic();self.app.sequence=3000
  self.app.trail=deque(([i,i*.001,i*.002,0.] for i in range(1,3001)),maxlen=3000)
  identity,_=self.app.login('norco','simulation-only','127.0.0.1');self.cookie='car_session='+identity
  self.server=Server(('127.0.0.1',0),self.app);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.cleanup)
 def cleanup(self):
  self.app.stopped.set();self.server.shutdown();self.server.server_close();self.thread.join(timeout=2)
 def connection(self,path):
  c=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2);c.request('GET',path,headers={'Cookie':self.cookie});return c,c.getresponse()
 def test_first_snapshot_small_and_all_pages_lossless(self):
  sequence=0;seen=[]
  while True:
   c,r=self.connection('/api/status?since='+str(sequence)+'&trail_limit=128');body=r.read();self.assertEqual(r.status,200);value=json.loads(body);c.close()
   self.assertLess(len(body),16000);self.assertLessEqual(len(value['trail']),128);self.assertEqual(value['status']['state'],'DISABLED');seen.extend(p[0] for p in value['trail']);sequence=value['sequence']
   if not value['trail_more']:break
  self.assertEqual(seen,list(range(1,3001)));self.assertEqual(sequence,3000);self.assertIsNone(self.app.lease)
 def test_old_clients_keep_full_snapshot(self):
  c,r=self.connection('/api/status?since=0');value=json.loads(r.read());c.close();self.assertEqual(len(value['trail']),3000);self.assertEqual(value['sequence'],3000)
 def test_stale_cursor_resets_once_then_continues(self):
  self.app.trail=deque(([i,0.,0.,0.] for i in range(1001,4001)),maxlen=3000);self.app.sequence=4000
  a=self.app.status('unused',5,128);b=self.app.status('unused',a['sequence'],128)
  self.assertTrue(a['trail_reset']);self.assertFalse(b['trail_reset']);self.assertEqual(a['trail'][-1][0]+1,b['trail'][0][0])
 def test_sse_pages_acknowledge_only_transmitted_points(self):
  c,r=self.connection('/api/v1/events?since=0&trail_limit=128');pages=[]
  while len(pages)<3:
   line=r.readline()
   if line.startswith(b'data: '):pages.append(json.loads(line[6:]))
  r.close();c.close();self.assertEqual([p['sequence'] for p in pages],[128,256,384]);self.assertTrue(all(len(p['trail'])==128 for p in pages));self.assertTrue(all('sent_at_ms' in p for p in pages))
 def test_invalid_limits_rejected_before_streaming(self):
  for endpoint in ['/api/status','/api/v1/events']:
   for limit in ['0','-1','257','nan']:
    c,r=self.connection(endpoint+'?trail_limit='+limit);r.read();self.assertEqual(r.status,400);c.close()
if __name__=='__main__':unittest.main()
