#!/usr/bin/env python3
"""Read-only API example. Does not acquire control or enable the chassis."""
import argparse
import getpass
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from car_base.api_client import CarClient

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--url',required=True,help='例如 http://192.168.66.1:8080')
parser.add_argument('--username',default='norco')
parser.add_argument('--read',choices=['status','health','capabilities','diagnostics','ultrasonic','navigation_log'],default='health')
args=parser.parse_args()
client=CarClient(args.url)
try:
    client.login(args.username,getpass.getpass('网页登录密码（不回显）: '))
    print(json.dumps(getattr(client,args.read)(),ensure_ascii=False,indent=2))
finally:client.close()
