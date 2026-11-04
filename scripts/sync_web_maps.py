#!/usr/bin/env python3
"""Write existing web map versions as non-overwriting ROS PGM/PNG/YAML files."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from car_base.map_store import MapStore,DEFAULT_STORE

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--map-store',type=Path,default=DEFAULT_STORE)
    parser.add_argument('--export-dir',type=Path,required=True)
    args=parser.parse_args()
    if not (args.map_store/'workspace.sqlite3').is_file():parser.error('现有地图数据库不存在')
    if not args.export_dir.is_absolute():parser.error('保存目录必须为绝对路径')
    print(json.dumps(MapStore(args.map_store,args.export_dir).sync_artifacts(),ensure_ascii=False))

if __name__=='__main__':main()
