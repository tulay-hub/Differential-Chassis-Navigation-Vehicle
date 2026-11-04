"""Authenticate and inspect deployed metadata only; never request motion."""
import argparse
import getpass
import json
from pathlib import Path
import sys

root=Path(__file__).resolve().parents[3];sys.path.insert(0,str(root))
from car_base.api_client import CarClient

parser=argparse.ArgumentParser();parser.add_argument('--base',default='http://norco.local:8080');args=parser.parse_args()
client=CarClient(args.base,timeout=4);password=getpass.getpass('Web password: ')
try:
    meta=client.login('norco',password);del password
    expected={'l':(.03,.12),'m':(.13,.4),'h':(.25,.7)}
    assert meta['max_point_distance_m']==5 and meta['manual_sequence_supported'] is True
    for key,(linear,angular) in expected.items():
        assert meta['presets'][key]['linear_mps']==linear and meta['presets'][key]['angular_radps']==angular
    assert meta['point_timeout_s']==3600 and meta['command_timeout_s']==.3
    state=client.status()['status'];cloud=client.request('/api/v1/navigation/pointcloud')
    assert state['state']=='DISABLED' and state['owner'] is None and all(abs(v)<.1 for v in state['physical_target_rpm'])
    assert not cloud['available'] or (cloud.get('sources')==['/scan_merged'] and cloud.get('kind')=='laser_scan_2d')
    result={'authenticated':True,'base_url':args.base,'max_point_distance_m':meta['max_point_distance_m'],
            'manual_sequence_supported':meta['manual_sequence_supported'],'point_timeout_s':meta['point_timeout_s'],
            'command_timeout_s':meta['command_timeout_s'],'presets':meta['presets'],
            'scan':{'available':cloud['available'],'sources':cloud.get('sources'),'age_s':cloud.get('age_s')},
            'base':{k:state.get(k) for k in ['state','owner','physical_target_rpm','process_id']},
            'motion_commands_sent':False}
    (Path(__file__).resolve().parent/'live_verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False))
finally:
    client.close()
