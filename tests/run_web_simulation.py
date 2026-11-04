"""Persistent browser demo using only simulated encoders."""
import argparse
import json
import time
from web_test_support import Simulation

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--port", type=int, default=18780)
args = parser.parse_args()
with Simulation(args.port) as sim:
    print(json.dumps({"url": sim.url, "username": "norco", "password": sim.password,
                      "simulation_only": True}), flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
