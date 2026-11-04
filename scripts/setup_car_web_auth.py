#!/usr/bin/env python3
"""Create a private password hash for the local web console."""
import argparse
import configparser
import getpass
import json
import os
from pathlib import Path
import pwd
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from car_base.web_server import password_record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", default="norco")
    parser.add_argument("--from-hotspot", action="store_true", help="首次设置时使用当前热点密码")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    user = pwd.getpwnam(args.user)
    folder = Path(user.pw_dir)/".config/norco_car"
    path = folder/"web_auth.json"
    if path.exists() and not args.force:
        print("网页登录配置已存在，保持现有密码。")
        return
    if args.from_hotspot:
        config = configparser.ConfigParser(interpolation=None)
        config.read("/etc/NetworkManager/system-connections/norco-car-hotspot.nmconnection")
        password = config["wifi-security"]["psk"]
    else:
        password = getpass.getpass("新的网页密码（至少8位）：")
        if password != getpass.getpass("再次输入："):
            raise ValueError("两次密码不一致")
    record = password_record(password, args.user)
    for directory in (folder.parent, folder):
        if not directory.exists():
            directory.mkdir()
            os.chown(directory, user.pw_uid, user.pw_gid)
    folder.chmod(0o700)
    fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump(record, output)
    os.chown(path, user.pw_uid, user.pw_gid)
    print("网页账号已配置："+args.user+"；密码以哈希形式保存在用户受限目录。")


if __name__ == "__main__":
    main()
