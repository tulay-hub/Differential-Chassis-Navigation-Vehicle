#!/usr/bin/env python3
"""Read-only verification of the captured robot source baseline."""
from pathlib import Path
import hashlib,json,sys
folder=Path(__file__).resolve().parent
root=folder.parents[1]
manifest=json.loads((folder/'manifest.json').read_text())
changed=[];missing=[]
for name,item in manifest['files'].items():
    if name.startswith('car_controller/'):p=root/name[len('car_controller/'):]
    elif name.startswith('algorithm_ws/'):p=root/name
    elif name.startswith('runtime_configuration/'):p=folder/name
    else:raise ValueError('Unknown snapshot path: '+name)
    if not p.is_file():missing.append(name)
    elif hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:changed.append(name)
print(json.dumps({'checked':len(manifest['files']),'changed':changed,'missing':missing},ensure_ascii=False,indent=2))
sys.exit(bool(changed or missing))
