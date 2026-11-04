#!/usr/bin/env python3
"""Create a deterministic, labeled synthetic scan fixture on a saved real map."""
import argparse
from pathlib import Path
import json
import shutil
import numpy as np
import yaml
from PIL import Image
from scipy.ndimage import distance_transform_edt, label

p = argparse.ArgumentParser()
p.add_argument('--output', required=True, type=Path)
p.add_argument('--map', required=True, type=Path)
a = p.parse_args()
a.output.mkdir(parents=True, exist_ok=True)
meta = yaml.safe_load(a.map.read_text())
pixels = np.asarray(Image.open(a.map.parent / meta['image']).convert('L'))[::-1]
prob = pixels / 255.0 if meta.get('negate', 0) else 1.0 - pixels / 255.0
free = prob < meta['free_thresh']
occupied = prob > meta['occupied_thresh']
res = meta['resolution']
clearance = distance_transform_edt(np.pad(free, 1))[1:-1, 1:-1] * res
safe = free & (clearance >= .65)
components, count = label(safe)
if not count:
    raise SystemExit('No free area has enough clearance for this fixture')
sizes = np.bincount(components.ravel()); sizes[0] = 0
region = components == sizes.argmax()
cells = np.argwhere(region)
center = cells.mean(axis=0)
start = cells[np.argmin(np.sum((cells - center) ** 2, axis=1))]
distance = np.linalg.norm((cells - start) * res, axis=1)
goal = cells[np.argmin(abs(distance - 1.0))]
if np.linalg.norm((goal - start) * res) < .4:
    raise SystemExit('Not enough connected free space for plan test')
origin = np.asarray(meta['origin'][:2])
if abs(meta['origin'][2]) > 1e-6:
    raise SystemExit('Fixture currently expects map origin yaw zero')
start_xy = origin + (start[::-1] + .5) * res
goal_xy = origin + (goal[::-1] + .5) * res
angles = -np.pi + np.arange(720) * (2 * np.pi / 720)
ranges = np.full(720, np.inf, dtype=np.float32)
# Raycast a static map, without inventing a real localization ground truth.
for k, angle in enumerate(angles):
    for d in np.arange(.05, 20.0, res / 2):
        xy = start_xy + d * np.array([np.cos(angle), np.sin(angle)])
        ix, iy = np.floor((xy - origin) / res).astype(int)
        if not (0 <= iy < free.shape[0] and 0 <= ix < free.shape[1]):
            break
        if occupied[iy, ix]:
            if d >= .5:
                ranges[k] = d
            break
np.savez_compressed(a.output / 'fixture.npz', ranges=ranges, start=start_xy, goal=goal_xy)
shutil.copyfile(a.map.parent / meta['image'], a.output / 'fixture_map.pgm')
meta['image'] = 'fixture_map.pgm'
(a.output / 'fixture_map.yaml').write_text(yaml.safe_dump(meta))
root = Path('/home/norco/h7_mapping_ws/src/h7_navigation_bringup/config')
params = yaml.safe_load((root / 'navigation.yaml').read_text())
params.update(yaml.safe_load((root / 'localization.yaml').read_text()))
def clock_override(value):
    if isinstance(value, dict):
        for key in list(value):
            if key == 'use_sim_time': value[key] = True
            else: clock_override(value[key])
clock_override(params)
(a.output / 'params.yaml').write_text(yaml.safe_dump(params))
(a.output / 'fixture.json').write_text(json.dumps({'map_source': str(a.map),
    'start_xy': start_xy.tolist(), 'goal_xy': goal_xy.tolist(), 'clearance_min_m': .65,
    'note': 'Synthetic static scans on a saved real map; tests software integration, not physical accuracy.'}, indent=2))
