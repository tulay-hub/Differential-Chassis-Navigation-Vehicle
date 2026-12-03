#!/bin/bash
set -euo pipefail
umask 077
work=$(mktemp -d /tmp/h7-restore-export.XXXXXX)
trap 'rm -r -- "$work"' EXIT
mkdir -p "$work/inventory" "$work/sqlite"
i="$work/inventory"
root=/home/norco
date -Is > "$i/captured-at.txt"
uname -a > "$i/uname.txt"
cp /etc/os-release "$i/os-release"
dpkg-query -W -f='${binary:Package}\t${Version}\t${db:Status-Status}\n' > "$i/dpkg-packages.tsv"
apt-mark showmanual > "$i/apt-manual.txt"
systemctl list-unit-files --no-legend --plain | awk '$1 ~ /^(car-|h7-|norco-|avahi-daemon|NetworkManager|nftables)/' > "$i/unit-files.txt"
systemctl list-units --state=running --no-legend --plain | awk '$1 ~ /^(car-|h7-|norco-|avahi-daemon|NetworkManager|nftables)/' > "$i/running-services.txt"
ip -j -4 addr > "$i/ipv4.json"
ip -j -4 route > "$i/routes.json"
lsblk -J -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS > "$i/block-layout.json"
nmcli -t -f NAME,TYPE,DEVICE con show > "$i/network-profile-names.txt"
ls -l /dev/serial/by-id > "$i/serial-by-id.txt" 2>/dev/null || true
readlink "$root/algorithm_ws/data/maps" > "$i/map-link.txt"
find "$root/algorithm_ws/install" -type l -printf '%p\t%l\n' > "$i/install-links.tsv"
if command -v lsusb >/dev/null; then lsusb > "$i/usb.txt"; fi
if test -r /proc/device-tree/model; then tr '\000' '\n' </proc/device-tree/model >"$i/board-model.txt"; fi
findmnt -rn -o SOURCE,TARGET,FSTYPE > "$i/mounts.txt"
sudo -n nft list ruleset > "$i/live-nftables.txt"
systemctl cat car-base-controller > "$i/car-base-controller-observed.service"
cd "$root/car_controller"
PYTHONPATH="$PWD" python3 -B - "$work" <<'PY'
from pathlib import Path
import json, sqlite3, sys
from contextlib import closing
from car_base.h7_gateway_client import GatewayClient
from car_base.ipc import Client
root=Path(sys.argv[1])
g=GatewayClient().call('status')
with Client('/tmp/norco_car_base.sock') as c:s=c.call('status')
state={'gateway':{k:g.get(k) for k in ('mode','active_map','readiness','managed_processes')},
       'bottom':{k:s.get(k) for k in ('state','enabled','physical_feedback_rpm','feedback_age_s')}}
(root/'inventory/observed-state.json').write_text(json.dumps(state,ensure_ascii=False,indent=2))
for directory, name in [('map_workspace','workspace.sqlite3'),('h7_gateway','jobs.sqlite3')]:
    src=(Path('data')/directory/name).resolve()
    out=root/'sqlite'/directory/name
    out.parent.mkdir(parents=True)
    with closing(sqlite3.connect(src.as_uri()+'?mode=ro',uri=True,timeout=3)) as live, closing(sqlite3.connect(out)) as copy:
        live.backup(copy,pages=64,sleep=.05)
        assert copy.execute('PRAGMA integrity_check').fetchall()==[('ok',)]
        for table, in copy.execute("select name from sqlite_master where type='table'"):
            if table not in ('maps','versions','waypoints','tasks','jobs','job_events'):continue
            print(directory,table,copy.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0],file=sys.stderr)
PY
paths=()
add(){ local p; for p in "$@"; do if [[ -e "/$p" || -L "/$p" ]]; then paths+=("$p"); fi; done; }
add home/norco/car_controller home/norco/encoder_imu_fusion home/norco/lidar_network_tools home/norco/Livox-SDK2-1.3.1
add home/norco/algorithm_ws/{src,install,build,scripts,config,deployment,tests,integrations,third_party,vendor_install,calibration,data/maps}
add home/norco/h7_mapping_ws/{src,install,build,maps} home/norco/cartographer_ws/{src,install}
add home/norco/ros2_humble_isolated opt/ros/humble usr/local/lib
for f in "$root"/algorithm_ws/*.{md,json,repos}; do add "${f#/}"; done
for f in /etc/systemd/system/{car-*,h7-*,norco-*}; do
  [[ "$f" == *vnc* ]] || add "${f#/}"
done
add etc/avahi/avahi-daemon.conf etc/nftables.d/h7-web-lan.nft etc/NetworkManager/dispatcher.d/{90-norco-car-hotspot,91-car-control-arp} etc/NetworkManager/conf.d
add etc/sysctl.d/{60-car-lidar-dds.conf,99-livox-reserved-ports.conf} etc/udev/rules.d/{99-car-e09-ftdi.rules,99-obsensor-libusb.rules}
add usr/local/libexec/{norco_mdns.py,norco-car-hotspot-network.py} etc/apt/sources.list.d/{ros2.sources,ubuntu.sources} etc/fstab
printf '%s\n' "${paths[@]}" > "$i/archive-roots.txt"
# The on-disk SQLite files are replaced by consistent separate snapshots.
sudo -n tar -c --numeric-owner --warning=no-file-changed --exclude-vcs   --exclude='*/__pycache__' --exclude='*.pyc' --exclude='*/private' --exclude='*/.ssh'   --exclude='*/.env' --exclude='*/.env.*' --exclude='*/web_auth.json' --exclude='*.nmconnection'   --exclude='*id_ed25519*' --exclude='*id_rsa*' --exclude='*.pcap*' --exclude='*.bag' --exclude='*.db3'   --exclude='home/norco/car_controller/logs' --exclude='home/norco/car_controller/data/*/*.sqlite3*'   -C / "${paths[@]}" -C "$work" inventory sqlite | zstd -T1 -3 -q -c
