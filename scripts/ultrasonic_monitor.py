#!/usr/bin/env python3
"""Display live DYP-E09 readings locally or over SSH using only the stdlib."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import select
import shlex
import signal
import stat
import struct
import subprocess
import sys
import termios
import time


DEFAULT_PORT = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_BH00C1OG-if00-port0"
MOTOR_PORT = "/dev/ttyVIZ1"
CHANNELS = ((2, "前中"), (7, "后中"), (4, "左前"),
            (5, "左后"), (1, "右前"), (8, "右后"))
STALE_SECONDS = 2.5


class ProtocolError(Exception):
    pass


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def read_request(address, register, count=1):
    if not 1 <= address <= 247:
        raise ValueError("模块地址必须为 1～247")
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 3:
        raise ValueError("E09 一次可读取 1～3 个连续接口")
    body = struct.pack(">BBHH", address, 3, register, count)
    return body + struct.pack("<H", crc16(body))


def validate_interface_group(register, count):
    """Reject E09 simultaneous channels sharing a documented hardware group."""
    if (isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 3 or
            not isinstance(register, int) or isinstance(register, bool) or
            register < 0x0106 or register + count - 1 > 0x010D):
        raise ValueError("E09 分组接口范围无效")
    channels = set(range(register - 0x0105, register - 0x0105 + count))
    for pair in ({1, 5}, {2, 4}, {3, 7}, {6, 8}):
        if pair <= channels:
            raise ValueError("E09 同一硬件组接口不能同时触发")


def take_reply(buffer, address, count=1):
    """Consume noise and fragments; return only CRC-checked replies."""
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 3:
        raise ValueError("E09 一次可读取 1～3 个连续接口")
    while len(buffer) >= 2:
        if buffer[0] != address or buffer[1] not in (3, 0x83):
            del buffer[0]
            continue
        if buffer[1] == 0x83:
            size = 5
        else:
            if len(buffer) < 3:
                return None
            if buffer[2] != count * 2:
                del buffer[0]
                continue
            size = 5 + count * 2
        if len(buffer) < size:
            return None
        frame = bytes(buffer[:size])
        if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
            del buffer[0]
            continue
        del buffer[:size]
        if frame[1] == 0x83:
            raise ProtocolError("设备返回 Modbus 异常 0x%02X" % frame[2])
        values = [int.from_bytes(frame[3+i*2:5+i*2], "big") for i in range(count)]
        return values[0] if count == 1 else values
    return None


def reading_text(value, unit="raw"):
    if value is None:
        return "通信超时 / 无有效回包"
    if value == 0xFFFD:
        return "0xFFFD 无回波"
    if value == 0xFFFE:
        return "0xFFFE 同频干扰"
    if value == 0xFFFF:
        return "0xFFFF 无有效测量"
    if value <= 0 or value >= 0xFFFC:
        return "0x%04X 无效数据" % value
    if unit == "mm":
        return "%5d  → %7.1f cm（按毫米换算）" % (value, value / 10.0)
    if unit == "us":
        return "%5d  → %7.1f cm（按回波微秒换算）" % (value, value / 57.5)
    return "%5d  原始值" % value


def other_port_owners(port):
    """Refuse to interfere with an existing serial master when fuser is present."""
    try:
        result = subprocess.run(["fuser", port], capture_output=True, text=True, timeout=3)
    except FileNotFoundError:
        return []  # flock and TIOCEXCL still guard cooperating and new openers.
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("串口占用检查超时") from error
    if result.returncode not in (0, 1):
        raise RuntimeError("无法确认串口是否被占用：" + result.stderr.strip())
    owners = []
    for token in result.stdout.split():
        if token.isdigit() and int(token) != os.getpid():
            owners.append(int(token))
    return owners


class SerialPort:
    def __init__(self, path, baud=9600):
        self.path, self.baud = path, baud
        self.fd, self.saved = None, None
        self.exclusive = False

    def __enter__(self):
        path = os.path.realpath(self.path)
        motor_paths = [MOTOR_PORT]
        config = Path("/home/norco/car_controller/config/base_controller.json")
        if config.is_file():
            try:
                motor_paths.append(json.loads(config.read_text()).get("port", MOTOR_PORT))
            except (OSError, ValueError, TypeError):
                raise RuntimeError("无法读取底盘端口配置，拒绝打开串口")
        if any(path == os.path.realpath(p) for p in motor_paths if isinstance(p, str)):
            raise ValueError("拒绝使用电机控制器串口：" + path)
        if not stat.S_ISCHR(os.stat(path).st_mode):
            raise ValueError("超声波端口不是串口设备：" + path)
        owners = other_port_owners(path)
        if owners:
            raise RuntimeError("超声波串口已被占用，进程号：" + ", ".join(map(str, owners)))
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.ioctl(self.fd, termios.TIOCEXCL)
            self.exclusive = True
            self.saved = termios.tcgetattr(self.fd)
            speed = getattr(termios, "B" + str(self.baud))
            attrs = termios.tcgetattr(self.fd)
            attrs[:6] = [0, 0, termios.CS8 | termios.CLOCAL | termios.CREAD, 0, speed, speed]
            attrs[6][termios.VMIN], attrs[6][termios.VTIME] = 0, 0
            termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        if self.fd is not None:
            try:
                if self.saved is not None:
                    termios.tcsetattr(self.fd, termios.TCSANOW, self.saved)
            finally:
                try:
                    if self.exclusive:
                        fcntl.ioctl(self.fd, termios.TIOCNXCL)
                finally:
                    os.close(self.fd)
                    self.fd = None

    def read_register(self, address, register, timeout):
        return self._read(address, register, 1, timeout)

    def read_registers(self, address, register, count, timeout):
        """Read consecutive E09 interfaces in one controlled-mode request."""
        validate_interface_group(register, count)
        value = self._read(address, register, count, timeout)
        if value is None:
            return None
        return [value] if count == 1 else value

    def _read(self, address, register, count, timeout):
        tx = read_request(address, register, count)
        termios.tcflush(self.fd, termios.TCIFLUSH)
        if os.write(self.fd, tx) != len(tx):
            raise OSError("串口请求发送不完整")
        termios.tcdrain(self.fd)
        buf = bytearray()
        received = False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not select.select([self.fd], [], [], max(0, deadline - time.monotonic()))[0]:
                break
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                continue
            if not chunk:
                continue
            received = True
            buf.extend(chunk)
            value = take_reply(buf, address, count)
            if value is not None:
                return value
            if len(buf) > 4096:
                raise ProtocolError("串口返回数据过长")
        if received:
            raise ProtocolError("收到无效或 CRC 校验失败的回包")
        return None


def check_identity(port, address, baud, timeout):
    values = [port.read_register(address, register, timeout)
              for register in (0x0200, 0x0201, 0x0202)]
    baud_code = {9600: 3, 115200: 9}[baud]
    if values != [address, baud_code, 0]:
        raise ProtocolError("E09 身份或受控输出模式不匹配，读回：" + repr(values))


def format_page(readings, port, unit, address=1, baud=9600, now=None):
    now = time.monotonic() if now is None else now
    lines = ["六路超声波实时监控  " + time.strftime("%Y-%m-%d %H:%M:%S"),
             "E09：%s  |  %d/8N1  |  地址 %d  |  Ctrl+C 退出" % (port, baud, address),
             "输出单位未读回确认；选择换算参数时仅按假设显示。",
             "位置   接口   状态 / 原始测距值", "-" * 58]
    for channel, label in CHANNELS:
        row = readings.get(channel)
        if row is None:
            value = "等待首次读取"
        elif now - row["at"] > STALE_SECONDS:
            value = "数据过期，等待新回包"
        elif row.get("error"):
            value = row["error"]
        else:
            value = reading_text(row.get("value"), unit)
        lines.append("%-4s   %2d     %s" % (label, channel, value))
    return "\n".join(lines)


def monitor(port_path, address, baud, timeout, interval, unit, cycles, ansi):
    readings = {}
    with SerialPort(port_path, baud) as port:
        check_identity(port, address, baud, timeout)
        completed = 0
        while cycles is None or completed < cycles:
            for channel, _ in CHANNELS:
                try:
                    value = port.read_register(address, 0x0105 + channel, timeout)
                    row = {"value": value, "error": None, "at": time.monotonic()}
                except ProtocolError as error:
                    row = {"value": None, "error": str(error), "at": time.monotonic()}
                readings[channel] = row
                if ansi:
                    print("\033[H\033[J" + format_page(readings, port_path, unit, address, baud), flush=True)
                if interval:
                    time.sleep(interval)
            completed += 1
            if not ansi:
                print(format_page(readings, port_path, unit, address, baud) + "\n", flush=True)


def connected_wifi_interface():
    """Prefer the active Wi-Fi even when another NIC has the same subnet."""
    try:
        result = subprocess.run(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device", "status"],
            capture_output=True, text=True, timeout=3, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in result.stdout.splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[1] == "wifi" and parts[2] == "connected":
            return parts[0]
    return None


def remote_monitor(args, ansi):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+", args.host):
        raise ValueError("主控板地址格式无效")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", args.user):
        raise ValueError("SSH 用户名格式无效")
    remote = ["sudo", "-n", "/usr/bin/python3", "-u", "-", "--direct",
              "--port", args.port, "--address", str(args.address), "--baud", str(args.baud),
              "--timeout", str(args.timeout), "--interval", str(args.interval), "--unit", args.unit]
    if args.cycles is not None:
        remote += ["--cycles", str(args.cycles)]
    if ansi:
        remote.append("--ansi")
    ssh = ["ssh", "-4", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6"]
    interface = args.interface or (None if args.system_route else connected_wifi_interface())
    if interface:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", interface):
            raise ValueError("网络接口名称格式无效")
        ssh += ["-B", interface]
    key = Path(args.identity).expanduser() if args.identity else Path.home() / ".ssh/id_ed25519_car_norco"
    if key.is_file():
        ssh += ["-i", str(key), "-o", "IdentitiesOnly=yes"]
        if not args.identity:
            ssh += ["-o", "HostKeyAlias=192.168.66.1"]
    elif args.identity:
        raise FileNotFoundError("SSH 密钥不存在：" + str(key))
    ssh += [args.user + "@" + args.host, shlex.join(remote)]
    process = subprocess.Popen(ssh, stdin=subprocess.PIPE)
    try:
        process.stdin.write(Path(__file__).read_bytes())
        process.stdin.close()
        code = process.wait()
        if code:
            print("SSH 监控已退出（状态码 %d）；请检查连接、密钥、串口或 sudo 权限。" % code, file=sys.stderr)
        return code
    except BrokenPipeError as error:
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait()
        raise RuntimeError("SSH 连接在启动前断开，请检查地址、密钥及 sudo 权限") from error
    except KeyboardInterrupt:
        try:
            process.terminate()
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description="实时查看 E09 六路超声波，不写设备配置")
    parser.add_argument("--host", default=None, help="小车 SSH 地址；默认 norco.local")
    parser.add_argument("--user", default="norco", help="SSH 用户名，默认 norco")
    parser.add_argument("--identity", help="SSH 私钥路径；不传时尝试本机小车密钥")
    network = parser.add_mutually_exclusive_group()
    network.add_argument("--interface", help="绑定网络接口，例如 wlo1；默认优先使用已连接的 Wi-Fi")
    network.add_argument("--system-route", action="store_true", help="不绑定网卡，使用系统默认路由")
    parser.add_argument("--direct", action="store_true", help="在小车本机直接读取串口")
    parser.add_argument("--port", default=DEFAULT_PORT, help="E09 的独立 USB 串口")
    parser.add_argument("--address", type=int, default=1, help="E09 地址，默认 1")
    parser.add_argument("--baud", type=int, choices=(9600, 115200), default=9600)
    parser.add_argument("--timeout", type=float, default=1.0, help="单次回包超时秒数")
    parser.add_argument("--interval", type=float, default=0.02, help="每次请求间隔秒数")
    parser.add_argument("--unit", choices=("raw", "mm", "us"), default="raw", help="输出单位假设，默认原始值")
    parser.add_argument("--cycles", type=int, help="读取指定轮数后退出，用于检查")
    parser.add_argument("--ansi", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 1 <= args.address <= 247 or not 0.2 <= args.timeout <= 5 or not 0 <= args.interval <= 2:
        parser.error("地址、超时或请求间隔超出允许范围")
    if args.cycles is not None and args.cycles < 1:
        parser.error("cycles 必须至少为 1")
    ansi = args.ansi or sys.stdout.isatty()
    if args.direct or (args.host is None and Path(args.port).exists()):
        monitor(args.port, args.address, args.baud, args.timeout, args.interval, args.unit, args.cycles, ansi)
        return 0
    args.host = args.host or "norco.local"
    return remote_monitor(args, ansi)


def _interrupt(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _interrupt)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _interrupt)
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已停止超声波监控。", file=sys.stderr)
        raise SystemExit(130)
    except BrokenPipeError:
        sys.stdout = open(os.devnull, "w")
        raise SystemExit(0)
    except (OSError, ValueError, RuntimeError, ProtocolError, subprocess.SubprocessError) as error:
        print("超声波监控错误：" + str(error), file=sys.stderr)
        raise SystemExit(1)
