#!/usr/bin/env python3
"""Launch SLAM only in isolated domains 91/92, never the live robot domain."""
import os,sys,subprocess,signal,json
from pathlib import Path
root=Path('/home/norco/algorithm_ws');capture=Path(sys.argv[1]).resolve()
for name,domain,loop in [('loop_on','91','true'),('loop_off','92','false')]:
 env=os.environ.copy();env.update(ROS_DOMAIN_ID=domain,ROS_LOCALHOST_ONLY='1',H7_OFFLINE_TEST='1')
 out=capture/name;out.mkdir(exist_ok=False)
 guard="import rclpy,time; rclpy.init();n=rclpy.create_node('h7_isolation_check');end=time.monotonic()+2\nwhile time.monotonic()<end:rclpy.spin_once(n,timeout_sec=.05)\nnames=set(n.get_node_names())-{n.get_name()};assert not {x for x in names if not x.startswith('_ros2cli')},names;n.destroy_node();rclpy.shutdown()"
 subprocess.run(['/usr/bin/python3','-c',guard],env=env,check=True)
 args=[str(root/'install/slam_toolbox/lib/slam_toolbox/async_slam_toolbox_node'),'--ros-args','-r','__node:=slam_toolbox','--params-file',str(root/'install/slam_toolbox/share/slam_toolbox/config/mapper_params_online_async.yaml'),'--params-file',str(root/'src/bringup/h7_platform_bringup/config/mapping/slam.yaml'),'-p','use_sim_time:=true','-p','do_loop_closing:='+loop]
 print('REPLAY_STARTED',name,'domain',domain,flush=True)
 with (out/'slam.log').open('w') as log:
  slam=subprocess.Popen(args,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  try:
   result=subprocess.run(['/usr/bin/python3',str(root/'scripts/platform/replay_turn.py'),'--input',str(capture/'capture.npz'),'--output',str(out),'--rate','2.0'],env=env,timeout=150)
   if result.returncode:raise RuntimeError('Replay failed: '+name)
  finally:
   if slam.poll() is None:
    os.killpg(slam.pid,signal.SIGINT)
    try:slam.wait(timeout=10)
    except subprocess.TimeoutExpired:os.killpg(slam.pid,signal.SIGTERM);slam.wait(timeout=5)
 print('REPLAY_FINISHED',name,flush=True)
