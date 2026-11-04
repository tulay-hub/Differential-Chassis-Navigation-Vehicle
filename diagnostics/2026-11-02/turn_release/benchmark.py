"""Deterministic command-ramp comparison; never opens a real port."""
import json,sys,math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry,load_config

def run(v,w):
 cfg=load_config(ROOT/'config/base_controller.json');g=Geometry.from_config(cfg)
 h=SimulatedHardware(cfg,g);c=BaseController(cfg,h,True);c.tick(0);now=0
 p={'linear_accel_mps2':.12,'angular_accel_radps2':.4}
 c.velocity(v,w,'sim',.001,motion_profile=p,manual_rearm=True)
 for _ in range(50):
  now=round(now+.1,6);c.heartbeat('sim',now);c.tick(now)
 initial_w=g.body_velocity(*h.rpm)[1];yaw=c.odom.unwrapped_yaw;settled=None
 c.velocity(v,0,'sim',now+.001,continuation=True,motion_profile=p,manual_rearm=True)
 for step in range(1,51):
  now=round(now+.1,6);c.heartbeat('sim',now);c.tick(now)
  if settled is None and abs(g.body_velocity(*h.rpm)[1])<.001:settled=round(step*.1,3)
 return {'linear_mps':v,'requested_turn_radps':w,'initial_turn_radps':initial_w,'wheel_targets_equal_after_s':settled,'residual_yaw_deg':(c.odom.unwrapped_yaw-yaw)*180/math.pi}
if __name__=='__main__':
 result={'medium_left':run(.13,.4),'medium_right':run(.13,-.4),'high_left':run(.25,.7),'simulated_only':True}
 output=json.dumps(result,ensure_ascii=False,indent=2)+'\n'
 if len(sys.argv)>1:Path(sys.argv[1]).write_text(output)
 print(output)
