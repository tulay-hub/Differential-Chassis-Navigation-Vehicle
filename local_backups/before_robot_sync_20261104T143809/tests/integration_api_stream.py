"""SSE throughput and command watchdog acceptance using simulated wheels only."""
import http.client
import http.cookiejar
import json
import time
from pathlib import Path
from web_test_support import Simulation
from car_base.api_client import CarClient
from car_base.ipc import Client
from integration_base_ipc import wait_idle


def cookie(client):
    handler=next(h for h in client.http.handlers if isinstance(h,__import__('urllib.request',fromlist=['HTTPCookieProcessor']).HTTPCookieProcessor))
    return '; '.join(item.name+'='+item.value for item in handler.cookiejar)


def stream(client):
    from urllib.parse import urlsplit
    url=urlsplit(client.url);connection=http.client.HTTPConnection(url.hostname,url.port,timeout=3)
    connection.request('GET','/api/v1/events',headers={'Cookie':cookie(client)})
    response=connection.getresponse();assert response.status==200
    return connection,response


def event(response):
    while True:
        line=response.readline()
        if not line:raise AssertionError('stream ended')
        if line.startswith(b'data: '):return json.loads(line[6:]),len(line)+len(b'event: status\n\n')


with Simulation() as sim,Client(sim.cfg['socket']) as observer:
    client=CarClient(sim.url);client.login('norco',sim.password)
    count=30;http_bytes=0
    for _ in range(count):
        value=client.status();http_bytes+=len(json.dumps(value,ensure_ascii=False).encode());time.sleep(.1)
    connection,response=stream(client);start=time.monotonic();stream_bytes=0
    for _ in range(count):
        value,size=event(response);stream_bytes+=size
        assert value['status']['state']=='DISABLED'
    duration=time.monotonic()-start
    grant=client.acquire();assert 'lease' in grant
    client.command('forward',.02,.08,.12,.4)
    # Read-only event traffic must not keep this single command moving.
    for _ in range(12):event(response)
    wait_idle(observer)
    assert observer.call('status')['state']=='DISABLED'
    assert observer.call('status')['owner'] is None
    client.release();response.close();connection.close();client.close()
    result={'simulation_only':True,'samples':count,'sse_hz':round((count-1)/duration,2),
      'http_snapshot_payload_bytes':http_bytes,'sse_event_payload_bytes':stream_bytes,
      'payload_reduction_percent':round(100*(1-stream_bytes/http_bytes),1),
      'requests_for_30_samples':{'polling':30,'sse':1},'sse_does_not_renew_motion':True}
    output=Path(__file__).resolve().parents[1]/'diagnostics/2026-10-22/engineering_review/stream_benchmark.json'
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
