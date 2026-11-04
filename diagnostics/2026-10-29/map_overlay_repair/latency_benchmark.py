"""Concurrent read-only HTTP benchmark; no daemon, serial port or motion commands."""
import concurrent.futures
import http.client
import json
from pathlib import Path
import statistics
import sys
import tempfile
import threading
import time

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from car_base.model import load_config
from car_base.web_server import WebApp,Server,password_record

def main():
    with tempfile.TemporaryDirectory() as folder:
        app=WebApp(load_config(ROOT/'config/base_controller.json'),password_record('simulation-only'),
            navigation_cache=Path(folder)/'nav',map_store=Path(folder)/'maps',map_export_dir=Path(folder)/'files')
        class Gateway:
            def call(self,*args):return {'readiness':{'can_send_goal':False,'reasons':['isolated test']}}
        app.gateway=Gateway()
        identity,_=app.login('norco','simulation-only','127.0.0.1')
        server=Server(('127.0.0.1',0),app)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def request(barrier):
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)
            barrier.wait();start=time.perf_counter()
            try:
                conn.request('GET','/api/v1/navigation/status?scan_points=0',headers={'Cookie':'car_session='+identity})
                response=conn.getresponse();data=response.read()
                return {'ms':(time.perf_counter()-start)*1000,'status':response.status,'bytes':len(data)}
            finally:conn.close()
        try:
            rows=[]
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                for _ in range(3):
                    barrier=threading.Barrier(12)
                    futures=[pool.submit(request,barrier) for _ in range(12)]
                    rows.extend(f.result() for f in futures)
            times=sorted(r['ms'] for r in rows)
            result={'concurrency':12,'requests':len(rows),'median_ms':round(statistics.median(times),2),
                    'p95_ms':round(times[int(len(times)*.95)-1],2),'max_ms':round(max(times),2),
                    'all_http_200':all(r['status']==200 for r in rows),'real_motion_commands_sent':False}
            print(json.dumps(result,indent=2))
        finally:
            app.stopped.set();server.shutdown();server.server_close();thread.join(timeout=2)

if __name__=='__main__':main()
