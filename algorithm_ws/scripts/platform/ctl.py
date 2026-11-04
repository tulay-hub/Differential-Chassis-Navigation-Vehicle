#!/usr/bin/env python3
"""Trusted local operator CLI for the same managed operations as the web page."""
import argparse
import json
import os
from pathlib import Path
import time
import uuid
from car_base.h7_gateway_client import GatewayClient

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ['status', 'inputs', 'inputs-stop', 'idle', 'mapping-start', 'mapping-stop', 'maps']:
        commands.add_parser(name)
    for name in ['localize', 'navigation']:
        child = commands.add_parser(name)
        child.add_argument('map_id')
        child.add_argument('map_revision', type=int)
    child = commands.add_parser('job')
    child.add_argument('job_id')
    args = parser.parse_args()
    client = GatewayClient(timeout=4)
    if args.command == 'maps':
        from car_base.map_store import MapStore
        root = Path(os.environ['H7_CAR_ROOT'])
        value = MapStore(root/'data/map_workspace', Path(os.environ['H7_PLATFORM_ROOT'])/'data/maps').list()
    elif args.command == 'status':
        value = client.call('status')
    elif args.command == 'job':
        value = client.call('job', {'job_id': args.job_id})
    else:
        op = {'inputs': 'inputs_start', 'inputs-stop': 'inputs_stop', 'idle': 'modes_stop', 'mapping-start': 'mapping_start', 'mapping-stop': 'mapping_stop',
              'localize': 'localization_start', 'navigation': 'navigation_start'}[args.command]
        request = {'request_id': 'cli-'+uuid.uuid4().hex}
        if args.command in ('localize', 'navigation'):
            request.update(map_id=args.map_id, map_revision=args.map_revision)
        value = client.call(op, request)
        if value.get('job_id'):
            job_id = value['job_id']
            print('job_id='+job_id, flush=True)
            until = time.monotonic()+120
            while value.get('state') not in ('SUCCEEDED', 'FAILED', 'REJECTED', 'ABORTED', 'CANCELED'):
                if time.monotonic() > until:
                    raise SystemExit('Operation continues; query with: ctl.sh job '+job_id)
                time.sleep(.5)
                value = client.call('job', {'job_id': job_id})
            if value.get('state') != 'SUCCEEDED':
                print(json.dumps(value, ensure_ascii=False, indent=2))
                raise SystemExit(1)
    print(json.dumps(value, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()

