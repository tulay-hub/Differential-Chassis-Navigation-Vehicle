#!/usr/bin/env python3
"""Run the managed H7 ROS 2 gateway; HTTP never imports rclpy."""
import argparse
import json
from pathlib import Path
import signal
import sys
import threading

ROOT=Path(__import__("os").environ.get("H7_CAR_ROOT","/home/norco/car_controller"))
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--runtime',default='/run/h7-web-gateway')
    parser.add_argument('--navigation-cache',default='/run/norco-navigation-view')
    parser.add_argument('--map-store',default=str(ROOT/'data/map_workspace'))
    parser.add_argument('--export-directory',default=str(ROOT/'../algorithm_ws/data/maps'))
    parser.add_argument('--job-db',default=str(ROOT/'data/h7_gateway/jobs.sqlite3'))
    parser.add_argument('--log-directory',default=str(ROOT/'logs/h7_gateway'))
    parser.add_argument('--config',default=str(ROOT/'config/base_controller.json'))
    parser.add_argument('--process-script',default=str(Path(__import__('os').environ['H7_PLATFORM_ROOT'])/'scripts/platform/component.sh'))
    args,ros_args=parser.parse_known_args()
    import rclpy
    from rclpy.executors import MultiThreadedExecutor
    from h7_web_gateway.h7_gateway_core import JobRegistry
    from h7_web_gateway.h7_gateway_runtime import GatewayRuntime
    from h7_web_gateway.h7_gateway_socket import GatewaySocket
    from car_base.h7_motion_interlock import MotionInterlock
    from h7_web_gateway.h7_component_services import ManagedProcesses
    from h7_web_gateway.h7_ros_adapter import H7RosAdapter
    from h7_web_gateway.h7_system_services import InputServices
    from car_base.ipc import Client
    from car_base.map_store import MapStore
    from car_base.model import load_config
    from car_base.navigation_data import NavigationCache
    cfg=load_config(args.config)
    def base_status():
        with Client(cfg['socket']) as client:return client.call('status')
    rclpy.init(args=ros_args);node=H7RosAdapter();executor=MultiThreadedExecutor(num_threads=3);executor.add_node(node)
    executor_thread=threading.Thread(target=executor.spin,daemon=True);executor_thread.start()
    runtime_dir=Path(args.runtime);interlock=MotionInterlock(runtime_dir)
    # Never revive a lease left by a previous gateway process.
    if interlock.read().get('mode') in ('nav','pending'):interlock.stop('网关重启撤销旧导航授权')
    process_script=str(Path(args.process_script).resolve())
    manager=ManagedProcesses({name:['/bin/bash',process_script,name] for name in ('driver','preflight','fusion','scan','mapping','localization','navigation')},args.log_directory)
    runtime=GatewayRuntime(MapStore(args.map_store,args.export_directory),NavigationCache(args.navigation_cache),
                           node,manager,interlock,JobRegistry(args.job_db),base_status,InputServices())
    server=None;server_thread=None;done=threading.Event()
    try:
        server=GatewaySocket(runtime_dir/'gateway.sock',runtime.dispatch)
        server_thread=threading.Thread(target=server.serve_forever,daemon=True);server_thread.start()
        for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,lambda *_:done.set())
        print(json.dumps({'event':'gateway_started','socket':str(runtime_dir/'gateway.sock'),'pid':__import__('os').getpid()},ensure_ascii=False),flush=True)
        while not done.wait(.5):pass
    finally:
        if server:server.shutdown();server.server_close()
        runtime.close();executor.shutdown(timeout_sec=3);node.destroy_node();rclpy.shutdown()
        if server_thread:server_thread.join(timeout=2)
        executor_thread.join(timeout=2)


if __name__=='__main__':main()
