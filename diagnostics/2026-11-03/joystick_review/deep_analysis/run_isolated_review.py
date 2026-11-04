"""Review reference code without network, physical input, GUI or subprocesses."""
import sys,json,unittest,threading,math
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[4]
REFERENCE=ROOT/'Joystick_Controller'
OUT=Path(__file__).resolve().parent

def deny_external(event,args):
    if event in ('socket.connect','socket.bind','subprocess.Popen'):
        raise RuntimeError('Isolated review prohibits external access: '+event)
    if event=='open' and args and isinstance(args[0],str) and args[0].startswith(('/dev/input/','/dev/tty','/dev/hidraw')):
        raise RuntimeError('Isolated review prohibits hardware access')
sys.addaudithook(deny_external);sys.path.insert(0,str(REFERENCE))

suite=unittest.defaultTestLoader.discover(str(REFERENCE/'tests'),pattern='test_*.py')
with (OUT/'reference_tests.log').open('w') as log:
    result=unittest.TextTestRunner(stream=log,verbosity=1).run(suite)
assert result.wasSuccessful(), 'Reference tests failed; read reference_tests.log'

import joystick_controller_ui as ui
from joystick_controller_demo import AppConfig,RobotConfig
from joystick_core import MotionCommand,rate_limit_axis,VelocityPlanner,JoystickState,control_with_default_profile_limits
from demo_mode import PatrolController,DemoPoi,Pose2D
from virtual_track import TrackDraft,Point2D
findings=[]
# A transport model where an already-dispatched velocity arrives after stop.
started=threading.Event();release=threading.Event();applied=[]
class BlockingController:
    def __init__(self,config):pass
    def send_velocity(self,command,**kw):
        started.set()
        if not release.wait(2):raise RuntimeError('Test synchronization failed')
        applied.append('old_velocity');return True
    def stop(self):applied.append('stop');return True
with patch.object(ui,'HttpMotionController',BlockingController):
    sender=ui.UiMotionController(AppConfig(robot=RobotConfig(transport='http')),lambda event:None)
    try:
        sender.send_velocity(MotionCommand(vx=.2));assert started.wait(1)
        sender.stop();release.set();sender._worker.join(.05)
    finally:
        release.set();sender.close();sender._worker.join(1)
assert applied==['stop','old_velocity'],applied
findings.append({'case':'inflight_velocity_after_stop','observed':applied,'boundary':'Simulated transport ordering; physical robot response not tested'})
# Explicit failed action accepted by a distance-only fallback despite opposite yaw.
class FailedNearClient:
    def get_action(self,identity):return {'state':{'status':4,'result':-1}}
    def get_pose(self):return Pose2D(0.,0.,0.)
patrol=PatrolController(lambda:None,lambda state:None,lambda text:None)
accepted=patrol.wait_action_done(FailedNearClient(),1,DemoPoi('point','target',Pose2D(.25,0.,math.pi)))
assert accepted is True
findings.append({'case':'failed_action_promoted_by_distance','accepted':accepted,'distance_m':.25,'yaw_error_rad':math.pi,'fallback_tolerance_m':.3})
# Input polling exception stops the UI scheduler, but does not call stop here.
stops=[]
class BrokenDevice:
    def poll(self,timeout):raise EOFError('simulated disconnect')
fake=SimpleNamespace(running=True,config=object(),device=BrokenDevice(),motion_controller=SimpleNamespace(stop=lambda:stops.append(True)),state=object(),logic=object(),planner=object(),_append_log=lambda x:None,status_var=SimpleNamespace(set=lambda x:None),after=lambda *args:None,_poll_controller=lambda:None)
ui.JoystickControllerApp._poll_controller(fake)
assert fake.running is False and not stops
findings.append({'case':'input_error_no_immediate_stop_call','running_after':fake.running,'stop_calls':len(stops)})
# Direction reversal resets the previous command before limiting the new side.
value=rate_limit_axis(.5,-.5,1.,2.,.02,.02)
assert abs(value-.5)>2.*.02
findings.append({'case':'reversal_bypasses_continuous_slew_bound','before':.5,'after':value,'dt_s':.02,'observed_delta':abs(value-.5),'configured_decel_delta':.04})
# Float conversion alone accepts NaN, which reaches the command JSON.
config=AppConfig();control=control_with_default_profile_limits(config.control,float('nan'),.3,.6)
command=VelocityPlanner(replace(config,control=control)).update(JoystickState(axes={1:-1.,0:0.,2:0.}),True)
wire=json.dumps(command.to_manual_action_payload());assert 'NaN' in wire
findings.append({'case':'nonfinite_speed_propagates_to_payload','json_contains_nan':True})
# Bezier control points are present but their coordinates are not checked finite.
draft=TrackDraft(alias='curve',start=Point2D(0,0),end=Point2D(1,0),curve_type=1,control_point1=Point2D(float('nan'),0),control_point2=Point2D(.7,0))
draft.validate()
findings.append({'case':'nonfinite_bezier_control_point_passes_validation','validation_accepted':True})
report={'reference_tests':result.testsRun,'reference_tests_passed':True,'simulated_findings':findings,'network_hardware_subprocess_blocked':True,'gui_mainloop_started':False,'reference_source_modified':False}
(OUT/'probe_results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(report,ensure_ascii=False))
