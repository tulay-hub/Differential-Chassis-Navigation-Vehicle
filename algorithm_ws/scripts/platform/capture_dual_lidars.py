#!/usr/bin/env python3
"""Synchronized full UDP capture and dual-lidar ROS reception monitor."""
import argparse
from datetime import datetime
import hashlib
import json
import os
import shutil
from pathlib import Path
import signal
import socket
import struct
import subprocess
import time


def analyze_pcap(path):
    streams={};events=[];bins={};packet_count=0
    with path.open('rb') as f:
        header=f.read(24)
        if len(header)!=24:raise RuntimeError('Missing pcap header')
        endian={'d4c3b2a1':'<','a1b2c3d4':'>','4d3cb2a1':'<','a1b23c4d':'>'}.get(header[:4].hex())
        if not endian:raise RuntimeError('Unsupported capture format')
        scale=1e9 if header[:4].hex() in ['4d3cb2a1','a1b23c4d'] else 1e6
        linktype=struct.unpack(endian+'I',header[20:24])[0]&0xffff
        if linktype not in [1,113,276]:raise RuntimeError('Unsupported link type: '+str(linktype))
        while True:
            h=f.read(16)
            if not h:break
            if len(h)!=16:raise RuntimeError('Truncated pcap record')
            sec,frac,size,original=struct.unpack(endian+'IIII',h);data=f.read(size)
            if len(data)!=size:raise RuntimeError('Truncated packet')
            packet_count+=1;at=sec+frac/scale
            if linktype==1:
                if len(data)<14:continue
                kind=struct.unpack('!H',data[12:14])[0];offset=14
            elif linktype==113:
                if len(data)<16:continue
                kind=struct.unpack('!H',data[14:16])[0];offset=16
            else:
                if len(data)<20:continue
                kind=struct.unpack('!H',data[:2])[0];offset=20
            if kind in [0x8100,0x88a8] and len(data)>=18:kind=struct.unpack('!H',data[16:18])[0];offset=18
            key=None
            if kind==0x0806:key='arp'
            elif kind==0x0800 and len(data)>=offset+20:
                ihl=(data[offset]&15)*4;protocol=data[offset+9];src=socket.inet_ntoa(data[offset+12:offset+16]);dst=socket.inet_ntoa(data[offset+16:offset+20]);u=offset+ihl
                if protocol==17 and len(data)>=u+8:
                    sport,dport=struct.unpack('!HH',data[u:u+4])
                    if src in ['192.168.1.116','192.168.1.197']:key=src.rsplit('.',1)[1]+'_'+{56301:'udp_pointcloud',56401:'udp_imu',56101:'udp_command_reply',56201:'udp_status',56501:'udp_log'}.get(dport,f'udp_from197_{sport}_{dport}')
                    elif dst in ['192.168.1.116','192.168.1.197']:key=f'udp_to{dst.rsplit(chr(46),1)[1]}_{dport}'
                elif protocol==1 and len(data)>u and src in ['192.168.1.116','192.168.1.197'] and data[u]==0:key=src.rsplit('.',1)[1]+'_icmp_echo_reply'
            if key is None:continue
            r=streams.setdefault(key,{'packets':0,'first_epoch_s':at,'last_epoch_s':at,'max_gap_s':0.,'gaps_at_least_1s':0})
            if r['packets']:
                gap=at-r['last_epoch_s'];r['max_gap_s']=max(r['max_gap_s'],gap)
                if gap>=1:
                    r['gaps_at_least_1s']+=1
                    if key.endswith(('udp_pointcloud','udp_imu','icmp_echo_reply')):events.append({'stream':key,'start_epoch_s':r['last_epoch_s'],'end_epoch_s':at,'duration_s':gap})
            r['packets']+=1;r['last_epoch_s']=at
            row=bins.setdefault(str(sec),{});row[key]=row.get(key,0)+1
    return {'total_packets':packet_count,'streams':streams,'gap_events':events,'packets_per_second':bins,'note':'Full original packets on all interfaces, no capture filter. Only this analysis selects the two lidar streams; pcap retains all traffic. Gaps measured from capture timestamps.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--seconds',type=float,default=600);parser.add_argument('--output',type=Path,required=True);a=parser.parse_args()
    os.umask(0o077)
    root=Path('/home/norco/algorithm_ws');out=a.output.resolve();out.mkdir(parents=True,exist_ok=False)
    started=datetime.now().astimezone();pcap=out/'all_interfaces_full.pcap';links=[]
    def netstats():
        names=['carrier','carrier_changes','carrier_up_count','carrier_down_count','statistics/rx_errors','statistics/rx_dropped','statistics/rx_missed_errors','statistics/tx_errors']
        return {name:p.read_text().strip() for name in names if (p:=Path('/sys/class/net/eth2')/name).exists()}
    initial=netstats();tcp=None;ros=None;ping=None;pings=[]
    with (out/'tcpdump.log').open('w') as caplog,(out/'ros_monitor.log').open('w') as roslog,(out/'ping.log').open('w') as pinglog:
        try:
            tcp=subprocess.Popen(['sudo','-n','tcpdump','-i','any','-n','-s','0','-B','16384','-U','-Z','norco','-w',str(pcap)],stdout=caplog,stderr=subprocess.STDOUT,start_new_session=True)
            until=time.monotonic()+8
            while (not pcap.exists() or pcap.stat().st_size<24) and time.monotonic()<until:
                if tcp.poll() is not None:raise RuntimeError('tcpdump failed: '+(out/'tcpdump.log').read_text())
                time.sleep(.1)
            if not pcap.exists():raise RuntimeError('Capture did not start')
            for ip in ['116','197']:
                with (out/f'ping_{ip}.log').open('w') as log:
                    pings.append(subprocess.Popen(['ping','-n','-D','-O','-i','0.2','-W','1','192.168.1.'+ip],stdout=log,stderr=subprocess.STDOUT))
            ros=subprocess.Popen(['/usr/bin/python3','-u',str(root/'scripts/platform/monitor_dual_lidar.py'),'--seconds',str(a.seconds),'--output',str(out/'ros')],stdout=roslog,stderr=subprocess.STDOUT)
            print('SYNC_CAPTURE_STARTED '+json.dumps({'at':started.isoformat(),'output':str(out),'duration_s':a.seconds,'interface':'any','snapshot_bytes':'full','capture_filter':None}),flush=True)
            tick=time.monotonic();previous=None;deadline=time.monotonic()+a.seconds+35
            while ros.poll() is None:
                if tcp.poll() is not None:raise RuntimeError('tcpdump exited during ROS measurement')
                if time.monotonic()>deadline:raise RuntimeError('ROS monitor exceeded duration guard')
                if shutil.disk_usage(out).free<2*1024**3:raise RuntimeError('Capture stopped: less than 2GiB free disk space')
                state=netstats()
                if state!=previous:links.append({'at':datetime.now().astimezone().isoformat(),**state});previous=state
                if time.monotonic()-tick>=30:
                    progress=out/'ros/progress.json';r=json.loads(progress.read_text()) if progress.exists() else {}
                    print('SYNC_PROGRESS '+json.dumps({'capture_mib':pcap.stat().st_size/1048576,'link':state,'ros':r}),flush=True);tick=time.monotonic()
                time.sleep(.2)
            if ros.returncode:raise RuntimeError('ROS monitor failed')
        finally:
            if ros is not None and ros.poll() is None:
                ros.send_signal(signal.SIGINT)
                try:ros.wait(timeout=5)
                except subprocess.TimeoutExpired:ros.terminate();ros.wait(timeout=5)
            for ping in pings:
                if ping.poll() is None:ping.send_signal(signal.SIGINT);ping.wait(timeout=5)
            if tcp is not None and tcp.poll() is None:
                subprocess.run(['sudo','-n','kill','-INT','--','-'+str(tcp.pid)],capture_output=True,timeout=5)
                try:tcp.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    subprocess.run(['sudo','-n','kill','-TERM','--','-'+str(tcp.pid)],capture_output=True,timeout=5);tcp.wait(timeout=5)
    (out/'link_history.json').write_text(json.dumps({'before':initial,'after':netstats(),'changes':links},indent=2))
    udp=analyze_pcap(pcap);(out/'udp_analysis.json').write_text(json.dumps(udp,indent=2))
    ros_result=json.loads((out/'ros/result.json').read_text());ros_gaps=[];start_epoch=datetime.fromisoformat(ros_result['started_at']).timestamp()
    for event in ros_result['outage_events']:
        if event['type']=='receive_gap':ros_gaps.append({**event,'start_epoch_s':start_epoch+event['previous_at_s'],'end_epoch_s':start_epoch+event['at_s']})
    digest=hashlib.sha256()
    with pcap.open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):digest.update(chunk)
    result={'capture_interface':'any','capture_filter':None,'full_packet_capture':True,'started_at':started.isoformat(),'finished_at':datetime.now().astimezone().isoformat(),'output':str(out),'pcap_size_bytes':pcap.stat().st_size,'pcap_sha256':digest.hexdigest(),'udp':{k:v for k,v in udp.items() if k!='packets_per_second'},'ros':{k:v for k,v in ros_result.items() if k!='service_history'},'ros_receive_gaps':ros_gaps,'tcpdump_log':(out/'tcpdump.log').read_text(),'link_before':initial,'link_after':netstats()}
    (out/'result.json').write_text(json.dumps(result,indent=2))
    print('SYNC_RESULT '+json.dumps(result),flush=True)
if __name__=='__main__':main()
