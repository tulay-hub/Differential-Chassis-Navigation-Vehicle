#!/usr/bin/env python3
from pathlib import Path
import subprocess
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from car_base.launcher import main

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("小车启动失败："+str(error), file=sys.stderr)
        raise SystemExit(1)
