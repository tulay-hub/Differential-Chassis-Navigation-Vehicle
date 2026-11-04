"""Serial adapter reusing the verified RTU transport, without changing jog logic."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from zlac_readonly_probe import Port, decode
from zlac_wheel_control import Bus, ControlError
import zlac_wheel_control as legacy_transport
import logging
import struct


class Hardware:
    def __init__(self, cfg, geometry):
        self.cfg, self.geometry = cfg, geometry
        self.port = None
        self.bus = None
        self.factor = None
        self.max_rpm = None

    def __enter__(self):
        # In this daemon process only, route RTU ACKs to optional debug logging.
        # The inspection jog program and its source file remain unchanged.
        legacy_transport.emit = lambda **event: logging.getLogger("car_base.rtu").debug(event)
        self.port = Port(self.cfg["port"], 115200, "current")
        port = self.port.__enter__()
        self.bus = Bus(port.fd, self.cfg["node"])
        try:
            mode, control, sync = self.bus.read("mode_sync")
            self.factor = self.bus.read("resolution")[0]
            ramps = self.bus.read("ramps")
            self.max_rpm = self.bus.exchange(struct.pack(">BBHH", self.cfg["node"], 3, 0x2008, 1),
                                             read_count=1)[0]
            if self.max_rpm < self.cfg["limits"]["wheel_rpm"]:
                raise ControlError(f"软件轮速上限超过驱动器0x2008限制：{self.max_rpm} RPM；请核对配置")
            if mode != 3 or sync != 1 or control not in (0, 7):
                raise ControlError("启动要求速度模式、同步控制且未使能，请先检查现有控制程序")
            if not 1 <= self.factor <= 10 or max(ramps[:4]) > 1000:
                raise ControlError("速度分辨率或加减速参数不在已验证范围")
            value = self.read()
            if (value["fault_left_hex"] != "0x0000" or value["fault_right_hex"] != "0x0000" or
                    int(value["status_hex"], 16) & 0xC1C1 or
                    max(abs(value["speed_left_rpm"]), abs(value["speed_right_rpm"])) > 0.2):
                raise ControlError("启动要求无故障、静止、未使能状态")
            return self
        except BaseException:
            self.port.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        self.port.__exit__(*args)

    def read(self):
        return decode("feedback", self.bus.read("feedback"))

    def enable(self):
        # Every mutating startup path must attempt a stop even on ACK loss.
        try:
            self.bus.write_register(0x2000, 500)
            if self.bus.read("watchdog") != [500]:
                raise ControlError("掉线保护读回不一致")
            self.bus.speeds(0, 0)
            if self.bus.read("targets") != [0, 0]:
                raise ControlError("零速给定读回不一致")
            self.bus.write_register(0x200E, 8)
            value = self.read()
            if value["fault_left_hex"] != "0x0000" or value["fault_right_hex"] != "0x0000":
                raise ControlError(f"驱动器使能时报告故障：左 {value['fault_left_hex']}，右 {value['fault_right_hex']}")
            # A fresh manual input can resume while wheels are decelerating.
            # Movement bits and residual RPM are not an enable failure.
            if int(value["status_hex"], 16) & 0xC0C0 != 0x4040:
                raise ControlError(f"驱动器使能状态异常：{value['status_hex']}")
        except BaseException:
            self.disable()
            raise

    def set_rpm(self, physical_rpm):
        channels = self.geometry.to_channels(physical_rpm)
        raw = [round(n*self.factor) for n in channels]
        self.bus.speeds(*raw)
        return self.geometry.to_physical([n/self.factor for n in raw])

    def disable(self):
        errors = []
        try:
            self.bus.speeds(0, 0)
        except Exception as error:
            errors.append(str(error))
        try:
            self.bus.write_register(0x200E, 7)
        except Exception as error:
            errors.append(str(error))
        return errors

    def verify_disabled(self):
        return self.bus.read("targets") == [0, 0] and self.bus.read("mode_sync")[1] == 7


class SimulatedHardware:
    """Ideal encoder simulation for software verification, never opens a serial port."""
    def __init__(self, cfg, geometry):
        self.cfg, self.geometry = cfg, geometry
        self.enabled = False
        self.rpm = [0.0, 0.0]
        self.counts = [0.0, 0.0]
        self.last_time = None
        self.fail_reads = False
        self.enable_calls = 0
        self.disable_calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def advance(self, now):
        if self.last_time is not None:
            dt = now-self.last_time
            raw = self.geometry.to_channels(self.rpm)
            self.counts = [c+n/60*self.geometry.counts_per_turn*dt for c, n in zip(self.counts, raw)]
        self.last_time = now

    def read(self):
        if self.fail_reads:
            raise OSError("模拟通信超时")
        raw = self.geometry.to_channels(self.rpm)
        state = 0x4040 if self.enabled else 0
        state |= 0x100 if raw[0] else 0
        state |= 1 if raw[1] else 0
        return {"encoder_left_counts": round(self.counts[0]), "encoder_right_counts": round(self.counts[1]),
                "speed_left_rpm": raw[0], "speed_right_rpm": raw[1], "fault_left_hex": "0x0000",
                "fault_right_hex": "0x0000", "status_hex": f"0x{state:04X}", "bus_voltage_V": 52.0}

    def enable(self):
        self.enable_calls += 1
        self.enabled = True

    def set_rpm(self, rpm):
        # Match this board's measured 1 RPM target resolution.
        self.rpm = [round(n) for n in rpm]
        return tuple(self.rpm)

    def disable(self):
        self.disable_calls += 1
        self.rpm = [0.0, 0.0]
        self.enabled = False
        return []

    def verify_disabled(self):
        return not self.enabled and self.rpm == [0, 0]
