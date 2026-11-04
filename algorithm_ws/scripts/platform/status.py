#!/usr/bin/env python3
"""Report platform state through the same socket used by the web backend."""
import json
from car_base.h7_gateway_client import GatewayClient

print(json.dumps(GatewayClient().call('status'), ensure_ascii=False, indent=2))

