import json,socket,subprocess,time,urllib.request
from pathlib import Path
folder=Path(__file__).resolve().parent
assert (folder/'applied.json').is_file(),'No confirmed application record'
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def probe():
 row={}
 try:row['addresses']=sorted(set(r[4][0] for r in socket.getaddrinfo('norco.local',8080,socket.AF_INET,socket.SOCK_STREAM)))
 except OSError as error:row['resolution_error']=str(error)
 start=time.monotonic()
 try:
  with opener.open('http://norco.local:8080/',timeout=3) as response:row['http']=response.status
 except Exception as error:row['http_error']=str(error)
 row['elapsed_ms']=round((time.monotonic()-start)*1000,1)
 row['ok']=row.get('addresses')==['10.10.24.203'] and row.get('http')==200
 return row
warmup=[];deadline=time.monotonic()+20
while True:
 row=probe();warmup.append(row);print(json.dumps({'warmup':row}),flush=True)
 if row['ok'] or time.monotonic()>deadline:break
 time.sleep(1)
rows=[]
for index in range(8):
 row=probe();rows.append(row);print(json.dumps({'sample':index+1,**row}),flush=True)
 if index<7:time.sleep(1)
r=subprocess.run(['ssh','-S','none','-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=5','norco@norco.local','hostname'],capture_output=True,text=True,timeout=12)
result={'ok':all(r['ok'] for r in rows) and r.returncode==0 and r.stdout.strip()=='norco','warmup':warmup,'samples':rows,'ssh_returncode':r.returncode,'ssh_hostname':r.stdout.strip(),'ssh_error':r.stderr.strip()}
(folder/'verified.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps({'ok':result['ok'],'http_successes':sum(row['ok'] for row in rows),'ssh_returncode':r.returncode},ensure_ascii=False))
