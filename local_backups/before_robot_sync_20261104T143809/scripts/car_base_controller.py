#!/usr/bin/env python3
"""Launch the independent base controller without installing Python packages."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from car_base.cli import main

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, EOFError) as error:
        print("底盘控制错误：", error, file=sys.stderr)
        raise SystemExit(1)
