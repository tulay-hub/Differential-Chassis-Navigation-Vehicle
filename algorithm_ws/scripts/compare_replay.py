#!/usr/bin/env python3
from pathlib import Path
import json
import numpy as np
from scipy.spatial import cKDTree

root = Path('/home/norco/algorithm_ws/validation')
maps = {}
for name in ('binary', 'source'):
    z = np.load(root / name / 'slam/map.npz')
    grid, origin, res = z['grid'], z['origin'], float(z['resolution'])
    yy, xx = np.where(grid >= 65)
    maps[name] = np.column_stack((origin[0] + (xx + .5) * res, origin[1] + (yy + .5) * res))
distances = np.concatenate([cKDTree(maps['binary']).query(maps['source'])[0],
                            cKDTree(maps['source']).query(maps['binary'])[0]])
result = {'comparison': 'same recorded scan/odometry, binary versus unmodified source',
          'occupied_cells': {name: len(points) for name, points in maps.items()},
          'symmetric_wall_distance_median_m': float(np.median(distances)),
          'symmetric_wall_distance_p95_m': float(np.percentile(distances, 95)),
          'fraction_within_10cm': float(np.mean(distances <= .1)),
          'note': 'Software regression comparison, not physical calibration or navigation accuracy.'}
result['passed'] = result['symmetric_wall_distance_median_m'] <= .05 and result['symmetric_wall_distance_p95_m'] <= .15
(root / 'slam_comparison.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result, indent=2))
raise SystemExit(0 if result['passed'] else 1)
