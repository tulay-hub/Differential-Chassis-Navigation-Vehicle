"""Offline regression/calibration reference math and validation cloud decoding.

The online fusion executable is C++; this module does not launch a fusion node.
"""
from collections import deque

import numpy as np


POINT_DTYPE = np.dtype([
    ('x', '<f4'), ('y', '<f4'), ('z', '<f4'), ('intensity', '<f4'),
    ('tag', 'u1'), ('line', 'u1'), ('timestamp', '<f8'), ('sensor_id', '<u2')])


def pair_queues(first: deque, second: deque, slop_ns: int):
    dropped = 0
    while first and second:
        delta = first[0][0] - second[0][0]
        if abs(delta) <= slop_ns:
            return (first.popleft(), second.popleft()), dropped
        (first if delta < 0 else second).popleft()
        dropped += 1
    return None, dropped


def quaternion_matrix(q):
    q = np.asarray(q, dtype=float)
    length = np.linalg.norm(q)
    if not np.isfinite(length) or length < 1e-12:
        raise ValueError('Invalid quaternion')
    x, y, z, w = q / length
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                     [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                     [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])


def transform_matrix(xyz, quaternion):
    result = np.eye(4)
    result[:3, :3] = quaternion_matrix(quaternion)
    result[:3, 3] = xyz
    return result


def apply_transform(points, matrix):
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def decode_cloud(msg, sensor_id, require_time, time_unit='nanoseconds'):
    """Respect PointCloud2 padding, endian and field offsets; retain Livox fields.

    Point timestamps remain the ORIGINAL acquisition times, even after deskew.
    Missing time is only synthesized from the header for non-point modes.
    """
    fields = {f.name: f for f in msg.fields}
    for name in ('x', 'y', 'z'):
        if name not in fields or fields[name].datatype != 7 or fields[name].count != 1:
            raise ValueError('Expected scalar FLOAT32 ' + name)
    if require_time and 'timestamp' not in fields:
        raise ValueError('Point mode requires the timestamp field; no silent fallback')
    names, formats, offsets = [], [], []
    ros_formats = {1: 'i1', 2: 'u1', 3: 'i2', 4: 'u2', 5: 'i4', 6: 'u4', 7: 'f4', 8: 'f8'}
    for name in POINT_DTYPE.names[:-1]:
        if name in fields:
            f = fields[name]
            if f.count != 1 or f.datatype not in ros_formats:
                raise ValueError('Unsupported field: ' + name)
            fmt = np.dtype(('>' if msg.is_bigendian else '<') + ros_formats[f.datatype])
            if f.offset < 0 or f.offset + fmt.itemsize > msg.point_step:
                raise ValueError('Field outside point_step')
            names.append(name); formats.append(fmt); offsets.append(f.offset)
    dtype = np.dtype(dict(names=names, formats=formats, offsets=offsets, itemsize=msg.point_step))
    if msg.row_step < msg.width * msg.point_step or len(msg.data) < msg.row_step * msg.height:
        raise ValueError('Truncated or invalid organized cloud')
    raw = np.ndarray((msg.height, msg.width), dtype=dtype, buffer=msg.data,
                     strides=(msg.row_step, msg.point_step))
    result = np.zeros(msg.width * msg.height, dtype=POINT_DTYPE)
    for name in names:
        result[name] = raw[name].ravel()
    stamp = msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec
    if 'timestamp' not in fields:
        result['timestamp'] = float(stamp)
    elif time_unit == 'seconds':
        result['timestamp'] *= 1e9
    elif time_unit == 'offset_nanoseconds':
        result['timestamp'] += stamp
    elif time_unit == 'offset_seconds':
        result['timestamp'] = result['timestamp'] * 1e9 + stamp
    elif time_unit != 'nanoseconds':
        raise ValueError('Unsupported point_time_unit')
    result['sensor_id'] = sensor_id
    xyz = np.column_stack([result[n] for n in ('x', 'y', 'z')])
    keep = np.isfinite(xyz).all(axis=1) & np.isfinite(result['timestamp'])
    # A zero return is not a point at the physical sensor origin.
    keep &= np.linalg.norm(xyz, axis=1) > .05
    return result[keep]


def xyz_of(points):
    return np.column_stack([points[n] for n in ('x', 'y', 'z')])


