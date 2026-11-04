#!/usr/bin/env python3
"""Dual MID360 PointCloud2 frame-label relay."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from car_base.lidar_frames import main

if __name__ == "__main__":
    main()
