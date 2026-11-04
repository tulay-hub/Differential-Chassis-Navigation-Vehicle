"""Chinese terminal interface for the local base-controller socket."""
import argparse
import json
import math
import os
import sys
from pathlib import Path
import time
from .hardware import Hardware, SimulatedHardware
from .ipc import Client, Server
from .model import Geometry, action_velocity, finite, load_config
from .operator import ManualSpeed, SpeedSession, TerminalKeys, dashboard, preference_path
from .transport import SSHClient, relay

DEFAULT_CONFIG = Path(__file__).resolve().parents[1]/"config/base_controller.json"
ACTIONS = {"1": ("forward", "前进"), "2": ("backward", "后退"),
           "3": ("spin_left", "原地左转"), "4": ("spin_right", "原地右转"),
           "5": ("arc_left", "差速左转"), "6": ("arc_right", "差速右转")}


def show_manual_speed(speed, cfg):
    print(f"当前线速度：{speed.linear:g} m/s（{speed.linear*100:g} cm/s）；"
          f"转向速度：{speed.angular:g} rad/s（{math.degrees(speed.angular):.1f}°/s）")
    print(f"上限：{cfg['limits']['linear_mps']:g} m/s、{cfg['limits']['angular_radps']:g} rad/s；"
          f"轮速 {cfg['limits']['wheel_rpm']:g} RPM。速度设置会保存；启动时保持停止。")


def show(status):
    print(json.dumps(status, ensure_ascii=False, indent=2))


def wait_stop(client, timeout=4):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        s = client.call("status")
        if s["state"] == "DISABLED":
            return s
        if s["state"] in ("FAULT", "ESTOP", "OFFLINE"):
            raise RuntimeError("控制器锁定："+s["reason"])
        time.sleep(0.1)
    raise RuntimeError("没有收到停车确认，请检查现场并使用物理急停")


def display(status, session=None):
    if sys.stdout.isatty():
        print("\033[2J\033[H", end="")
    print(dashboard(status, session), flush=True)


def finish_motion(client):
    """Never stop a different owner or mask a transport failure with cleanup errors."""
    try:
        status = client.call("status")
        mine = status.get("owner") == client.owner_id and client.owner_id is not None
        if mine:
            status = client.call("stop")
        if status["state"] == "STOPPING":
            status = wait_stop(client)
        if status["state"] == "DISABLED":
            print("已收到停车确认。", flush=True)
        elif status["state"] in ("FAULT", "ESTOP", "OFFLINE"):
            print("控制器已锁定："+status["reason"], flush=True)
        elif not mine:
            print("本连接已不持有控制权，旧指令已丢弃。", flush=True)
        return status
    except (OSError, ValueError, RuntimeError) as error:
        print("无法取得停车确认："+str(error)+"；请检查现场，必要时使用物理急停。", file=sys.stderr)
        return None


def run_command(client, request, seconds=3, session=None, cfg=None):
    finite(seconds)
    if not 0 < seconds <= 90:
        raise ValueError("持续时间需在0～90秒内")
    request = dict(request)
    with TerminalKeys() as keys:
        try:
            status = client.call(**request)
            if request["op"] != "goal":
                request["continuation"] = True
            deadline = time.monotonic()+seconds
            next_display = 0
            print("运行中：空格/0/ESC停车，e软件急停，+/-调速，l/m/h低中高档；Ctrl+C停车。", flush=True)
            while time.monotonic() < deadline:
                if status["state"] in ("FAULT", "ESTOP", "OFFLINE"):
                    raise RuntimeError(status["reason"])
                if status["state"] != "RUNNING" or status.get("owner") != client.owner_id:
                    if request["op"] == "goal" and status.get("goal_result"):
                        show(status["goal_result"])
                        if not status["goal_result"]["completed"]:
                            raise RuntimeError("位置目标未完成")
                    break  # External stop/revocation never resumes cached motion.
                pressed = keys.read(0.04)
                if any(k in pressed for k in (" ", "0", "\x1b", "\x04")):
                    break
                if "e" in pressed:
                    client.call("estop")
                    break
                changed = False
                for key in pressed:
                    if session and session.key(key):
                        changed = True
                    elif key in ACTIONS and request["op"] == "action":
                        request = session.speed.action_request(ACTIONS[key][0], cfg)
                        request["continuation"] = True
                if changed and session:
                    if request["op"] == "action":
                        request = session.speed.action_request(request["name"], cfg)
                        request["continuation"] = True
                    elif request["op"] == "goal":
                        speed = session.speed.linear if request["kind"] == "distance" else session.speed.angular
                        client.call("goal_speed", speed=speed)
                    elif request["op"] == "velocity":
                        # Preserve the twist curvature when changing its amplitude.
                        v, w = request["v"], request["w"]
                        scale = min(session.speed.linear/abs(v) if v else float("inf"),
                                    session.speed.angular/abs(w) if w else float("inf"))
                        if math.isfinite(scale):
                            request.update(v=v*scale, w=w*scale)
                # Read after keyboard handling; a stop from another client cancels this loop.
                status = client.call("status")
                if status["state"] != "RUNNING" or status.get("owner") != client.owner_id:
                    continue
                try:
                    status = client.call("heartbeat") if request["op"] == "goal" else client.call(**request)
                except ValueError:
                    status = client.call("status")
                    if status["state"] == "RUNNING" and status.get("owner") == client.owner_id:
                        raise
                now = time.monotonic()
                if now >= next_display:
                    display(status, session)
                    next_display = now+0.5
                if keys.fd is None:
                    time.sleep(0.04)
            else:
                if request["op"] == "goal":
                    raise RuntimeError("客户端等待目标完成超时")
        finally:
            final = finish_motion(client)
    if request["op"] == "goal" and final and final.get("goal_result"):
        show(final["goal_result"])
        if final["goal_result"].get("reason") == "停稳后超出容差":
            raise RuntimeError("位置目标停稳后超出容差")
    return final


