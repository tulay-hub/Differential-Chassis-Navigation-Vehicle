#!/usr/bin/env python3
"""Parked operator-approved mapping lifecycle test. Never sends a motion goal."""
import hashlib
import json
import math
import os
from pathlib import Path
import time
import uuid

from car_base.h7_gateway_client import GatewayClient
from car_base.ipc import Client
from car_base.map_store import MapStore, MapWorkspaceAPI, MapConflict, read_gray_png
from car_base.navigation_data import NavigationCache
from h7_web_gateway.h7_gateway_core import require_free

root = Path(os.environ['H7_PLATFORM_ROOT'])
folder = root/'validation/cartographer_migration_20261103'
assert (folder/'pipeline_exit_code').read_text().strip() == '0', 'Isolated mapping test must pass first'
gateway = GatewayClient(timeout=4)
cache = NavigationCache('/run/norco-navigation-view')
car = Path(os.environ['H7_CAR_ROOT'])
store = MapStore(car/'data/map_workspace', root/'data/maps')
api = MapWorkspaceAPI(store, cache)
events = []
owned = False
saved = None
passed = False


def operation(name, value=None):
    request = {**(value or {}), 'request_id': 'carto_live_'+uuid.uuid4().hex}
    job = gateway.call(name, request)
    print('START', name, job.get('job_id'), flush=True)
    end = time.monotonic()+65
    while job.get('state') not in ('SUCCEEDED', 'FAILED', 'REJECTED', 'ABORTED', 'CANCELED'):
        assert time.monotonic()<end, name+' timeout'
        time.sleep(.25)
        job = gateway.call('job', {'job_id': job['job_id']})
    events.append({'operation': name, 'job': job})
    print('RESULT', name, json.dumps(job, ensure_ascii=False), flush=True)
    assert job['state']=='SUCCEEDED', str(job)
    return job


def parked():
    with Client('/tmp/norco_car_base.sock') as client:
        state = client.call('status')
    assert state['state']=='DISABLED' and state['owner'] is None
    assert state['feedback_age_s']<=.3 and all(abs(v)<=.2 for v in state['physical_feedback_rpm'])
    return state


def still_in_place():
    state = parked()
    a, b = base_before['odometry'], state['odometry']
    assert math.hypot(a['x_m']-b['x_m'], a['y_m']-b['y_m'])<.01, 'Car moved during static check'
    delta = a['yaw_rad']-b['yaw_rad']
    assert abs(math.atan2(math.sin(delta), math.cos(delta)))<.02, 'Car rotated during static check'


def publisher_identity():
    view = cache.snapshot()
    publishers = view.get('publishers', {}).get('/map', [])
    assert len(publishers)==1 and publishers[0]['node']=='h7_cartographer_grid'
    assert view.get('mapping', {}).get('engine')=='cartographer'
    assert view['map']['source_topic']=='/map'
    names = [n['name'] for n in view['nodes']]
    assert names.count('h7_cartographer')==1 and names.count('h7_cartographer_grid')==1
    assert not set(names) & {'slam_toolbox','amcl','map_server'}
    return publishers[0]['gid'], view


