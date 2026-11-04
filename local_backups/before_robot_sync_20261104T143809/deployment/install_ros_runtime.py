#!/usr/bin/env python3
"""Extract an isolated Humble runtime from authenticated APT candidates; never apt install.

Requires Ubuntu's python3-apt and refreshed official Ubuntu/ROS package indexes.
Skips build-only development dependencies, never extracts/replaces glibc.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

SEEDS = ["ros-humble-rclpy", "ros-humble-nav-msgs", "ros-humble-sensor-msgs",
         "ros-humble-tf2-ros", "ros-humble-tf2-ros-py", "ros-humble-robot-state-publisher", "ros-humble-ros2topic",
         "ros-humble-ros2node", "ros-humble-ros2run", "ros-humble-rmw-fastrtps-cpp"]
CORE = {"libc6", "libc-bin", "libc6-dev", "libc-dev-bin", "linux-libc-dev"}
BUILD = {"cmake", "make", "pkg-config", "ninja-build", "build-essential", "dpkg-dev", "python3-dev"}


def write_setup(root):
    target = root/"rootfs"
    prefix = target/"opt/ros/humble"
    setup = f'''# Source this file only in terminals that run the isolated ROS environment.
export ROS_VERSION=2
export ROS_DISTRO=humble
export ROS_PYTHON_VERSION=3
export AMENT_PREFIX_PATH="{prefix}${{AMENT_PREFIX_PATH:+:$AMENT_PREFIX_PATH}}"
export PATH="{prefix}/bin:$PATH"
export LD_LIBRARY_PATH="{prefix}/lib:{prefix}/lib/aarch64-linux-gnu:{target}/usr/lib/aarch64-linux-gnu:{target}/lib/aarch64-linux-gnu${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"
export PYTHONPATH="{prefix}/local/lib/python3.10/dist-packages:{prefix}/lib/python3.10/site-packages:{target}/usr/lib/python3/dist-packages${{PYTHONPATH:+:$PYTHONPATH}}"
'''
    (root/"setup.bash").write_text(setup)


def main():
    import apt
    import apt_pkg
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", default="/home/norco/ros2_humble_isolated")
    p.add_argument("--proxy", default="socks5h://127.0.0.1:18890")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--setup-only", action="store_true", help="仅为已解包环境重新生成setup.bash")
    args = p.parse_args()
    if os.geteuid() == 0:
        raise SystemExit("请以普通账号运行，隔离目录不需要root权限")
    if args.setup_only:
        root = Path(args.root)
        if not (root/"manifest.json").exists():
            raise RuntimeError("隔离环境尚未完整解包")
        write_setup(root)
        print("ISOLATED_ROS_SETUP_UPDATED", root)
        return
    cache = apt.Cache()
    selected, skipped = {}, set()
    queue = list(SEEDS)

    def version_ok(version, dependency):
        return not dependency.relation or apt_pkg.check_dep(version, dependency.relation, dependency.version)

    def installed_ok(d):
        if d.name in cache and cache[d.name].installed:
            return version_ok(cache[d.name].installed.version, d)
        if not d.relation:
            return any(pkg.is_installed for pkg in cache.get_providing_packages(d.name))
        return False

    while queue:
        name = queue.pop()
        if name in selected:
            continue
        if name in CORE:
            raise RuntimeError("禁止下载替换核心C库："+name)
        if name.endswith("-dev") or name in BUILD or name.startswith(("gcc-", "g++-")):
            skipped.add(name)
            continue
        if name not in cache or not cache[name].candidate:
            raise RuntimeError("没有候选包："+name)
        candidate = cache[name].candidate
        selected[name] = candidate
        for group in candidate.dependencies:
            choices = group.or_dependencies
            if any(installed_ok(d) for d in choices):
                continue
            available = [d for d in choices if d.name in cache and cache[d.name].candidate and
                         version_ok(cache[d.name].candidate.version, d)]
            if not available:
                providers = [q for d in choices for q in cache.get_providing_packages(d.name) if q.candidate]
                if providers:
                    queue.append(providers[0].name)
                    continue
                raise RuntimeError("依赖无法解析："+str([(d.name, d.relation, d.version) for d in choices]))
            queue.append(available[0].name)
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    plan = {"packages": {n: v.version for n, v in selected.items()},
            "download_bytes": sum(v.size for v in selected.values()),
            "skipped_build_dependencies": sorted(skipped),
            "system_glibc_unchanged": True, "system_package_install": False}
    (root/"plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2))
    print(json.dumps({"packages": len(selected), "download_MB": plan["download_bytes"]/1e6,
                      "skipped_build_dependencies": sorted(skipped)}, ensure_ascii=False), flush=True)
    if not args.execute:
        return
    packages = root/"packages"
    packages.mkdir(exist_ok=True)
    command = ["apt-get", "-o", "Acquire::http::Proxy="+args.proxy,
               "-o", "Acquire::https::Proxy="+args.proxy, "-o", "Acquire::Retries=1", "download"]
    command += [n+"="+v.version for n, v in selected.items()]
    with (root/"download.log").open("w") as log:
        r = subprocess.run(command, cwd=packages, stdout=log, stderr=subprocess.STDOUT)
    if r.returncode:
        raise RuntimeError("APT下载失败，参见 "+str(root/"download.log"))
    target = root/"rootfs"
    target.mkdir(exist_ok=True)
    hashes = {}
    for package in packages.glob("*.deb"):
        name, version, arch = subprocess.check_output(["dpkg-deb", "-f", str(package), "Package", "Version", "Architecture"], text=True).splitlines()
        name, version, arch = [v.split(": ", 1)[-1] for v in (name, version, arch)]
        if name not in selected or selected[name].version != version or arch not in ("all", "arm64"):
            raise RuntimeError("包名/版本/架构不符合下载计划："+package.name)
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        if digest != selected[name].record["SHA256"]:
            raise RuntimeError("包SHA256与APT签名索引不一致："+package.name)
        subprocess.run(["dpkg-deb", "-x", str(package), str(target)], check=True)
        hashes[name] = {"version": version, "sha256": digest}
    if set(hashes) != set(selected):
        raise RuntimeError("下载包不完整")
    (root/"manifest.json").write_text(json.dumps(hashes, indent=2))
    write_setup(root)
    print("ISOLATED_ROS_RUNTIME_READY", root, flush=True)


if __name__ == "__main__":
    main()
