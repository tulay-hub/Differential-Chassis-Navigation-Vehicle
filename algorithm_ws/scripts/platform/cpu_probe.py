#!/usr/bin/env python3
"""Read-only CPU/RSS measurement; percentage is relative to one CPU core."""
import argparse
import json
import os
from pathlib import Path
import time

def read():
    processes = {}
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            args = p.joinpath('cmdline').read_bytes().split(b'\0')
            words = [a.decode(errors='replace') for a in args if a]
            if not words:
                continue
            label = None
            if Path(words[0]).name == 'livox_ros_driver2_node': label = 'lidar'
            elif Path(words[0]).name == 'dual_fusion_cpp': label = 'fusion'
            elif Path(words[0]).name == 'pointcloud_to_laserscan_node': label = 'scan'
            elif any(w.endswith('/h7_telemetry/view') for w in words): label = 'telemetry'
            elif any(w.endswith('/h7_web_gateway/gateway') for w in words): label = 'gateway'
            elif any(w.endswith('/lidar_frame_bridge.py') for w in words): label = 'legacy_frame_relay'
            elif Path(words[0]).name in ('async_slam_toolbox_node', 'sync_slam_toolbox_node'): label = 'mapping'
            elif any(w.endswith('/car_base_web.py') for w in words): label = 'http'
            elif any(w.endswith('/h7_odometry/raw_encoder') or w.endswith('/raw_encoder_odom.py') for w in words): label = 'odometry'
            if label:
                stat = p.joinpath('stat').read_text().rsplit(')', 1)[1].split()
                processes[int(p.name)] = (label, int(stat[11])+int(stat[12]), int(stat[21])*os.sysconf('SC_PAGE_SIZE'))
        except (OSError, ValueError, IndexError):
            pass
    cpu = [int(v) for v in Path('/proc/stat').read_text().splitlines()[0].split()[1:]]
    return processes, cpu

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=float, default=15)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    before, cpu0 = read()
    started = time.monotonic()
    time.sleep(args.seconds)
    after, cpu1 = read()
    elapsed = time.monotonic()-started
    groups = {}
    for pid, (label, ticks, rss) in after.items():
        if pid not in before:
            continue
        g = groups.setdefault(label, {'cpu_one_core_pct': 0., 'rss_mib': 0., 'pids': []})
        g['cpu_one_core_pct'] += (ticks-before[pid][1])/os.sysconf('SC_CLK_TCK')/elapsed*100
        g['rss_mib'] += rss/1024**2
        g['pids'].append(pid)
    delta = [b-a for a,b in zip(cpu0,cpu1)]
    total = sum(delta[:8])
    result = {'duration_s': elapsed, 'groups': groups,
              'system_cpu_pct': (total-delta[3]-delta[4])/total*100,
              'note': 'One sequential stationary observation; not a controlled same-workload benchmark.'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2), flush=True)

if __name__ == '__main__': main()

