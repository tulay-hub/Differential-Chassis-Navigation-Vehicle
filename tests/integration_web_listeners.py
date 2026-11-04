"""Verify explicit LAN listeners share authentication and exclusive control; no movement."""
import json
import http.cookiejar
import socket
import urllib.request
from web_test_support import Simulation
from integration_web_control import Browser
from car_base.ipc import Client

with socket.socket() as reservation:
    reservation.bind(("127.0.0.1",0))
    port=reservation.getsockname()[1]
with Simulation(port,hosts=["127.0.0.1","127.0.0.2"]) as sim,Client(sim.cfg["socket"]) as observer:
    second="http://127.0.0.2:"+str(sim.port)
    # Disable environment HTTP proxies for the loopback alias.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(second+"/",timeout=3) as response:
        assert response.status==200
    a,b=Browser(sim.url),Browser(second)
    b.http=urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    a.login(sim.password);b.login(sim.password)
    code,grant=a.call("/api/control/acquire",{})
    assert code==200
    assert b.call("/api/control/acquire",{})[0]==400
    assert a.call("/api/control/release",{"lease":grant["lease"]})[0]==200
    assert observer.call("status")["state"]=="DISABLED"
    assert not observer.call("status")["enabled"]
print(json.dumps({"multi_listener":"PASS","shared_exclusive_control":True,"no_movement":True}))

with Simulation(hosts=["192.0.2.111","127.0.0.1"]) as sim:
    with urllib.request.urlopen(sim.url+"/",timeout=3) as response:
        assert response.status==200
print(json.dumps({"missing_interface_does_not_block_other_listener":"PASS"}))
