#!/usr/bin/env bash
set -euo pipefail
cd /home/norco/algorithm_ws
export GIT_TERMINAL_PROMPT=0
git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 clone --depth 1 --branch 1.1.20 --single-branch https://github.com/ros-navigation/navigation2.git src/navigation2
git -C src/navigation2 switch -c codex/h7-humble-baseline
git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 clone --depth 1 --branch 2.6.10 --single-branch https://github.com/SteveMacenski/slam_toolbox.git src/slam_toolbox
git -C src/slam_toolbox switch -c codex/h7-humble-baseline
python3 - <<'LOCK_SOURCES'
from pathlib import Path
import subprocess,json
r=Path('/home/norco/algorithm_ws');repos={}
for name,tag,expected,url in [('navigation2','1.1.20','a097086719c88f781aa59788eca29ac6ca5e56db','https://github.com/ros-navigation/navigation2.git'),('slam_toolbox','2.6.10','8293d21fe5c816d0405e0cc1f3eb46c70659c267','https://github.com/SteveMacenski/slam_toolbox.git')]:
 p=r/'src'/name;sha=subprocess.check_output(['git','-C',str(p),'rev-parse','HEAD'],text=True).strip()
 if sha!=expected:raise SystemExit('Source commit mismatch: '+name)
 repos[name]={'url':url,'tag':tag,'commit':sha}
(r/'sources.lock.json').write_text(json.dumps(repos,indent=2))
print(json.dumps(repos,indent=2))
LOCK_SOURCES
touch logs/fetch_sources.complete