status_before = gateway.call('status')
assert not status_before.get('active_job') and not status_before.get('operation_job')
assert not any(status_before['managed_processes'][name] for name in ['mapping','localization','navigation']), 'Another algorithm mode is in use'
base_before = parked()
maps_before = {m['id']: m['revision'] for m in store.list()}
report = {'before': status_before, 'events': events, 'motion_goals_sent': False}
try:
    operation('mapping_start')
    owned = True
    first_gid, view = publisher_identity()
    end = time.monotonic()+55
    free_at_robot = False
    while time.monotonic()<end:
        view = cache.snapshot()
        if view.get('data_ready') and view.get('map') and view.get('pose'):
            _, _, pixels = read_gray_png(cache.image(view['map']['version']))
            # A few early Cartographer hits establish obstacles before enough
            # misses establish free space under the existing map-server threshold.
            # Use the same free-cell guard as the production initial-pose API.
            try:
                require_free(view['map'], pixels, view['pose'])
                free_at_robot = True
            except ValueError:
                free_at_robot = False
            if free_at_robot and sum(value<89 for value in pixels)>=20:
                break
        time.sleep(.2)
    assert view.get('pose') and view.get('scan') and view.get('data_ready')
    assert sum(value<89 for value in pixels)>=20, 'Wait for occupied walls before saving'
    assert free_at_robot, 'Wait for known free space at the robot before saving'
    report['initial_mapping'] = {'publisher_gid': first_gid, 'map': view['map'], 'pose': view['pose'],
                                 'engine': view['mapping'], 'inputs': view['inputs']}
    operation('mapping_start')
    assert publisher_identity()[0]==first_gid, 'Repeated start replaced the mapper'

    name = 'cartographer_check_20261103_'+uuid.uuid4().hex[:6]
    for attempt in range(5):
        view = cache.snapshot()
        try:
            code, result = api.write('/api/v1/maps', {'name': name, 'source_version': view['map']['version'],
                                      'request_id': 'carto_save_'+uuid.uuid4().hex})
            assert code==200
            saved = result['map']
            break
        except MapConflict as error:
            if '地图已更新' not in str(error):
                raise
    assert saved, 'Could not save live map snapshot'
    for kind in ['pgm', 'png', 'yaml']:
        assert Path(saved['files'][kind]).is_file()
    snapshot_hash = hashlib.sha256(store.image(saved['id'], saved['revision'])).hexdigest()
    previous_pose = dict(view['pose'])
    report['saved_map'] = saved

    still_in_place()
    operation('mapping_start', {'reset': True})
    next_gid, view = publisher_identity()
    assert next_gid!=first_gid, 'Reset did not create a fresh mapper'
    assert hashlib.sha256(store.image(saved['id'], saved['revision'])).hexdigest()==snapshot_hash
    report['reset'] = {'old_gid': first_gid, 'new_gid': next_gid, 'saved_map_preserved': True}
    operation('mapping_stop')
    assert not gateway.call('status')['managed_processes']['mapping']

    still_in_place()
    identity = {'map_id': saved['id'], 'map_revision': saved['revision']}
    operation('localization_start', identity)
    operation('initial_pose', {**identity,
              'pose': {k: previous_pose[k] for k in ['x_m','y_m','yaw_rad']},
              'std': {'x_m': .25, 'y_m': .25, 'yaw_rad': .2}})
    end = time.monotonic()+15
    while time.monotonic()<end:
        state = gateway.call('status')
        if state['localization']['initialized'] and state['readiness']['map_loaded']:
            break
        time.sleep(.25)
    assert state['localization']['initialized'] and state['readiness']['map_loaded']
    report['localization'] = {'initialized': True, 'state': state}
    operation('modes_stop')
    report['original_maps_preserved'] = all(store.get(identity)['revision']==revision
                                             for identity, revision in maps_before.items())
    assert report['original_maps_preserved']
    passed = True
finally:
    if owned:
        try:
            current = gateway.call('status')
            if current['managed_processes']['mapping']:
                operation('mapping_stop')
            elif any(current['managed_processes'][n] for n in ['localization','navigation']):
                operation('modes_stop')
        except Exception as error:
            report['cleanup_error'] = str(error)
    if saved and passed:
        store.archive_map(saved['id'], saved['revision'])
        report['verification_map_archived'] = True
    report['passed'] = passed
    report['after'] = gateway.call('status')
    report['events'] = events
    (folder/'live_acceptance.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print('LIVE_ACCEPTANCE', json.dumps({'passed': passed, 'saved_map_id': saved['id'] if saved else None,
                                        'final_mode': report['after']['mode']}, ensure_ascii=False), flush=True)
