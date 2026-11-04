#!/usr/bin/env python3
"""Real C++ mapping, existing map-save API, and AMCL in isolated domain 91."""
import json
import os
from pathlib import Path
import signal
import subprocess
import time
from types import SimpleNamespace
import uuid

if (os.environ.get('ROS_DOMAIN_ID') != '91' or
        os.environ.get('ROS_LOCALHOST_ONLY') != '1'):
    raise SystemExit('Requires isolated localhost domain 91')

import numpy as np
import rclpy
from geometry_msgs.msg import PoseWithCovarianceStamped, Twist
from lifecycle_msgs.srv import GetState
from nav_msgs.msg import OccupancyGrid, MapMetaData
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, LaserScan
from tf2_msgs.msg import TFMessage
from cartographer_ros_msgs.srv import WriteState
from car_base.map_store import MapStore, MapWorkspaceAPI
from car_base.navigation_data import map_resource, yaw
from h7_web_gateway.h7_gateway_core import resolve_map

root = Path(os.environ['H7_PLATFORM_ROOT'])
out = root/'validation/cartographer_migration_20261103/pipeline'
out.mkdir(parents=True, exist_ok=True)
os.environ['H7_ALLOW_SYNTHETIC'] = '1'
rclpy.init()
node = rclpy.create_node('h7_cartographer_acceptance')
processes = {}
logs = []
latest = {}
counts = {}
commands = []
mapping_tf_messages = 0
phase = 'mapping'
last_progress = 0.
latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                     durability=DurabilityPolicy.TRANSIENT_LOCAL)


def receive(kind, message):
    latest[kind] = message
    counts[kind] = counts.get(kind, 0)+1


def transforms(message):
    global mapping_tf_messages
    if phase == 'mapping':
        for transform in message.transforms:
            if transform.header.frame_id == 'map' and transform.child_frame_id == 'odom':
                mapping_tf_messages += 1


def start(name, command):
    stream = (out/(name+'.log')).open('w')
    logs.append(stream)
    processes[name] = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream,
                                       stderr=subprocess.STDOUT, start_new_session=True)


def stop(name):
    process = processes.get(name)
    if process and process.poll() is None:
        os.killpg(process.pid, signal.SIGINT)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)


def wait(predicate, seconds):
    end = time.monotonic()+seconds
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=.05)
        if predicate():
            return
    raise TimeoutError('Pipeline condition timed out')


def call(client, request):
    if not client.wait_for_service(timeout_sec=3):
        raise RuntimeError('Missing service '+client.srv_name)
    future = client.call_async(request)
    rclpy.spin_until_future_complete(node, future, timeout_sec=8)
    if not future.done() or future.result() is None:
        raise RuntimeError('No service response')
    return future.result()


def mapping_ready():
    global last_progress
    grid = latest.get('map')
    occupied = sum(value>=65 for value in grid.data) if grid else 0
    now = time.monotonic()
    if now-last_progress>2:
        values = list(grid.data) if grid else []
        print('MAPPING_PROGRESS', json.dumps({'counts': counts, 'occupied_cells': occupied,
              'grid_min': min(values) if values else None,
              'grid_max': max(values) if values else None}), flush=True)
        last_progress = now
    # Cartographer publishes probabilities before repeated observations have
    # made wall cells occupied. Do not save that first low-confidence raster.
    return (counts.get('cloud', 0)>=40 and counts.get('scan', 0)>=40 and
            counts.get('map', 0)>=2 and counts.get('metadata', 0)>=2 and
            mapping_tf_messages>0 and occupied>30)


