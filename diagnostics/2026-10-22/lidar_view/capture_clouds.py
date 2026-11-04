"""Save bounded real clouds in base_footprint for offline view inspection."""
import json
from pathlib import Path
import sys
import time

import numpy as np
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2
from tf2_ros import Buffer, TransformListener

output = Path(sys.argv[1])
output.mkdir(parents=True, exist_ok=True)
rclpy.init(args=[])
node = rclpy.create_node('tulay_lidar_view_capture')
buffer = Buffer()
listener = TransformListener(buffer, node)
clouds = {'116': [], '197': []}
metadata = {'captured_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'frame': 'base_footprint',
            'devices': {}, 'read_only': True}
refs = []


def capture(msg, suffix):
    if len(clouds[suffix]) >= 10:
        return
    try:
        tf = buffer.lookup_transform('base_footprint', msg.header.frame_id, rclpy.time.Time())
    except Exception:
        return
    fields = {f.name: f for f in msg.fields}
    if not all(k in fields and fields[k].datatype == 7 for k in ('x', 'y', 'z')):
        raise RuntimeError('Expected float32 XYZ fields')
    dtype = np.dtype({'names': ['x', 'y', 'z'],
                      'formats': [('>' if msg.is_bigendian else '<')+'f4']*3,
                      'offsets': [fields[k].offset for k in ('x', 'y', 'z')],
                      'itemsize': msg.point_step})
    array = np.ndarray((msg.height, msg.width), dtype=dtype, buffer=msg.data,
                       strides=(msg.row_step, msg.point_step))
    xyz = np.column_stack([array[k].reshape(-1) for k in ('x', 'y', 'z')])
    xyz = xyz[np.isfinite(xyz).all(axis=1) & (np.square(xyz).sum(axis=1) > .0025)]
    t, q = tf.transform.translation, tf.transform.rotation
    x, y, z, w = np.array([q.x, q.y, q.z, q.w]) / np.linalg.norm([q.x, q.y, q.z, q.w])
    rotation = np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                         [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                         [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])
    transformed = (xyz @ rotation.T + np.array([t.x, t.y, t.z])).astype(np.float32)
    clouds[suffix].append(transformed)
    entry = metadata['devices'].setdefault(suffix, {'input_frame': msg.header.frame_id,
        'xyz_m': [t.x, t.y, t.z], 'quaternion_xyzw': [q.x, q.y, q.z, q.w], 'frames': []})
    entry['frames'].append({'stamp': msg.header.stamp.sec+msg.header.stamp.nanosec*1e-9,
                            'total_points': msg.width*msg.height, 'valid_points': len(xyz)})


for suffix in clouds:
    refs.append(node.create_subscription(PointCloud2, '/livox/points_'+suffix,
        lambda msg, suffix=suffix: capture(msg, suffix), qos_profile_sensor_data))
started = time.monotonic()
while time.monotonic()-started < 12 and not all(len(v) >= 10 for v in clouds.values()):
    rclpy.spin_once(node, timeout_sec=.1)
if not all(clouds.values()):
    raise RuntimeError('Missing live cloud or TF: '+str({k:len(v) for k,v in clouds.items()}))
metadata['duration_s'] = time.monotonic()-started
np.savez_compressed(output/'clouds.npz', **{k:np.concatenate(v) for k,v in clouds.items()})
(output/'capture.json').write_text(json.dumps(metadata, indent=2)+'\n')
print(json.dumps(metadata, indent=2))
node.destroy_node()
rclpy.shutdown()