DIRECTION_KEYS = {"w": "forward", "s": "backward", "a": "spin_left", "d": "spin_right",
                  "q": "arc_left", "c": "arc_right", **{k: v[0] for k, v in ACTIONS.items()}}


def drive(client, cfg, session):
    print("实时驾驶：W/S前后，A/D原地转，Q/C差速转，1～6也可；e急停，空格停车，9/ESC退出。")
    print("终端没有松键事件：需持续重复方向键；停止重复后0.22秒请求停车。+/-调速，l/m/h换档。")
    active, key_deadline, next_display = None, 0, 0
    deadline = time.monotonic()+90
    with TerminalKeys() as keys:
        if keys.fd is None:
            raise ValueError("实时驾驶需要交互终端")
        try:
            while time.monotonic() < deadline:
                pressed = keys.read(0.04)
                now = time.monotonic()
                status = client.call("status")
                if any(k in pressed for k in ("9", "\x1b", "\x04")):
                    break
                if "e" in pressed:
                    client.call("estop")
                    break
                if status["state"] in ("FAULT", "ESTOP", "OFFLINE"):
                    raise RuntimeError(status["reason"])
                mine = status.get("owner") == client.owner_id and client.owner_id is not None
                if active and (status["state"] != "RUNNING" or not mine):
                    active = None
                    pressed = ""  # Do not reuse a key that arrived before revocation was observed.
                if " " in pressed or "0" in pressed:
                    client.call("stop")
                    active, pressed = None, ""
                for key in pressed:
                    if session.key(key):
                        continue
                    if key in DIRECTION_KEYS and (status["state"] == "DISABLED" or mine):
                        active, key_deadline = DIRECTION_KEYS[key], now+0.22
                if active and now >= key_deadline:
                    client.call("stop")
                    active = None
                if active:
                    request = session.speed.action_request(active, cfg)
                    request["continuation"] = mine
                    status = client.call(**request)
                if now >= next_display:
                    display(status, session)
                    print("方向键需重复输入；空格停车，e急停，9退出，+/-调速，l/m/h档位。", flush=True)
                    next_display = now+0.5
        finally:
            finish_motion(client)


def watch(client, seconds=0):
    finite(seconds)
    if seconds < 0:
        raise ValueError("观察时间不能为负数")
    deadline = time.monotonic()+seconds if seconds else float("inf")
    with TerminalKeys() as keys:
        while time.monotonic() < deadline:
            display(client.call("status"))
            pressed = keys.read(0.2)
            if any(k in pressed for k in ("9", "q", "\x1b", "\x04")):
                return
            if keys.fd is None:
                time.sleep(0.2)


def save_session(session):
    try:
        session.save()
    except OSError as error:
        print("速度设置未能保存："+str(error), file=sys.stderr)