try:
    until = time.monotonic()+3
    while time.monotonic() < until:
        rclpy.spin_once(node, timeout_sec=.1)
    assert all(name == node.get_name() for name in node.get_node_names()), 'Domain 91 is in use'
    subscriptions = [
        node.create_subscription(PointCloud2, '/points_merged', lambda m: receive('cloud', m), qos_profile_sensor_data),
        node.create_subscription(LaserScan, '/scan_merged', lambda m: receive('scan', m), qos_profile_sensor_data),
        node.create_subscription(OccupancyGrid, '/map', lambda m: receive('map', m), latched),
        node.create_subscription(MapMetaData, '/map_metadata', lambda m: receive('metadata', m), latched),
        node.create_subscription(Twist, '/cmd_vel', lambda m: commands.append((m.linear.x, m.angular.z)), 10),
        node.create_subscription(TFMessage, '/tf', transforms, 100),
        node.create_subscription(PoseWithCovarianceStamped, '/amcl_pose', lambda m: receive('amcl', m), latched),
    ]
    start('fixture', ['/usr/bin/python3', str(root/'tests/platform/fixture_room.py')])
    for component in ['fusion', 'scan', 'mapping']:
        start(component, ['ros2', 'launch', 'h7_platform_bringup', component+'.launch.py'])
    wait(mapping_ready, 50)
    assert all(process.poll() is None for process in processes.values()), 'Mapping component exited'
    # Humble's Python subscription supplies only the message, not MessageInfo.
    # The fixture publishes only odom->base; every other /tf publisher must be
    # our one mapper, and its map->odom messages must actually be received.
    mapping_tf_sources = {p.node_name for p in node.get_publishers_info_by_topic('/tf')
                          if p.node_name != 'h7_SYNTHETIC_room_fixture'}
    assert mapping_tf_sources == {'h7_cartographer'}, 'Unexpected TF publishers'
    grid = latest['map']
    assert grid.header.frame_id == 'map'
    assert 'time' not in {field.name for field in latest['cloud'].fields}, 'Already-deskewed points have a second timing field'
    occupied = sum(value>=65 for value in grid.data)
    assert occupied>30
    metadata = latest['metadata']
    assert (metadata.width, metadata.height, metadata.resolution) == (grid.info.width, grid.info.height, grid.info.resolution)
    publishers = node.get_publishers_info_by_topic('/map')
    assert len(publishers)==1 and publishers[0].node_name=='h7_cartographer_grid'
    assert publishers[0].qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL
    assert not any(name=='slam_toolbox' for name in node.get_node_names())

    # Exercise the same storage/API code used by the production web page.
    origin = grid.info.origin
    meta, png = map_resource(grid.info.width, grid.info.height, grid.info.resolution,
                             [origin.position.x, origin.position.y, yaw(origin.orientation)], 'map', grid.data)
    store = MapStore(out/'map_workspace', out/'exports')
    api = MapWorkspaceAPI(store, SimpleNamespace(snapshot=lambda: {'map': meta}, image=lambda _: png))
    code, saved = api.write('/api/v1/maps', {'name': 'cartographer_'+uuid.uuid4().hex[:8],
                           'source_version': meta['version'], 'request_id': 'fixture_'+uuid.uuid4().hex})
    assert code==200
    saved_map = saved['map']
    resolved = resolve_map(store, saved_map['id'], saved_map['revision'])
    assert Path(resolved['yaml_path']).is_file()

    state_file = out/'fixture.pbstream'
    request = WriteState.Request()
    request.filename = str(state_file)
    request.include_unfinished_submaps = True
    response = call(node.create_client(WriteState, '/cartographer/write_state'), request)
    assert response.status.code==0 and state_file.stat().st_size>100
    report = {'mapping_counts': dict(counts), 'occupied_map_cells': occupied,
              'map_tf_sources': sorted(mapping_tf_sources), 'map_tf_messages': mapping_tf_messages,
              'map_source': publishers[0].node_name,
              'map_transient_local': True, 'saved_map': saved_map,
              'yaml_path': resolved['yaml_path'], 'pbstream_bytes': state_file.stat().st_size}

    # AMCL must load the exact map saved by the unchanged web API.
    stop('mapping')
    phase = 'localization'
    wait(lambda: not ({'h7_cartographer', 'h7_cartographer_grid'} & set(node.get_node_names())), 8)
    start('localization', ['ros2', 'launch', 'h7_platform_bringup', 'localization.launch.py',
                           'map:='+resolved['yaml_path']])
    wait(lambda: 'amcl' in node.get_node_names(), 15)
    states = {}
    for name in ['map_server', 'amcl']:
        client = node.create_client(GetState, '/'+name+'/get_state')
        end = time.monotonic()+15
        while time.monotonic()<end:
            state = call(client, GetState.Request()).current_state.label
            if state=='active':
                states[name] = state
                break
            rclpy.spin_once(node, timeout_sec=.2)
        assert states.get(name)=='active', name+' did not activate'
    initial = node.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
    wait(lambda: initial.get_subscription_count()>0, 5)
    pose = PoseWithCovarianceStamped()
    pose.header.frame_id = 'map'
    pose.header.stamp = node.get_clock().now().to_msg()
    pose.pose.pose.orientation.w = 1.
    for index in [0, 7, 35]:
        pose.pose.covariance[index] = .01
    initial.publish(pose)
    wait(lambda: counts.get('amcl', 0)>0, 12)
    assert latest['amcl'].header.frame_id=='map'
    wait(lambda: [p.node_name for p in node.get_publishers_info_by_topic('/map')]==['map_server'], 5)
    from ament_index_python.packages import get_package_prefix
    report.update(amcl_initialized=True, lifecycle=states,
                  prefixes={name: get_package_prefix(name) for name in
                            ['cartographer_ros_msgs','cartographer_ros','h7_platform_bringup','nav2_amcl']},
                  nonzero_commands=sum(abs(v)+abs(w)>1e-6 for v,w in commands),
                  note='Isolated synthetic static scene; no physical navigation or precision claim.')
    report['passed'] = report['nonzero_commands']==0 and all(
        prefix.startswith(str(root/'install')+'/') for prefix in report['prefixes'].values())
    (out/'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    assert report['passed']
finally:
    for name in reversed(list(processes)):
        stop(name)
    for stream in logs:
        stream.close()
    node.destroy_node()
    rclpy.shutdown()
