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
            if path=="/api/control/acquire" and ("target" in body or "route" in body):
                # Existing watchdog regression scenarios deliberately use 1s.
                body={"supervision_timeout_s":1.0,**body}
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

        for duration in (0, -1, 11, True, "2"):
            assert a.call("/api/control/acquire", {"duration_s": duration})[0] == 400
        assert observer.call("status")["state"] == "DISABLED"
        _, grant = a.call("/api/control/acquire", {"duration_s": 0.35})
        sent = {**payload, **grant}
        deadline = time.monotonic()+1.2
        accepted = 0
        while time.monotonic()<deadline:
            code, reply = a.call("/api/control/command", sent)
            if code != 200:
                break
            accepted += 1
            sent["token"] = reply["token"]
            time.sleep(0.04)
        assert accepted >= 2 and code == 400, (accepted, reply)
        wait_idle(observer)
        assert a.call("/api/control/command", sent)[0] == 400
        events.append({"timed_deadline_stops_even_when_fresh_commands_continue": "PASS"})

        _, grant = a.call("/api/control/acquire", {})
        sent = {**payload, **grant}
        for _ in range(5):
            _, reply = a.call("/api/control/command", sent)
            sent["token"] = reply["token"]
            time.sleep(0.06)
        assert a.call("/api/control/release", {"lease": grant["lease"]})[0] == 200
        code, waiting = a.call("/api/control/acquire", {})
        assert code == 200 and waiting.get("waiting") and "lease" not in waiting, waiting
        wait_idle(observer)
        events.append({"acquire_during_stopping_returns_wait_without_motion_or_reservation": "PASS"})

        odom = observer.call("status")["odometry"]
        too_far = {"x_m": odom["x_m"]+2, "y_m": odom["y_m"]}
        assert a.call("/api/control/acquire", {"target": too_far})[0] == 400
        assert a.call("/api/control/acquire", {"target": {"x_m": 0, "y_m": True}})[0] == 400
        assert a.call("/api/control/acquire", {"target": too_far, "duration_s": 2})[0] == 400
        events.append({"invalid_or_out_of_range_point_rejected_without_movement": "PASS"})

        target = {"x_m": odom["x_m"]+0.07, "y_m": odom["y_m"]}
        code, grant = a.call("/api/control/acquire", {"target": target})
        assert code == 200, grant
        assert not observer.call("status")["enabled"]
        start_payload={**payload,**grant,"sequence":0}
        code, reply=a.call("/api/control/point_start",start_payload)
        assert code==200,reply
        # Duplicate start is an acknowledgement, never a new goal.
        assert a.call("/api/control/point_start",start_payload)[0]==200
        deadline=time.monotonic()+6
        sequence=0
        while time.monotonic()<deadline:
            sequence+=1
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence})
            assert code==200,reply
            if reply["point"]["state"]=="completed":break
            time.sleep(.32)
        assert reply["point"]["state"]=="completed",reply
        wait_idle(observer)
        final=observer.call("status")["odometry"]
        assert abs(final["x_m"]-target["x_m"])<.025,(final,target)
        assert a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence+1})[1]["point"]["state"]=="completed"
        assert observer.call("status")["state"]=="DISABLED"
        events.append({"local_point_arrives_despite_320ms_supervision_intervals_and_never_restarts":"PASS"})

        odom=observer.call("status")["odometry"]
        target={"x_m":odom["x_m"]+.4,"y_m":odom["y_m"]}
        _,grant=a.call("/api/control/acquire",{"target":target})
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0})[0]==200
        for sequence in range(1,5):
            time.sleep(.35)
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence})
            assert code==200 and reply["point"]["state"]=="running",reply
            assert observer.call("status")["state"]=="RUNNING"
        time.sleep(1.15)
        wait_idle(observer)
        code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":99})
        assert code==200 and reply["point"]["state"]=="cancelled",reply
        assert "监督" in reply["point"]["reason"]
        assert observer.call("status")["state"]=="DISABLED"
        events.append({"point_350ms_jitter_continues_but_1s_silence_cancels_without_restart":"PASS"})

        odom=observer.call("status")["odometry"]
        _,grant=a.call("/api/control/acquire",{"target":{"x_m":odom["x_m"]+.4,"y_m":odom["y_m"]}})
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0})[0]==200
        for _ in range(7):
            time.sleep(.2)
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":0})
            assert code==200
        wait_idle(observer)
        assert reply["point"]["state"]=="cancelled",reply
        events.append({"duplicate_supervision_packets_cannot_keep_point_alive":"PASS"})

        odom=observer.call("status")["odometry"]
        _,grant=a.call("/api/control/acquire",{"target":{"x_m":odom["x_m"]+.4,"y_m":odom["y_m"]}})
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0})[0]==200
        time.sleep(.25)
        observer.call("stop")
        time.sleep(.15)
        code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":1})
        assert code==200 and reply["point"]["state"]=="cancelled",reply
        wait_idle(observer)
        events.append({"external_stop_cancels_onboard_point_and_supervision_cannot_override":"PASS"})

        odom=observer.call("status")["odometry"]
        target={"x_m":odom["x_m"]+.08,"y_m":odom["y_m"]+.06}
        _,grant=a.call("/api/control/acquire",{"target":target})
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0,"angular_radps":.6})[0]==200
        deadline=time.monotonic()+9
        sequence=0
        while time.monotonic()<deadline:
            sequence+=1
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence})
            assert code==200,reply
            if reply["point"]["state"]!="running":break
            time.sleep(.18)
        assert reply["point"]["state"]=="completed",reply
        wait_idle(observer)
        final=observer.call("status")["odometry"]
        import math
        assert math.hypot(final["x_m"]-target["x_m"],final["y_m"]-target["y_m"])<.025,(final,target)
        events.append({"turn_then_approach_reaches_off_axis_target":"PASS"})

        odom=observer.call("status")["odometry"]
        _,grant=a.call("/api/control/acquire",{"target":{"x_m":odom["x_m"]+.3,"y_m":odom["y_m"]}})
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0})[0]==200
        time.sleep(.25)
        sim.web.send_signal(signal.SIGSTOP)
        try:wait_idle(observer)
        finally:sim.web.send_signal(signal.SIGCONT)
        code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":1})
        assert code==200 and reply["point"]["state"]=="cancelled",reply
        assert observer.call("status")["state"]=="DISABLED"
        events.append({"frozen_point_executor_base_watchdog_stops_and_no_resume":"PASS"})

        # A heading-free target behind the car reverses without a half-turn.
        odom=observer.call("status")["odometry"]
        initial_yaw=odom["yaw_rad"]
        target={"x_m":odom["x_m"]-.08*math.cos(initial_yaw),
                "y_m":odom["y_m"]-.08*math.sin(initial_yaw)}
        code,grant=a.call("/api/control/acquire",{"target":target})
        assert code==200,grant
        code,reply=a.call("/api/control/point_start",{**payload,**grant,"sequence":0,"linear_mps":.1})
        assert code==200 and reply["point"]["travel_direction"]=="reverse",reply
        deadline=time.monotonic()+8;sequence=0;phases=set();reverse_seen=False
        while time.monotonic()<deadline:
            time.sleep(.12);sequence+=1
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence})
            assert code==200,reply
            phases.add(reply["point"]["phase"])
            rpm=reply.get("status",{}).get("physical_target_rpm",[0,0])
            reverse_seen=reverse_seen or sum(rpm)<0
            if reply["point"]["state"]!="running":break
        assert reply["point"]["state"]=="completed" and reverse_seen,reply
        assert "final_turn" not in phases and "turn" not in phases,phases
        wait_idle(observer)
        final=observer.call("status")["odometry"]
        assert math.hypot(final["x_m"]-target["x_m"],final["y_m"]-target["y_m"])<.025
        assert abs(math.atan2(math.sin(final["yaw_rad"]-initial_yaw),math.cos(final["yaw_rad"]-initial_yaw)))<.03
        events.append({"position_only_target_behind_reverses_and_stops_without_turning":"PASS"})

        # The per-task setting survives >1s and later expires at its chosen 3s.
        odom=observer.call("status")["odometry"]
        target={"x_m":odom["x_m"]+.6*math.cos(odom["yaw_rad"]),
                "y_m":odom["y_m"]+.6*math.sin(odom["yaw_rad"])}
        code,grant=a.call("/api/control/acquire",{"target":target,"supervision_timeout_s":3})
        assert code==200 and grant["supervision_timeout_s"]==3,grant
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0,"linear_mps":.02})[0]==200
        time.sleep(1.3)
        code,view=a.call("/api/status")
        assert code==200 and view["point"]["state"]=="running",view
        assert view["point"]["supervision_timeout_s"]==3
        assert a.call("/api/control/point_heartbeat",{**grant,"sequence":1})[0]==200
        time.sleep(3.2);wait_idle(observer)
        code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":2})
        assert code==200 and reply["point"]["state"]=="cancelled",reply
        assert "3秒" in reply["point"]["reason"],reply
        events.append({"configured_3s_supervision_survives_1s_and_expires_without_resume":"PASS"})

        # Position plus final heading: translate first, then turn in place.
        odom=observer.call("status")["odometry"]
        final_yaw=math.atan2(math.sin(odom["yaw_rad"]+.65),math.cos(odom["yaw_rad"]+.65))
        target={"x_m":odom["x_m"]+.07*math.cos(odom["yaw_rad"]),
                "y_m":odom["y_m"]+.07*math.sin(odom["yaw_rad"]),"yaw_rad":final_yaw}
        _,grant=a.call("/api/control/acquire",{"target":target})
        code,reply=a.call("/api/control/point_start",{**payload,**grant,"sequence":0,"angular_radps":.6})
        assert code==200,reply
        deadline=time.monotonic()+10;sequence=0;phases=set()
        while time.monotonic()<deadline:
            sequence+=1
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence})
            assert code==200,reply
            phases.add(reply["point"]["phase"])
            if reply["point"]["state"]!="running":break
            time.sleep(.12)
        assert reply["point"]["state"]=="completed",reply
        assert "final_turn" in phases,phases
        wait_idle(observer)
        final=observer.call("status")["odometry"]
        assert math.hypot(final["x_m"]-target["x_m"],final["y_m"]-target["y_m"])<.025,(final,target)
        assert abs(math.atan2(math.sin(final["yaw_rad"]-final_yaw),math.cos(final["yaw_rad"]-final_yaw)))<.07,(final,target)
        events.append({"point_reaches_position_then_requested_final_heading":"PASS"})

        # A target at the current position can request orientation only.
        odom=observer.call("status")["odometry"]
        target={"x_m":odom["x_m"],"y_m":odom["y_m"],
                "yaw_rad":math.atan2(math.sin(odom["yaw_rad"]-.4),math.cos(odom["yaw_rad"]-.4))}
        code,grant=a.call("/api/control/acquire",{"target":target})
        assert code==200,grant
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0,"angular_radps":.6})[0]==200
        deadline=time.monotonic()+7;sequence=0
        while time.monotonic()<deadline:
            sequence+=1
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence})
            assert code==200,reply
            if reply["point"]["state"]!="running":break
            time.sleep(.12)
        assert reply["point"]["state"]=="completed",reply
        wait_idle(observer)
        final=observer.call("status")["odometry"]
        assert math.hypot(final["x_m"]-target["x_m"],final["y_m"]-target["y_m"])<.025
        assert abs(math.atan2(math.sin(final["yaw_rad"]-target["yaw_rad"]),math.cos(final["yaw_rad"]-target["yaw_rad"])))<.07
        assert a.call("/api/control/acquire",{"target":{**target,"yaw_rad":4}})[0]==400
        assert a.call("/api/control/acquire",{"target":{**target,"yaw_rad":True}})[0]==400
        events.append({"heading_only_goal_and_angle_validation":"PASS"})

        odom=observer.call("status")["odometry"]
        ux,uy=math.cos(odom["yaw_rad"]),math.sin(odom["yaw_rad"])
        route=[{"x_m":odom["x_m"]+length*ux,"y_m":odom["y_m"]+length*uy} for length in (.05,.10)]
        assert a.call("/api/control/acquire",{"route":route,"loops":True})[0]==400
        assert a.call("/api/control/acquire",{"route":route*11,"loops":1})[0]==400
        code,grant=a.call("/api/control/acquire",{"route":route,"loops":1})
        assert code==200,grant
        assert not observer.call("status")["enabled"]
        assert b.call("/api/control/acquire",{})[0]==400
        assert a.call("/api/control/point_start",{**payload,**grant,"sequence":0})[0]==200
        deadline=time.monotonic()+8;sequence=0;indices=set()
        while time.monotonic()<deadline:
            sequence+=1
            code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence})
            assert code==200,reply
            indices.add(reply["point"]["route"]["index"])
            if reply["point"]["state"]!="running":break
            time.sleep(.12)
        assert reply["point"]["state"]=="completed",reply
        assert indices=={1,2},indices
        wait_idle(observer)
        assert a.call("/api/control/point_heartbeat",{**grant,"sequence":sequence+1})[1]["point"]["state"]=="completed"
        events.append({"multi_point_route_visits_each_point_and_finishes_without_replay":"PASS"})

        odom=observer.call("status")["odometry"]
        ux,uy=math.cos(odom["yaw_rad"]),math.sin(odom["yaw_rad"])
        route=[{"x_m":odom["x_m"]+length*ux,"y_m":odom["y_m"]+length*uy} for length in (.06,.12)]
        _,grant=a.call("/api/control/acquire",{"route":route,"loops":0})
        code,reply=a.call("/api/control/point_start",{**payload,**grant,"sequence":0})
        assert code==200 and reply["point"]["remaining_s"] is None,reply
        time.sleep(.25)
        observer.call("stop");time.sleep(.15)
        code,reply=a.call("/api/control/point_heartbeat",{**grant,"sequence":1})
        assert code==200 and reply["point"]["state"]=="cancelled",reply
        wait_idle(observer)
        assert a.call("/api/control/point_heartbeat",{**grant,"sequence":2})[1]["point"]["state"]=="cancelled"
        events.append({"continuous_route_external_stop_cancels_and_heartbeat_cannot_resume":"PASS"})

        # HTTP/1.1 should reuse the same TCP connection instead of reconnecting each pulse.
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", sim.port, timeout=3)
        connection.request("GET", "/style.css")
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        first_socket = connection.sock
        assert first_socket is not None
        connection.request("GET", "/app.js")
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        assert connection.sock is first_socket
        connection.close()
        events.append({"http_connection_reused_for_low_latency": "PASS"})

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