def menu(client, cfg, speed=None, session=None):
    session = session or SpeedSession(cfg, speed)
    geometry = Geometry.from_config(cfg)
    try:
        while True:
            speed = session.speed
            show_manual_speed(speed, cfg)
            print("\n0=停车  1=前进  2=后退  3=原地左转  4=原地右转")
            print("5=差速左转  6=差速右转  7=定距离  8=定角度  9=退出")
            print("v=设置速度  +=提速25%  -=降速20%  l/m/h=低/中/高档")
            print("d=实时驾驶  t=实时状态  s=状态  e=软件急停  r=解除软件锁定")
            key = input("选择：").strip().lower()
            try:
                if key == "9":
                    client.call("stop")
                    show(wait_stop(client))
                    return
                if key == "0":
                    client.call("stop")
                    show(wait_stop(client))
                elif key in ACTIONS:
                    request = speed.action_request(ACTIONS[key][0], cfg)
                    v, w = action_velocity(request["name"], request["speed"], request["turn_rate"])
                    rpm = geometry.limited_rpm(v, w, cfg["limits"])
                    effective_v, effective_w = geometry.body_velocity(*rpm)
                    print(f"{ACTIONS[key][1]}计划：线速度 {effective_v:.4f} m/s，角速度 {effective_w:.4f} rad/s；实际以反馈为准。")
                    seconds = float(input("持续秒数（回车=3秒）：") or 3)
                    run_command(client, request, seconds, session=session, cfg=cfg)
                elif key == "7":
                    value = float(input("距离米数（正=前进，负=后退，范围±1m）："))
                    run_command(client, {"op": "goal", "kind": "distance", "value": value, "speed": speed.linear}, 90, session=session, cfg=cfg)
                elif key == "8":
                    degrees = float(input("角度（正=左转，负=右转，范围±180度）："))
                    run_command(client, {"op": "goal", "kind": "angle", "value": math.radians(degrees), "speed": speed.angular}, 90, session=session, cfg=cfg)
                elif key == "v":
                    linear = input(f"线速度m/s（当前{speed.linear:g}，回车保持）：").strip()
                    angular = input(f"转向速度rad/s（当前{speed.angular:g}，回车保持）：").strip()
                    session.update(ManualSpeed(float(linear) if linear else speed.linear,
                                              float(angular) if angular else speed.angular))
                    print("速度设置已更新，不会因此执行运动。")
                elif session.key(key):
                    print("速度档位已更新，不会因此执行运动。")
                elif key == "d":
                    drive(client, cfg, session)
                elif key == "t":
                    watch(client)
                elif key == "s":
                    display(client.call("status"), session)
                elif key == "e":
                    show(client.call("estop"))
                elif key == "r":
                    show(client.call("reset"))
                else:
                    print("无效选择。")
                save_session(session)
            except (ValueError, RuntimeError, KeyboardInterrupt) as error:
                print("操作结束：", str(error))
    finally:
        save_session(session)


