"""ROS topic/TF acceptance. Default uses simulated wheels; hardware option is READ ONLY.

Source /home/norco/ros2_humble_isolated/setup.bash before running on the board.
"""
import argparse
import datetime
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.ipc import Client


def run(hardware_observe=False, stamped=False, launch_wrappers=False):
    os.environ["ROS_DOMAIN_ID"] = "86"
    os.environ["ROS_LOCALHOST_ONLY"] = "1"
    import rclpy
    from rclpy.duration import Duration
    from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
    from geometry_msgs.msg import Twist, TwistStamped
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import JointState
    from tf2_msgs.msg import TFMessage
    from ament_index_python.packages import get_package_prefix

    mode = "hardware_observe" if hardware_observe else "simulated"
    suffix = "stamped" if stamped else "twist"
    directory = ROOT/"logs"/("ros2_"+mode+"_"+suffix)
    directory.mkdir(parents=True, exist_ok=True)
    result = {"time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "hardware_observe": hardware_observe, "simulated_wheels": not hardware_observe,
              "message_type": suffix, "launch_wrappers": launch_wrappers, "pass": False}
    (directory/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
    processes, handles = [], []
    client = node = None
    worker_pid = None

    def spawn(name, command):
        handle = (directory/(name+".log")).open("w")
        handles.append(handle)
        process = subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT)
        processes.append((name, process))
        return process

    def alive():
        for name, process in processes:
            if process.poll() is not None:
                raise RuntimeError(name+"进程提前退出："+(directory/(name+".log")).read_text()[-2500:])

    with tempfile.TemporaryDirectory(prefix="car_ros_") as temporary:
        tmp = Path(temporary)
        cfg = json.loads((ROOT/"config/base_controller.json").read_text())
        cfg["socket"] = str(tmp/"base.sock")
        cfg["navigation"]["cmd_vel_topic"] = "/car_acceptance/cmd_vel"
        cfg["navigation"]["odom_topic"] = "/car_acceptance/odom"
        config = tmp/"config.json"
        config.write_text(json.dumps(cfg))
        command = ["/usr/bin/python3", "-B", "-u", str(ROOT/"scripts/car_base_controller.py"),
                   "--config", str(config), "daemon", "--run-seconds", "60",
                   "--log", str(directory/"controller.jsonl")]
        command = ["sudo", "-n"]+command if hardware_observe else command+["--simulate", "--allow-motion"]
        worker = spawn("worker", command)
        try:
            end = time.monotonic()+6
            while worker_pid is None:
                alive()
                if time.monotonic() > end:
                    raise RuntimeError("底盘进程未就绪")
                for line in (directory/"worker.log").read_text().splitlines():
                    try:
                        event = json.loads(line)
                        if event.get("event") == "ready": worker_pid = event["pid"]
                    except ValueError:
                        pass
                time.sleep(0.05)
            client = Client(cfg["socket"])
            initial = client.call("status")
            assert initial["process_id"] == worker_pid
            bridge_command = (["bash", str(ROOT/"scripts/start_base_ros2.sh")] if launch_wrappers else
                              [sys.executable, "-B", "-u", str(ROOT/"scripts/car_base_ros2.py")])
            spawn("bridge", bridge_command+["--ros-args", "-p", "config:="+str(config),
                                             "-p", "enable_stamped_cmd_vel:="+("true" if stamped else "false")])
            urdf = ROOT/"models/h7_10/navigation/h7_10_navigation.urdf"
            params = tmp/"description.yaml"
            params.write_text("/**:\n  ros__parameters:\n    robot_description: |\n"+
                              "\n".join("      "+line for line in urdf.read_text().splitlines())+"\n")
            executable = Path(get_package_prefix("robot_state_publisher"))/"lib/robot_state_publisher/robot_state_publisher"
            spawn("robot_state_publisher", ["bash", str(ROOT/"scripts/start_robot_description.sh")] if launch_wrappers else
                  [str(executable), "--ros-args", "--params-file", str(params)])
            rclpy.init(args=[])
            node = rclpy.create_node("car_interface_acceptance")
            received = {"odom": [], "joints": [], "odom_tf": 0, "wheel_tf": 0, "base_static_tf": 0}

            def on_tf(message):
                for tf in message.transforms:
                    if tf.header.frame_id == "odom" and tf.child_frame_id == "base_footprint": received["odom_tf"] += 1
                    if tf.header.frame_id == "base_link" and tf.child_frame_id == "L-name-DLL": received["wheel_tf"] += 1

            def on_static(message):
                for tf in message.transforms:
                    if tf.header.frame_id == "base_footprint" and tf.child_frame_id == "base_link": received["base_static_tf"] += 1

            node.create_subscription(Odometry, cfg["navigation"]["odom_topic"], lambda msg: received["odom"].append(msg), 10)
            node.create_subscription(JointState, "/joint_states", lambda msg: received["joints"].append(msg), 10)
            node.create_subscription(TFMessage, "/tf", on_tf, 10)
            qos = QoSProfile(depth=10, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
            node.create_subscription(TFMessage, "/tf_static", on_static, qos)
            publisher = node.create_publisher(TwistStamped if stamped else Twist, cfg["navigation"]["cmd_vel_topic"], 10)

            def spin_for(seconds):
                end = time.monotonic()+seconds
                while time.monotonic() < end:
                    alive()
                    rclpy.spin_once(node, timeout_sec=0.03)

            def publish(v, w, age=0.0, frame="base_footprint"):
                msg = TwistStamped() if stamped else Twist()
                twist = msg.twist if stamped else msg
                if stamped:
                    msg.header.frame_id = frame
                    msg.header.stamp = (node.get_clock().now()-Duration(seconds=age)).to_msg()
                twist.linear.x, twist.angular.z = float(v), float(w)
                publisher.publish(msg)

            end = time.monotonic()+18
            while not all([received["odom"], received["joints"], received["odom_tf"],
                           received["wheel_tf"], received["base_static_tf"]]):
                if time.monotonic() > end:
                    raise RuntimeError("未收到完整ROS/TF链："+str({k:len(v) if isinstance(v,list) else v for k,v in received.items()}))
                spin_for(0.1)
            end = time.monotonic()+1
            while time.monotonic() < end:
                publish(0.03, 0.1)
                spin_for(0.08)
                if hardware_observe:
                    s = client.call("status")
                    assert not s["enabled"] and s["state"] == "DISABLED"
            if not hardware_observe:
                moving = client.call("status")
                assert moving["state"] == "RUNNING" and moving["odometry"]["x_m"] > 0.001
                result["simulated_motion_odometry"] = moving["odometry"]
            spin_for(1.5)
            stopped = client.call("status")
            assert stopped["state"] == "DISABLED" and not stopped["enabled"]
            assert stopped["physical_target_rpm"] == [0, 0]
            if stamped:
                for kwargs in [{"age":1.0}, {"frame":"map"}, {"age":-1.0}]:
                    publish(0.03, 0, **kwargs)
                    spin_for(0.35)
                    s = client.call("status")
                    assert s["state"] == "DISABLED" and not s["enabled"]
                result["stale_future_wrong_frame_rejected"] = True
            msg = received["odom"][-1]
            assert msg.header.frame_id == "odom" and msg.child_frame_id == "base_footprint"
            q = msg.pose.pose.orientation
            assert abs(q.x*q.x+q.y*q.y+q.z*q.z+q.w*q.w-1) < 1e-6
            result["messages"] = {k:len(v) if isinstance(v,list) else v for k,v in received.items()}
            result["final_status"] = stopped
        except BaseException as error:
            result["error"] = str(error)
            raise
        finally:
            for name, process in reversed(processes):
                if name == "worker": continue
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    try: process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.terminate(); process.wait(timeout=3)
            if client:
                try:
                    if worker.poll() is None and client.call("status")["process_id"] == worker_pid:
                        client.call("shutdown")
                finally:
                    client.__exit__(None,None,None)
            if worker.poll() is None:
                worker.wait(timeout=6)
            if node:
                node.destroy_node()
                if rclpy.ok(): rclpy.shutdown()
            for handle in handles: handle.close()
            result["pass"] = "error" not in result
            (directory/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hardware-observe",action="store_true")
    parser.add_argument("--stamped",action="store_true")
    parser.add_argument("--launch-wrappers",action="store_true",help="使用交付的两个启动脚本")
    args=parser.parse_args()
    run(args.hardware_observe,args.stamped,args.launch_wrappers)
