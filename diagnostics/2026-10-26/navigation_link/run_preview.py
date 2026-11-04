"""Local simulated chassis plus an explicitly stale capture of the real ROS map."""
from pathlib import Path
import json
import shutil
import sys
import time

ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT))
from tests.web_test_support import Simulation
folder=Path(__file__).resolve().parent
with Simulation(18781) as sim:
    cache=sim.tmp/'navigation';cache.mkdir()
    for p in (folder/'captured_map').glob('*.png'):shutil.copy2(p,cache/p.name)
    value=json.loads((folder/'captured_map/status.json').read_text())
    # A capture is never presented as live localization.
    value['generated_mono_s']=time.monotonic()-100
    value['pose']=None;value['scan']=None
    (cache/'status.json').write_text(json.dumps(value))
    print(json.dumps({'url':sim.url,'chassis':'simulation','map':'captured real map; offline, no live pose'}),flush=True)
    try:
        while True:time.sleep(1)
    except KeyboardInterrupt:pass