def main():
    parser = argparse.ArgumentParser(description="双轮差速底盘控制：默认只读状态，运动需单独启动允许运动的守护进程")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--ssh", metavar="USER@HOST", help="在操作电脑运行，通过SSH发送真实操作端心跳")
    parser.add_argument("--ssh-control-path", help="复用已有SSH认证连接，不保存密码")
    parser.add_argument("--remote-root", default="/home/norco/car_controller")
    parser.add_argument("--remote-config", help="主控板配置文件绝对路径")
    parser.add_argument("--settings", help="操作电脑上的速度设置文件")
    parser.add_argument("--no-save", action="store_true", help="不读写速度设置文件")
    sub = parser.add_subparsers(dest="command")
    daemon = sub.add_parser("daemon", help="独占串口的底盘进程，默认仅观察")
    daemon.add_argument("--simulate", action="store_true", help="完全离线，不打开串口")
    daemon.add_argument("--allow-motion", action="store_true")
    daemon.add_argument("--safety-ready", action="store_true", help="确认现场允许该进程执行运动，初次测试两轮需架空")
    daemon.add_argument("--run-seconds", type=float)
    daemon.add_argument("--log", default=str(DEFAULT_CONFIG.parents[1]/"logs/base_controller.jsonl"))
    for op in ("status", "stop", "estop", "reset", "plan"):
        sub.add_parser(op)
    sub.add_parser("rpc-stdio", help=argparse.SUPPRESS)
    telemetry = sub.add_parser("watch", help="只读实时状态面板")
    telemetry.add_argument("--seconds", type=float, default=0)
    for name, help_text in (("menu", "中文菜单，支持实时调速和档位记忆"), ("drive", "终端按键实时驾驶")):
        manual = sub.add_parser(name, help=help_text)
        manual.add_argument("--speed", type=float, help="初始线速度m/s，默认加载已保存设置")
        manual.add_argument("--turn-rate", type=float, help="初始转向速度rad/s")
    action = sub.add_parser("action", help="执行六种底盘动作")
    action.add_argument("name", choices=[x[0] for x in ACTIONS.values()])
    action.add_argument("--speed", type=float, default=0.03)
    action.add_argument("--turn-rate", type=float, default=0.1)
    action.add_argument("--seconds", type=float, default=3)
    twist = sub.add_parser("twist", help="车体速度：m/s、rad/s")
    twist.add_argument("--v", type=float, required=True)
    twist.add_argument("--w", type=float, required=True)
    twist.add_argument("--seconds", type=float, default=3)
    distance = sub.add_parser("distance", help="编码器闭环距离，正前负后")
    distance.add_argument("meters", type=float)
    distance.add_argument("--speed", type=float, default=0.03)
    rotate = sub.add_parser("rotate", help="编码器闭环转角，正左负右")
    rotate.add_argument("degrees", type=float)
    rotate.add_argument("--speed", type=float, default=0.15)
    args = parser.parse_args()
    cfg = load_config(args.config)
    geometry = Geometry.from_config(cfg)
    command = args.command or "status"
    if args.ssh and command in ("daemon", "rpc-stdio", "plan"):
        parser.error("此命令应直接在主控板执行")
    if command == "plan":
        for name, label in ACTIONS.values():
            v, w = action_velocity(name)
            rpm = geometry.limited_rpm(v, w, cfg["limits"])
            print(json.dumps({"action": label, "v_mps": v, "w_radps": w,
                              "physical_rpm": rpm, "channel_rpm": geometry.to_channels(rpm)}, ensure_ascii=False))
        return 0
    if command == "rpc-stdio":
        relay(cfg)
        return 0
    if command == "daemon":
        if args.allow_motion and not args.simulate and not args.safety_ready:
            parser.error("实际运动模式需要 --safety-ready 确认现场条件")
        if args.run_seconds is not None:
            finite(args.run_seconds)
            if args.run_seconds <= 0:
                parser.error("run-seconds必须大于零")
        hardware = SimulatedHardware if args.simulate else Hardware
        with hardware(cfg, geometry) as hw:
            Server(cfg, hw, args.allow_motion, args.log).run(args.run_seconds)
        return 0
    if os.environ.get("SSH_CONNECTION") and not args.ssh and command in ("menu", "drive", "action", "twist", "distance", "rotate"):
        parser.error("SSH终端内禁止主控板自行续发运动心跳；请在操作电脑运行本工具并加 --ssh norco@192.168.30.66")
    target = args.ssh or cfg["socket"]
    session = SpeedSession(cfg, path=None if args.no_save else (args.settings or preference_path(target)))
    if command in ("menu", "drive"):
        try:
            session.load()
        except (OSError, ValueError, KeyError, TypeError) as error:
            print("已忽略无效的速度设置，使用默认值："+str(error), file=sys.stderr)
        if args.speed is not None or args.turn_rate is not None:
            session.update(ManualSpeed(args.speed if args.speed is not None else session.speed.linear,
                                       args.turn_rate if args.turn_rate is not None else session.speed.angular))
    connection = (SSHClient(args.ssh, args.remote_root, args.remote_config, args.ssh_control_path)
                  if args.ssh else Client(cfg["socket"]))
    with connection as client:
        try:
            if command == "menu":
                menu(client, cfg, session=session)
            elif command == "drive":
                try:
                    drive(client, cfg, session)
                finally:
                    save_session(session)
            elif command == "watch":
                watch(client, args.seconds)
            elif command == "action":
                session.update(ManualSpeed(args.speed, args.turn_rate))
                run_command(client, {"op": "action", "name": args.name, "speed": args.speed, "turn_rate": args.turn_rate}, args.seconds, session, cfg)
            elif command == "twist":
                run_command(client, {"op": "velocity", "v": args.v, "w": args.w}, args.seconds, session, cfg)
            elif command == "distance":
                session.update(ManualSpeed(args.speed, session.speed.angular))
                run_command(client, {"op": "goal", "kind": "distance", "value": args.meters, "speed": args.speed}, 90, session, cfg)
            elif command == "rotate":
                session.update(ManualSpeed(session.speed.linear, args.speed))
                run_command(client, {"op": "goal", "kind": "angle", "value": math.radians(args.degrees), "speed": args.speed}, 90, session, cfg)
            else:
                result = client.call(command)
                show(wait_stop(client) if command == "stop" else result)
        except KeyboardInterrupt:
            if command != "watch":
                finish_motion(client)
            print("已结束状态观察。" if command == "watch" else "已中断运动操作。")
    return 0
