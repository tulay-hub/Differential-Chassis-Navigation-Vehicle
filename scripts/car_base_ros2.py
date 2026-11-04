#!/usr/bin/env python3
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from car_base.ros_bridge import main

if __name__ == "__main__":
    try:
        main()
    except ModuleNotFoundError as error:
        raise SystemExit("ROS 2环境未就绪，请先安装依赖并source /opt/ros/<发行版>/setup.bash："+str(error))
