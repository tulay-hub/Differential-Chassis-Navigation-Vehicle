#!/usr/bin/env python3
"""Open a LiDAR RViz preset on the robot desktop; never starts a driver or motion."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
MODES=('overview','alignment','height','odom')


def managed_command(pid):
    path=Path('/proc')/str(pid)/'cmdline'
    try:
        return path.read_bytes().replace(b'\0',b' ').decode()
    except FileNotFoundError:
        return ''


def stop_managed_view(pid, node_name='tulay_lidar_view'):
    # RViz may block in software-GL teardown after SIGINT. Only signal a process
    # that still carries our dedicated node name; never touch other RViz nodes.
    for sig, seconds in ((signal.SIGINT,2),(signal.SIGTERM,2),(signal.SIGKILL,1)):
        if '__node:='+node_name not in managed_command(pid):
            return
        os.kill(pid,sig)
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if '__node:='+node_name not in managed_command(pid):
                return
            time.sleep(.1)
    raise RuntimeError('Managed RViz could not exit; no other process was touched')


def ensure_outline(env, cache):
    statefile=cache/'chassis_outline.json'
    signature=hashlib.sha256((ROOT/'config/chassis_outline.json').read_bytes()).hexdigest()
    if statefile.exists():
        old=json.loads(statefile.read_text())
        if '__node:=tulay_chassis_outline' in managed_command(old['pid']):
            if old.get('config_sha256')==signature:return old
            stop_managed_view(old['pid'],'tulay_chassis_outline')
    logpath=cache/'chassis_outline.log'
    args=['/bin/bash','-c','source /opt/ros/humble/setup.bash; exec /usr/bin/python3 "$@"',
          'chassis_outline',str(ROOT/'scripts/chassis_outline.py'),
          '--ros-args','-r','__node:=tulay_chassis_outline']
    with logpath.open('a') as log:
        proc=subprocess.Popen(args,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    time.sleep(.5)
    if proc.poll() is not None:
        raise RuntimeError('Chassis outline failed; inspect '+str(logpath))
    state={'pid':proc.pid,'config_sha256':signature,'log':str(logpath)}
    statefile.write_text(json.dumps(state,indent=2)+'\n')
    return state


def headless_compatibility(env, cache):
    """Avoid OGRE's empty-video-mode crash without changing the X server."""
    probe=subprocess.run(['xrandr','--query'],env=env,capture_output=True,text=True,timeout=4)
    if probe.returncode or any(' connected' in line for line in probe.stdout.splitlines()):
        return False
    source=ROOT/'scripts/native/rviz_no_randr.c'
    library=cache/'libcar_rviz_no_randr.so'
    if not library.exists() or library.stat().st_mtime < source.stat().st_mtime:
        result=subprocess.run(['cc','-shared','-fPIC','-O2','-Wall','-Wextra',
                               '-o',str(library),str(source),'-ldl'],capture_output=True,text=True,timeout=20)
        if result.returncode:
            raise RuntimeError('RViz headless compatibility build failed: '+result.stderr)
    previous=env.get('LD_PRELOAD','')
    env['LD_PRELOAD']=str(library)+((':'+previous) if previous else '')
    env.setdefault('LIBGL_ALWAYS_SOFTWARE','1')
    env.setdefault('GALLIUM_DRIVER','llvmpipe')
    env.setdefault('QT_X11_NO_MITSHM','1')
    return True


def local_view(mode):
    config=ROOT/'config/rviz'/('lidar_'+mode+'.rviz')
    if not config.is_file():
        raise RuntimeError('RViz preset missing: '+str(config))
    cache=Path.home()/'.cache/norco_car'
    cache.mkdir(parents=True,exist_ok=True)
    statefile=cache/'lidar_view.json'
    env=os.environ.copy()
    env.setdefault('DISPLAY',':0')
    env.setdefault('XAUTHORITY','/run/user/1000/gdm/Xauthority')
    env.setdefault('ROS_DOMAIN_ID','0')
    env.setdefault('ROS_LOCALHOST_ONLY','0')
    env.setdefault('FASTRTPS_DEFAULT_PROFILES_FILE',str(ROOT/'config/lidar_fastdds.xml'))
    outline=ensure_outline(env, cache)
    signature=hashlib.sha256(config.read_bytes()).hexdigest()
    if statefile.exists():
        old=json.loads(statefile.read_text())
        command=managed_command(old['pid'])
        if '__node:=tulay_lidar_view' in command:
            if old['mode']==mode and old.get('config_sha256')==signature:
                print(json.dumps({**old,'already_open':True},ensure_ascii=False));return
            stop_managed_view(old['pid'])
    headless=headless_compatibility(env, cache)
    logpath=cache/('lidar_view_'+mode+'.log')
    args=['/bin/bash','-c',
        'source /opt/ros/humble/setup.bash; exec /opt/ros/humble/lib/rviz2/rviz2 "$@"',
        'lidar_view','-d',str(config),'--ros-args','-r','__node:=tulay_lidar_view']
    with logpath.open('a') as log:
        proc=subprocess.Popen(args,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    time.sleep(2)
    if proc.poll() is not None:
        raise RuntimeError('RViz startup failed (exit '+str(proc.returncode)+'); inspect '+str(logpath))
    state={'pid':proc.pid,'mode':mode,'config':str(config),'log':str(logpath),
           'headless_compatibility':headless,'config_sha256':signature,'outline_pid':outline['pid']}
    statefile.write_text(json.dumps(state,indent=2)+'\n')
    print(json.dumps(state,ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=MODES,nargs='?',default='overview')
    parser.add_argument('--host',help='Robot address; defaults to hotspot then wired address')
    parser.add_argument('--local',action='store_true',help='Run on the robot itself')
    args=parser.parse_args()
    if args.local:
        local_view(args.mode);return
    key=Path.home()/'.ssh/id_ed25519_car_norco'
    options=['ssh','-S','none','-o','ConnectTimeout=4','-o','BatchMode=yes','-o','IdentitiesOnly=yes']
    if key.is_file():options+=['-i',str(key)]
    hosts=[args.host] if args.host else [os.environ.get('CAR_HOST'),'192.168.66.1','192.168.30.66']
    errors=[]
    for host in dict.fromkeys(h for h in hosts if h):
        destination=host if '@' in host else 'norco@'+host
        command=shlex.join(['/usr/bin/python3','/home/norco/car_controller/scripts/start_lidar_view.py',
                            args.mode,'--local'])
        result=subprocess.run(options+[destination,command],capture_output=True,text=True)
        if result.returncode==0:
            print('已打开小车桌面的雷达视图：'+args.mode)
            print(result.stdout.strip());return
        errors.append(destination+': '+result.stderr.strip())
    raise RuntimeError('无法打开小车雷达视图：\n'+'\n'.join(errors))


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,RuntimeError) as error:
        print(str(error),file=sys.stderr);raise SystemExit(1)
