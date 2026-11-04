#!/usr/bin/env python3
"""Read-only timed monitor for both raw lidar pointcloud and IMU streams."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
import time
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, Imu

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds',type=float,default=600)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    def wall():return datetime.now().astimezone().isoformat()
    def service():
        try:
            p=subprocess.run(['systemctl','show','h7-platform-lidar.service','--property=ActiveState,MainPID,NRestarts'],capture_output=True,text=True,timeout=2)
            return dict(x.split('=',1) for x in p.stdout.splitlines() if '=' in x)
        except Exception as e:return {'error':str(e)}
    rclpy.init(args=[]);node=rclpy.create_node('h7_dual_ten_minute_monitor')
    streams={};events=[];samples=[];warm=True;start=None;started_at=None;max_loop_delay=0.;service_history=[]
    topics={f'{ip}_{kind}':f'/livox/{name}_192_168_1_{ip}' for ip in ['116','197'] for kind,name in [('cloud','lidar'),('imu','imu')]}
    def reset():
        for key in topics:streams[key]={'count':0,'first':None,'last':None,'last_stamp':None,'max_gap_s':0.,'max_stamp_gap_s':0.,'nonincreasing_stamps':0,'gaps_over_100ms':0,'gaps_at_least_1s':0,'stamp_gaps_at_least_1s':0,'gap_sum_s':0.,'waiting_reported':False}
    reset()
    def receive(key,msg):
        if warm:return
        now=time.monotonic();r=streams[key];stamp=msg.header.stamp.sec+msg.header.stamp.nanosec/1e9
        if r['first'] is None:
            r['first']=now
            if now-start>=1:events.append({'stream':key,'type':'initial_wait','duration_s':now-start,'at_s':now-start,'wall_time':wall()})
        if r['last'] is not None:
            gap=now-r['last'];sg=stamp-r['last_stamp'];r['max_gap_s']=max(r['max_gap_s'],gap);r['gap_sum_s']+=gap
            r['max_stamp_gap_s']=max(r['max_stamp_gap_s'],sg);r['nonincreasing_stamps']+=sg<=0
            r['gaps_over_100ms']+=gap>.1
            if gap>=1:
                r['gaps_at_least_1s']+=1;events.append({'stream':key,'type':'receive_gap','duration_s':gap,'previous_at_s':r['last']-start,'at_s':now-start,'stamp_gap_s':sg,'wall_time':wall()})
            if sg>=1:
                r['stamp_gaps_at_least_1s']+=1;events.append({'stream':key,'type':'acquisition_stamp_gap','duration_s':sg,'receive_gap_s':gap,'at_s':now-start,'wall_time':wall()})
        r['count']+=1;r['last']=now;r['last_stamp']=stamp;r['waiting_reported']=False
    subs=[node.create_subscription(PointCloud2 if key.endswith('cloud') else Imu, topic, lambda m,k=key:receive(k,m),qos_profile_sensor_data) for key,topic in topics.items()]
    warm_until=time.monotonic()+3
    while time.monotonic()<warm_until:rclpy.spin_once(node,timeout_sec=.02)
    warm=False;start=time.monotonic();started_at=wall();deadline=start+args.seconds;last_progress=start;previous_loop=start
    baseline=service();service_history.append({'at_s':0.,**baseline})
    def snapshot(now):
        result={}
        for key,r in streams.items():
            span=(r['last']-r['first']) if r['count']>1 else 0
            result[key]={'topic':topics[key],'count':r['count'],'hz':(r['count']-1)/span if span>0 else 0.,'max_receive_gap_s':r['max_gap_s'],'max_acquisition_stamp_gap_s':r['max_stamp_gap_s'],'nonincreasing_stamps':r['nonincreasing_stamps'],'gaps_at_least_1s':r['gaps_at_least_1s'],'stamp_gaps_at_least_1s':r['stamp_gaps_at_least_1s'],'gaps_over_100ms':r['gaps_over_100ms'],'last_received_age_s':now-r['last'] if r['last'] is not None else now-start}
        return result
    def write_json(name,value):
        p=args.output/name;temp=p.with_suffix(p.suffix+'.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2));temp.replace(p)
    print('MONITOR_STARTED '+json.dumps({'started_at':started_at,'duration_s':args.seconds,'output':str(args.output),'baseline_driver':baseline}),flush=True)
    while time.monotonic()<deadline:
        now=time.monotonic();max_loop_delay=max(max_loop_delay,now-previous_loop);previous_loop=now
        rclpy.spin_once(node,timeout_sec=.01);now=time.monotonic()
        for key,r in streams.items():
            last=r['last'] if r['last'] is not None else start
            if now-last>=1 and not r['waiting_reported']:
                r['waiting_reported']=True;event={'stream':key,'type':'silence_started','at_s':now-start,'last_received_at_s':last-start,'wall_time':wall()};events.append(event);print('OUTAGE '+json.dumps(event),flush=True)
        if now-last_progress>=30:
            state=service();service_history.append({'at_s':now-start,**state});entry={'elapsed_s':now-start,'streams':snapshot(now),'driver':state,'max_monitor_loop_delay_s':max_loop_delay};samples.append(entry)
            write_json('progress.json',entry);write_json('outage_events.json',events);write_json('samples.json',samples)
            print('PROGRESS '+json.dumps(entry),flush=True);last_progress=now
    end=time.monotonic();final_state=service();service_history.append({'at_s':end-start,**final_state})
    for key,r in streams.items():
        last=r['last'] if r['last'] is not None else start
        if end-last>=1:events.append({'stream':key,'type':'unfinished_silence','at_s':end-start,'duration_s':end-last,'wall_time':wall()})
    result={'started_at':started_at,'finished_at':wall(),'requested_duration_s':args.seconds,'measured_duration_s':end-start,'streams':snapshot(end),'driver_before':baseline,'driver_after':final_state,'service_history':service_history,'max_monitor_loop_delay_s':max_loop_delay,'outage_events':events,'note':'Host receive and acquisition timestamp intervals; no commands, service restarts or parameter changes. A gap alone does not distinguish sensor, network, DDS or scheduling causes.'}
    result['driver_pid_unchanged']=all(x.get('MainPID')==baseline.get('MainPID') for x in service_history)
    result['driver_restart_count_unchanged']=all(x.get('NRestarts')==baseline.get('NRestarts') for x in service_history)
    result['no_second_level_interruption_observed']=not events and all(r['count']>0 for r in streams.values())
    write_json('result.json',result);write_json('outage_events.json',events);write_json('samples.json',samples)
    print('RESULT '+json.dumps(result),flush=True);node.destroy_node();rclpy.shutdown()
if __name__=='__main__':main()
