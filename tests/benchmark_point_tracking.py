"""Offline path/actuator-lag stress benchmark. Never opens hardware ports."""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry,load_config
from car_base.operator import ManualSpeed
from car_base.point_goal import PointGoal,WheelTransitionGuard,load_point_config


class LaggedHardware(SimulatedHardware):
    def __init__(self,cfg,geometry,lag,right_gain):
        super().__init__(cfg,geometry)
        self.lag,self.right_gain=lag,right_gain
        self.target=[0,0]

    def set_rpm(self,rpm):
        self.target=[round(v) for v in rpm]
        return tuple(self.target)

    def advance(self,now):
        if self.last_time is not None:
            dt=now-self.last_time
            alpha=1 if not self.lag else 1-math.exp(-dt/self.lag)
            wanted=[self.target[0],self.target[1]*self.right_gain] if self.enabled else [0,0]
            self.rpm=[a+(b-a)*alpha for a,b in zip(self.rpm,wanted)]
        super().advance(now)

    def disable(self):
        self.target=[0,0]
        return super().disable()


def run_case(name,linear,angular,initial_yaw,lag,gain):
    cfg=load_config(ROOT/"config/base_controller.json")
    hw=LaggedHardware(cfg,Geometry.from_config(cfg),lag,gain)
    c=BaseController(cfg,hw,True);c.tick(0)
    # The initial encoder odometry frame is rotated, without moving real hardware.
    c.odom.yaw=c.odom.unwrapped_yaw=initial_yaw
    profile={"linear_accel_mps2":.12,"angular_accel_radps2":.4}
    goal=PointGoal(c.odom.snapshot(),{"x_m":.8,"y_m":0},ManualSpeed(linear,angular),load_point_config(),0,profile)
    guard=WheelTransitionGuard(Geometry.from_config(cfg))
    samples=[];completed=False;error=None
    for i in range(1,1801):
        now=i*.1
        try:v,w,done=goal.step(c.odom.snapshot(),now)
        except ValueError as exc:error=str(exc);break
        o=c.odom.snapshot()
        samples.append([now,o["x_m"],o["y_m"],o["yaw_rad"],v,w,goal.phase])
        if done:completed=True;c.request_stop(now);break
        v,w,guarding=guard.filter(v,w,c.snapshot(now),goal.phase,now)
        c.velocity(v,w,"benchmark",now,motion_profile=None if guarding else profile,continuation=i>1)
        c.tick(now)
        if c.state!="RUNNING":error=c.reason;break
    else:error="benchmark deadline"
    signs=[1 if p[2]>.002 else -1 if p[2]<-.002 else 0 for p in samples if p[6]=="drive"]
    signs=[v for v in signs if v]
    crossings=sum(a!=b for a,b in zip(signs,signs[1:]))
    return {"name":name,"completed":completed,"error":error,"duration_s":samples[-1][0] if samples else 0,
            "max_cross_track_m":max((abs(p[2]) for p in samples),default=0),
            "crossings_outside_2mm":crossings,"samples":samples}


def run():
    cases=[("low_ideal",.02,.08,.15,0,1),
           ("medium_ideal",.1,.3,.4,0,1),
           ("high_ideal",.2,.6,.6,0,1),
           ("medium_lag_150ms",.1,.3,.4,.15,1),
           ("high_lag_300ms",.2,.6,.6,.3,1),
           ("medium_lag_gain_mismatch",.1,.3,.4,.15,.98)]
    return {"simulation_only":True,"assumptions":"1 RPM command quantization; chosen actuator delays/gain stress, not identified hardware values",
            "cases":[run_case(*case) for case in cases]}


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--output",type=Path);args=parser.parse_args()
    result=run()
    if args.output:args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({**result,"cases":[{k:v for k,v in case.items() if k!="samples"} for case in result["cases"]]},ensure_ascii=False,indent=2))