def set_xyz(points, xyz):
    result = points.copy()
    for i, name in enumerate(('x', 'y', 'z')):
        result[name] = xyz[:, i]
    return result


def interpolate_poses(point_ns, knot_ns, translations, quaternions):
    """Linear translation and quaternion SLERP. Reject all extrapolation."""
    point_ns = np.asarray(point_ns, dtype=np.int64)
    knot_ns = np.asarray(knot_ns, dtype=np.int64)
    if len(knot_ns) < 2 or np.any(np.diff(knot_ns) <= 0):
        raise ValueError('Pose knots must be strictly ordered')
    if len(point_ns) and (point_ns.min() < knot_ns[0] or point_ns.max() > knot_ns[-1]):
        raise ValueError('Point timestamps outside odometry coverage')
    idx = np.clip(np.searchsorted(knot_ns, point_ns, side='right') - 1, 0, len(knot_ns)-2)
    u = ((point_ns-knot_ns[idx]) / (knot_ns[idx+1]-knot_ns[idx])).astype(float)[:, None]
    translations = np.asarray(translations)
    t = translations[idx]*(1-u) + translations[idx+1]*u
    q = np.asarray(quaternions, dtype=float)
    norms = np.linalg.norm(q, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or np.any(norms < 1e-12):
        raise ValueError('Invalid odometry quaternion')
    q = q / norms
    a, b = q[idx], q[idx+1].copy()
    dot = np.sum(a*b, axis=1, keepdims=True)
    b = np.where(dot < 0, -b, b)
    dot = np.clip(np.abs(dot), 0, 1)
    theta = np.arccos(dot)
    sine = np.sin(theta)
    safe = np.maximum(sine, 1e-12)
    spherical = np.sin((1-u)*theta)/safe*a + np.sin(u*theta)/safe*b
    linear = a*(1-u) + b*u
    out = np.where(dot > .9995, linear, spherical)
    return t, out/np.linalg.norm(out, axis=1, keepdims=True)


def rotate_rows(points, quaternions):
    vector, scalar = quaternions[:, :3], quaternions[:, 3:4]
    cross = 2*np.cross(vector, points)
    return points + scalar*cross + np.cross(vector, cross)


def deskew(xyz, point_ns, knot_ns, translations, quaternions, base_from_sensor, odom_from_reference):
    """T_base(ref)_odom * T_odom_base(t_i) * T_base_sensor * p_i."""
    base_points = apply_transform(xyz, base_from_sensor)
    t, q = interpolate_poses(point_ns, knot_ns, translations, quaternions)
    odom_points = rotate_rows(base_points, q) + t
    return apply_transform(odom_points, np.linalg.inv(odom_from_reference))


def clean_cloud(points, range_min, range_max, half_x, half_y, voxel_size):
    xyz = xyz_of(points)
    r = np.hypot(xyz[:, 0], xyz[:, 1])
    keep = np.isfinite(xyz).all(axis=1) & (r >= range_min) & (r <= range_max)
    keep &= ~((np.abs(xyz[:, 0]) <= half_x) & (np.abs(xyz[:, 1]) <= half_y))
    result = points[keep]
    if len(result) and voxel_size > 0:
        # Retain one return from EACH sensor per voxel, preserving provenance even
        # for perfectly overlapping surfaces (and the isolated integration fixture).
        cells = np.column_stack((np.floor(xyz_of(result)/voxel_size).astype(np.int64),
                                 result['sensor_id'].astype(np.int64)))
        # Numeric 1-D sorting is substantially faster on RK3588 than NumPy's
        # structured row comparison. Mixed-radix encoding is collision-free.
        lower = cells[:, :3].min(axis=0)
        dimensions = [int(v) for v in cells[:, :3].max(axis=0)-lower+1]
        limit = dimensions[0]*dimensions[1]*dimensions[2]*65536
        if limit <= np.iinfo(np.int64).max:
            shifted = cells[:, :3]-lower
            keys = ((shifted[:, 0]*dimensions[1]+shifted[:, 1])*dimensions[2]
                    +shifted[:, 2])*65536+cells[:, 3]
            _, index = np.unique(keys, return_index=True)
        else:
            _, index = np.unique(cells, axis=0, return_index=True)
        result = result[np.sort(index)]
    return result
