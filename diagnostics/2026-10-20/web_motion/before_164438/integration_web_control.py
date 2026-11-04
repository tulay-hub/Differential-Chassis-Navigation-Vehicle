"""HTTP/browser protocol acceptance against simulated wheels only."""
import http.cookiejar
import json
from pathlib import Path
import signal
import sys
import time
import urllib.error
import urllib.request
from web_test_support import ROOT, Simulation
from integration_base_ipc import wait_idle
from car_base.ipc import Client


class Browser:
    def __init__(self, url):
        self.url = url
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = None

    def call(self, path, body=None, origin=None):
        headers = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps({"csrf": self.csrf, **body}).encode()
        else:
            data = None
        if origin:
            headers["Origin"] = origin
        request = urllib.request.Request(self.url+path, data=data, headers=headers)
        try:
            with self.http.open(request, timeout=4) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def login(self, password):
        code, value = self.call("/api/login", {"username": "norco", "password": password})
        assert code == 200, value
        self.csrf = value["csrf"]


def run():
    events = []
    with Simulation() as sim, Client(sim.cfg["socket"]) as observer:
        a, b = Browser(sim.url), Browser(sim.url)
        assert a.call("/api/status")[0] == 401
        assert a.call("/api/login", {"username": "norco", "password": "incorrect"})[0] == 400
        a.login(sim.password)
        b.login(sim.password)
        assert a.call("/api/control/stop", {"csrf": "invalid"})[0] == 403
        assert a.call("/api/control/stop", {}, origin="http://other.example")[0] == 403
        assert observer.call("status")["state"] == "DISABLED"
        events.append({"authentication_csrf_origin_no_motion": "PASS"})

        code, grant = a.call("/api/control/acquire", {})
        assert code == 200, grant
        assert b.call("/api/control/acquire", {})[0] == 400
        payload = {**grant, "action": "forward", "linear_mps": 0.1, "angular_radps": 0.3,
                   "linear_accel_mps2": 0.12, "angular_accel_radps2": 0.4}
        end = time.monotonic()+0.8
        while time.monotonic()<end:
            code, reply = a.call("/api/control/command", payload)
            assert code == 200, reply
            payload["token"] = reply["token"]
            time.sleep(0.065)
        moving = observer.call("status")
        assert moving["enabled"] and moving["odometry"]["x_m"] > 0.01
        assert moving["motion_profile"]["linear_accel_mps2"] == 0.12
        code, viewed = a.call("/api/status")
        assert code == 200 and len(viewed["trail"]) > 1
        events.append({"live_velocity_acceleration_odometry_and_exclusive_owner": "PASS"})

        wait_idle(observer)
        assert a.call("/api/control/command", payload)[0] == 400
        assert observer.call("status")["state"] == "DISABLED"
        events.append({"browser_heartbeat_silence_stops_old_motion_cannot_resume": "PASS"})

        code, grant = a.call("/api/control/acquire", {})
        assert code == 200, grant
        assert a.call("/api/control/release", {"lease": grant["lease"]})[0] == 200
        late = {**payload, **grant}
        assert a.call("/api/control/command", late)[0] == 400
        assert observer.call("status")["state"] == "DISABLED"
        events.append({"release_before_first_command_rejects_late_start": "PASS"})

        code, grant = a.call("/api/control/acquire", {})
        assert code == 200, grant
        sent = {**payload, **grant}
        assert a.call("/api/control/command", sent)[0] == 200
        assert a.call("/api/control/command", sent)[0] == 400
        wait_idle(observer)
        events.append({"replayed_command_token_rejected_and_stopped": "PASS"})

        code, grant = a.call("/api/control/acquire", {})
        assert code == 200, grant
        sent = {**payload, **grant}
        code, reply = a.call("/api/control/command", sent)
        assert code == 200, reply
        observer.call("stop")
        sent["token"] = reply["token"]
        assert a.call("/api/control/command", sent)[0] == 400
        wait_idle(observer)
        events.append({"external_stop_cannot_be_overridden_by_continuation": "PASS"})

        code, grant = a.call("/api/control/acquire", {})
        assert code == 200, grant
        sent = {**payload, **grant}
        code, reply = a.call("/api/control/command", sent)
        assert code == 200, reply
        sim.web.send_signal(signal.SIGSTOP)
        try:
            wait_idle(observer)
        finally:
            sim.web.send_signal(signal.SIGCONT)
        sent["token"] = reply["token"]
        assert a.call("/api/control/command", sent)[0] == 400
        assert observer.call("status")["state"] == "DISABLED"
        events.append({"frozen_web_server_base_watchdog_stops": "PASS"})

        assert a.call("/api/control/estop", {})[0] == 200
        assert observer.call("status")["state"] == "ESTOP"
        assert a.call("/api/control/acquire", {})[0] == 400
        time.sleep(0.2)
        assert a.call("/api/control/reset", {})[0] == 200
        assert observer.call("status")["state"] == "DISABLED"
        events.append({"software_estop_latches_and_explicit_reset_does_not_move": "PASS"})

        _, grant = a.call("/api/control/acquire", {})
        invalid = {**payload, **grant, "linear_mps": 9}
        assert a.call("/api/control/command", invalid)[0] == 400
        assert observer.call("status")["state"] == "DISABLED"
        events.append({"overlimit_request_rejected_without_movement": "PASS"})

        _, grant = a.call("/api/control/acquire", {})
        sent = {**payload, **grant}
        assert a.call("/api/control/command", sent)[0] == 200
        assert a.call("/api/logout", {})[0] == 200
        wait_idle(observer)
        assert a.call("/api/status")[0] == 401
        events.append({"logout_releases_control_and_stops": "PASS"})

    print(json.dumps({"integration": "PASS", "simulation_only": True, "events": events}, ensure_ascii=False))


if __name__ == "__main__":
    run()
