"""Temporarily use an existing Tenda profile, test HTTP, restore management Wi-Fi."""
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parent


def run(args,timeout=25):
    p=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    return {'code':p.returncode,'stdout':p.stdout.strip(),'stderr':p.stderr.strip()}


old=run(['nmcli','-g','GENERAL.CONNECTION','device','show','wlo1'])['stdout']
old_uuid=run(['nmcli','-g','connection.uuid','connection','show',old])['stdout']
target='6818149f-abb7-419a-9dae-75765723056d'
restore_args=['nmcli','--wait','15','connection','up','uuid',old_uuid]
watch_program='import subprocess,time;time.sleep(45);subprocess.run('+repr(restore_args)+',timeout=20,capture_output=True)'
watch=subprocess.Popen([sys.executable,'-c',watch_program],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,start_new_session=True)
result={'old_connection':old,'target_profile':'Tenda_E3D560','watchdog_pid':watch.pid}
try:
    result['connect']=run(['nmcli','--wait','18','connection','up','uuid',target],timeout=23)
    result['connected_network']=run(['nmcli','-g','GENERAL.CONNECTION,IP4.ADDRESS,IP4.GATEWAY',
                                    'device','show','wlo1'])['stdout']
    if result['connect']['code']==0:
        client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        started=time.monotonic()
        with client.open('http://10.10.24.168:8080/',timeout=5) as reply:
            body=reply.read()
            result['http']={'status':reply.status,'network_panel':b'id="networkAccessForm"' in body,
                            'elapsed_ms':round((time.monotonic()-started)*1000,1)}
        result['tenda_aps']=run(['nmcli','-t','-f','IN-USE,SSID,BSSID,SIGNAL','device','wifi','list','--rescan','no'])['stdout'].splitlines()
        result['tenda_aps']=[r for r in result['tenda_aps'] if 'Tenda' in r]
except Exception as error:
    result['error']=str(error)
finally:
    current=run(['nmcli','-g','GENERAL.CONNECTION','device','show','wlo1'])['stdout']
    result['restore']=run(restore_args,timeout=20) if current!=old else {'code':0,'already_restored':True}
    result['final_connection']=run(['nmcli','-g','GENERAL.CONNECTION,IP4.ADDRESS','device','show','wlo1'])['stdout']
    if result['restore']['code']==0:
        watch.terminate();watch.wait(timeout=2)
    (ROOT/'tenda_client_test.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))
raise SystemExit(0 if result.get('http',{}).get('status')==200 and result['restore']['code']==0 else 1)
