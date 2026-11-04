#!/usr/bin/env python3
"""Small desktop UI for the Scheme A joystick controller demo."""

from __future__ import annotations

import os
import re
import socket
import time
import tkinter as tk
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from collections.abc import Callable
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

from demo_mode import (
    CONTROL_MODES,
    DEFAULT_SPEED_RATIO,
    NAVIGATION_MODES,
    DemoApiError,
    DemoPoi,
    MoveTrackOption,
    PatrolController,
    PatrolEndAction,
    PatrolPlan,
    PatrolSnapshot,
    PatrolState,
    PatrolWaypoint,
    Pose2D,
    RelocalizationArea,
    RobotDemoApiClient,
    format_api_error,
    get_action_id,
)
from virtual_track import TrackCatalog, TrackYawProfile, VirtualTrack, VirtualTrackError, YAW_MODE_LABELS
from virtual_track_ui import VirtualTrackPanel
from virtual_wall_ui import VirtualWallPanel

from joystick_controller_demo import (
    AppConfig,
    ControlLogic,
    DEFAULT_CONFIG_PATH,
    HttpMotionController,
    JoystickState,
    MotionCommand,
    RobotMotionController,
    VelocityPlanner,
    command_delta,
    control_with_default_profile_limits,
    create_input_device,
    describe_input_devices,
    load_config,
)

DEMO_REMOTE_DIRECTIONS = ("forward", "left", "right", "back")
DEMO_REMOTE_KEY_DIRECTIONS = {
    "Up": "forward",
    "Down": "back",
    "Left": "left",
    "Right": "right",
}
ROBOT_AP_PREFIX = "192.168.11."
ROBOSTUDIO_ICON_PATH = (
    "D:\\00-Slamtec\\03-支持文档\\00-RoboStudio\\01 Window版本\\2.1.1-rtm\\"
    "RoboStudio_2.1.1_rtm\\RoboStudio_2.1.1_rtm\\RoboStudio.ico"
)
DEMO_STATUS_VALUE_CHARS = 26
DEMO_TARGET_VALUE_CHARS = 16
DEMO_PROGRESS_VALUE_CHARS = 15
DEMO_TRACK_STRATEGY_AUTO = "自动规划（不传track_option）"
DEMO_TRACK_STRATEGY_SINGLE = "指定单轨（临时覆盖）"
DEMO_STATUS_DOT_COLORS = {
    "idle": "#9ca3af",
    "running": "#22c55e",
    "paused": "#f59e0b",
    "done": "#3b82f6",
    "error": "#ef4444",
}


class UiMotionController:
    def __init__(self, config: AppConfig, emit: Callable[[dict], None]) -> None:
        self.config = config
        self.emit = emit
        self.delegate: RobotMotionController | None = None
        self._condition = threading.Condition()
        self._pending: tuple[MotionCommand, bool] | None = None
        self._closed = False
        self._worker: threading.Thread | None = None
        self._last_send_log_at = 0.0
        self._last_send_log_signature = ""
        if config.robot.transport == "http":
            self.delegate = HttpMotionController(config.robot)
            self._worker = threading.Thread(target=self._send_worker, daemon=True)
            self._worker.start()

    def send_velocity(self, command: MotionCommand, *, takeover_requested: bool = False) -> bool:
        if self.delegate is not None:
            with self._condition:
                self._pending = (command, takeover_requested)
                self._condition.notify()
            return True

        self.emit({"type": "log", "message": f"本地输出 {format_command(command)}"})
        return True

    def stop(self) -> bool:
        if self.delegate is None:
            return self.send_velocity(MotionCommand())
        with self._condition:
            self._pending = None
        try:
            sent = self.delegate.stop()
            status = getattr(self.delegate, "last_status_message", "")
            self.emit({"type": "log", "message": f"HTTP停止已发送 {status}".strip()})
            return sent
        except Exception as exc:
            self.emit({"type": "log", "message": "ERROR stop failed: " + str(exc)})
            return False

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify()

    def _emit_send_result(self, command: MotionCommand, sent: bool, status: str) -> None:
        message_prefix = "HTTP已发送" if sent else "HTTP未发送"
        if sent and command.is_zero():
            message_prefix = "HTTP停止已发送"
        message = f"{message_prefix} {format_command(command)} {status}".strip()
        if sent and not command.is_zero():
            now = time.monotonic()
            signature = format_command(command)
            if signature == self._last_send_log_signature and now - self._last_send_log_at < 2.0:
                return
            if signature != self._last_send_log_signature and now - self._last_send_log_at < 0.8:
                return
            self._last_send_log_signature = signature
            self._last_send_log_at = now
        self.emit({"type": "log", "message": message})

    def _send_worker(self) -> None:
        assert self.delegate is not None
        while True:
            with self._condition:
                while self._pending is None and not self._closed:
                    self._condition.wait()
                if self._closed:
                    return
                command, takeover_requested = self._pending
                self._pending = None
            try:
                sent = self.delegate.send_velocity(command, takeover_requested=takeover_requested)
                status = getattr(self.delegate, "last_status_message", "")
                self._emit_send_result(command, sent, status)
            except Exception as exc:
                self.emit({"type": "log", "message": "ERROR send failed: " + str(exc)})


class VariableTooltip:
    def __init__(self, widget: tk.Widget, textvariable: tk.StringVar) -> None:
        self.widget = widget
        self.textvariable = textvariable
        self.tip: tk.Toplevel | None = None
        self.after_id: str | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        self.after_id = self.widget.after(300, self._show)

    def _cancel(self) -> None:
        if self.after_id is not None:
            self.widget.after_cancel(self.after_id)
            self.after_id = None

    def _show(self) -> None:
        self.after_id = None
        text = self.textvariable.get().strip()
        if not text or self.tip is not None:
            return
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            self.tip,
            text=text,
            justify="left",
            background="#ffffe0",
            relief="solid",
            borderwidth=1,
            padx=6,
            pady=3,
        )
        label.pack()

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


class JoystickControllerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Poseidon底盘调试工具")
        self.geometry("1280x720")
        self.minsize(1100, 680)
        if os.path.exists(ROBOSTUDIO_ICON_PATH):
            self.iconbitmap(ROBOSTUDIO_ICON_PATH)

        self.running = False
        self.config: AppConfig | None = None
        self.device = None
        self.motion_controller: UiMotionController | None = None
        self.state: JoystickState | None = None
        self.logic: ControlLogic | None = None
        self.planner: VelocityPlanner | None = None
        self.last_sent_command: MotionCommand | None = None
        self.last_sent_at = 0.0
        self.sent_active_command = False
        self.last_runtime_log_at = 0.0
        self.last_runtime_log_signature = ""

        self.config_path_var = tk.StringVar(value=DEFAULT_CONFIG_PATH)
        self.input_backend_var = tk.StringVar(value="xinput" if sys.platform.startswith("win") else "pygame")
        self.device_var = tk.StringVar(value="/dev/input/js0")
        self.pygame_index_var = tk.StringVar(value="0")
        self.transport_var = tk.StringVar(value="console")
        self.robot_ip_var = tk.StringVar(value="192.168.11.7")
        self.robot_port_var = tk.StringVar(value="1448")
        self.api_path_var = tk.StringVar(value="/api/core/motion/v1/actions")
        self.api_url_var = tk.StringVar(value="http://192.168.11.7:1448/api/core/motion/v1/actions")
        self.api_mode_var = tk.StringVar(value="manual_action")
        self.guard_var = tk.BooleanVar(value=True)
        self.allow_takeover_var = tk.BooleanVar(value=False)
        self.mapping_mode_var = tk.BooleanVar(value=False)
        self.max_vx_var = tk.StringVar(value="0.5")
        self.max_vy_var = tk.StringVar(value="0.3")
        self.max_omega_var = tk.StringVar(value="0.6")
        self.deadzone_var = tk.StringVar(value="0.08")

        self.status_var = tk.StringVar(value="已停止")
        self.mode_var = tk.StringVar(value="-")
        self.velocity_var = tk.StringVar(value="vx=+0.000  vy=+0.000  omega=+0.000")
        self.axes_var = tk.StringVar(value="-")
        self.buttons_var = tk.StringVar(value="-")
        self.hats_var = tk.StringVar(value="-")

        self.demo_robot_ip_var = tk.StringVar(value=self.robot_ip_var.get())
        self.demo_robot_port_var = tk.StringVar(value=self.robot_port_var.get())
        self.demo_connection_var = tk.StringVar(value="未检测")
        self.demo_pose_var = tk.StringVar(value="-")
        self.demo_status_var = tk.StringVar(value="未开始")
        self.demo_target_var = tk.StringVar(value="当前目标：-")
        self.demo_progress_var = tk.StringVar(value="进度：-")
        self.demo_status_display_var = tk.StringVar(value="未开始")
        self.demo_target_display_var = tk.StringVar(value="-")
        self.demo_progress_display_var = tk.StringVar(value="-")
        self.demo_rounds_var = tk.StringVar(value="1")
        self.demo_loop_forever_var = tk.BooleanVar(value=False)
        self.demo_speed_ratio_var = tk.StringVar(value=str(DEFAULT_SPEED_RATIO))
        self.demo_precise_alignment_var = tk.BooleanVar(value=False)
        self.demo_wait_after_arrival_var = tk.BooleanVar(value=False)
        self.demo_waypoint_mode_var = tk.StringVar(value=NAVIGATION_MODES[0].label)
        self.demo_waypoint_control_mode_var = tk.StringVar(value=CONTROL_MODES[0].label)
        self.demo_track_strategy_var = tk.StringVar(value=DEMO_TRACK_STRATEGY_AUTO)
        self.demo_track_choice_var = tk.StringVar()
        self.demo_track_yaw_mode_var = tk.StringVar(value=YAW_MODE_LABELS[2])
        self.demo_track_hold_yaw_var = tk.StringVar(value="0.0")
        self.demo_track_target_yaw_var = tk.StringVar(value="0.0")
        self.demo_track_use_station_yaw_var = tk.BooleanVar(value=False)
        self.demo_end_action_var = tk.StringVar(value="停留在原点")
        self.demo_reloc_use_area_var = tk.BooleanVar(value=False)
        self.demo_reloc_x_var = tk.StringVar(value="8.0")
        self.demo_reloc_y_var = tk.StringVar(value="3.0")
        self.demo_reloc_width_var = tk.StringVar(value="4.0")
        self.demo_reloc_height_var = tk.StringVar(value="4.0")
        self.demo_remote_lateral_var = tk.BooleanVar(value=False)
        self.demo_remote_linear_speed_var = tk.StringVar(value="0.20")
        self.demo_remote_lateral_speed_var = tk.StringVar(value="0.15")
        self.demo_remote_angular_speed_var = tk.StringVar(value="0.35")
        self.demo_remote_status_var = tk.StringVar(value="电脑遥控：请使用 http + manual_action")
        self.demo_remote_chassis_var = tk.StringVar(value="底盘模型：未检测")
        self.demo_log_api_calls_var = tk.BooleanVar(value=True)
        self.demo_log_remote_commands_var = tk.BooleanVar(value=False)
        self.demo_log_api_calls_enabled = True
        self.demo_log_remote_commands_enabled = False
        self._network_syncing = False
        self.demo_save_busy = False
        self.demo_recover_busy = False
        self.demo_pose_refresh_busy = False
        self.demo_pose_refresh_failures = 0
        self.demo_closing = False
        self.demo_remote_motion_controller: UiMotionController | None = None
        self.demo_remote_config: AppConfig | None = None
        self.demo_remote_config_signature: tuple[str, str, str] | None = None
        self.demo_remote_active_direction: str | None = None
        self.demo_remote_active_keys: list[str] = []
        self.demo_remote_repeat_after_id: str | None = None
        self.demo_remote_buttons: dict[str, tk.Button] = {}
        self.demo_remote_default_bg: str | None = None
        self.demo_chassis_motion_model: str | None = None
        self.demo_lateral_supported: bool | None = None
        self.demo_pois: list[DemoPoi] = []
        self.demo_poi_by_row: dict[str, DemoPoi] = {}
        self.demo_route: list[PatrolWaypoint] = []
        self.demo_selected_order: list[str] = []
        self.virtual_track_catalog = TrackCatalog(tracks=(), stations=())
        self.virtual_track_aliases: dict[int, str] = {}
        self.demo_track_choice_by_label: dict[str, VirtualTrack] = {}
        for variable in (self.transport_var, self.api_mode_var, self.mapping_mode_var):
            variable.trace_add("write", lambda *_args: self._demo_remote_update_availability())
        for variable in (self.demo_status_var, self.demo_target_var, self.demo_progress_var):
            variable.trace_add("write", self._demo_update_status_summary)
        for variable in (self.demo_log_api_calls_var, self.demo_log_remote_commands_var):
            variable.trace_add("write", self._demo_sync_log_switches)
        for variable in (self.robot_ip_var, self.robot_port_var):
            variable.trace_add("write", self._sync_demo_network_from_joystick)
        for variable in (self.demo_robot_ip_var, self.demo_robot_port_var):
            variable.trace_add("write", self._sync_joystick_network_from_demo)
        self.patrol_controller = PatrolController(
            self._create_demo_client,
            self._handle_patrol_snapshot,
            self._demo_log,
        )
        self._build_ui()
        self._load_config_to_form(DEFAULT_CONFIG_PATH)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        notebook = ttk.Notebook(self)
        self.notebook = notebook
        notebook.grid(row=0, column=0, sticky="nsew")
        joystick_tab = ttk.Frame(notebook)
        demo_tab = ttk.Frame(notebook)
        virtual_track_tab = ttk.Frame(notebook)
        virtual_wall_tab = ttk.Frame(notebook)
        self.demo_tab = demo_tab
        notebook.add(demo_tab, text="演示任务")
        notebook.add(virtual_track_tab, text="虚拟轨道")
        notebook.add(virtual_wall_tab, text="虚拟墙")
        notebook.add(joystick_tab, text="摇杆控制")
        notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed)
        for keysym in DEMO_REMOTE_KEY_DIRECTIONS:
            self.bind_all(f"<KeyPress-{keysym}>", self._demo_remote_key_press)
            self.bind_all(f"<KeyRelease-{keysym}>", self._demo_remote_key_release)

        parent = joystick_tab
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(3, weight=1)

        config_frame = ttk.LabelFrame(parent, text="基础配置")
        config_frame.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 6))
        config_frame.columnconfigure(1, weight=1)
        config_frame.columnconfigure(3, weight=1)

        ttk.Label(config_frame, text="配置文件 Config").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        ttk.Entry(config_frame, textvariable=self.config_path_var).grid(row=0, column=1, sticky="ew", padx=8, pady=6)
        ttk.Button(config_frame, text="浏览", command=self._browse_config).grid(row=0, column=2, sticky="w", padx=8)

        ttk.Label(config_frame, text="输入后端 Input").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        ttk.Combobox(
            config_frame,
            textvariable=self.input_backend_var,
            values=("xinput", "pygame", "linuxjs", "auto"),
            state="readonly",
            width=12,
        ).grid(row=1, column=1, sticky="w", padx=8, pady=6)
        ttk.Label(config_frame, text="Linux设备 Device").grid(row=1, column=2, sticky="w", padx=8, pady=6)
        ttk.Entry(config_frame, textvariable=self.device_var).grid(row=1, column=3, sticky="ew", padx=8, pady=6)
        ttk.Label(config_frame, text="手柄序号 Index").grid(row=1, column=4, sticky="w", padx=8, pady=6)
        ttk.Entry(config_frame, textvariable=self.pygame_index_var, width=6).grid(row=1, column=5, padx=8, pady=6)

        ttk.Label(config_frame, text="输出方式 Transport").grid(row=2, column=0, sticky="w", padx=8, pady=6)
        ttk.Combobox(
            config_frame,
            textvariable=self.transport_var,
            values=("console", "http"),
            state="readonly",
            width=12,
        ).grid(row=2, column=1, sticky="w", padx=8, pady=6)
        ttk.Label(config_frame, text="API模式 API Mode").grid(row=2, column=2, sticky="w", padx=8, pady=6)
        ttk.Combobox(
            config_frame,
            textvariable=self.api_mode_var,
            values=("manual_action", "speed"),
            state="readonly",
            width=14,
        ).grid(row=2, column=3, sticky="w", padx=8, pady=6)
        ttk.Checkbutton(config_frame, text="保护当前导航 Guard", variable=self.guard_var).grid(
            row=2, column=4, sticky="w", padx=8
        )
        ttk.Checkbutton(config_frame, text="允许接管 Takeover", variable=self.allow_takeover_var).grid(
            row=2, column=5, sticky="w", padx=8
        )

        ttk.Label(config_frame, text="机器人IP Robot IP").grid(row=3, column=0, sticky="w", padx=8, pady=6)
        ttk.Entry(config_frame, textvariable=self.robot_ip_var, width=16).grid(
            row=3, column=1, sticky="w", padx=8, pady=6
        )
        ttk.Label(config_frame, text="端口 Port").grid(row=3, column=2, sticky="w", padx=8, pady=6)
        ttk.Entry(config_frame, textvariable=self.robot_port_var, width=8).grid(
            row=3, column=3, sticky="w", padx=8, pady=6
        )
        ttk.Label(config_frame, text="接口路径 API Path").grid(row=3, column=4, sticky="w", padx=8, pady=6)
        ttk.Entry(config_frame, textvariable=self.api_path_var, width=34).grid(
            row=3, column=5, sticky="ew", padx=8, pady=6
        )

        ttk.Label(config_frame, text="API URL").grid(row=4, column=0, sticky="w", padx=8, pady=6)
        ttk.Entry(config_frame, textvariable=self.api_url_var).grid(
            row=4, column=1, columnspan=4, sticky="ew", padx=8, pady=6
        )
        ttk.Button(config_frame, text="生成URL", command=self._build_url_from_parts).grid(
            row=4, column=5, sticky="ew", padx=8, pady=6
        )

        speed_frame = ttk.LabelFrame(parent, text="速度参数")
        speed_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=6)
        for column in range(8):
            speed_frame.columnconfigure(column, weight=1)
        self._labeled_entry(speed_frame, "Max vx", self.max_vx_var, 0)
        self._labeled_entry(speed_frame, "Max vy 横移", self.max_vy_var, 2)
        self._labeled_entry(speed_frame, "Max omega", self.max_omega_var, 4)
        self._labeled_entry(speed_frame, "Deadzone", self.deadzone_var, 6)

        controls = ttk.Frame(parent)
        controls.grid(row=2, column=0, sticky="ew", padx=12, pady=6)
        ttk.Button(controls, text="开始 Start", command=self._start).pack(side="left")
        ttk.Button(controls, text="停止 Stop", command=self._stop).pack(side="left", padx=8)
        ttk.Button(controls, text="检测手柄", command=self._detect_devices).pack(side="left")
        ttk.Button(controls, text="测试机器人API", command=self._test_robot_api).pack(side="left", padx=8)
        ttk.Checkbutton(controls, text="映射模式 Mapping", variable=self.mapping_mode_var).pack(side="left", padx=16)
        ttk.Label(controls, textvariable=self.status_var).pack(side="right")

        body = ttk.PanedWindow(parent, orient=tk.VERTICAL)
        body.grid(row=3, column=0, sticky="nsew", padx=12, pady=(6, 12))

        telemetry = ttk.LabelFrame(body, text="运行状态")
        telemetry.columnconfigure(1, weight=1)
        ttk.Label(telemetry, text="模式 Mode").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        ttk.Label(telemetry, textvariable=self.mode_var).grid(row=0, column=1, sticky="w", padx=8, pady=6)
        ttk.Label(telemetry, text="速度 Velocity").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        ttk.Label(telemetry, textvariable=self.velocity_var).grid(row=1, column=1, sticky="w", padx=8, pady=6)
        ttk.Label(telemetry, text="摇杆/轴 Axes").grid(row=2, column=0, sticky="nw", padx=8, pady=6)
        ttk.Label(telemetry, textvariable=self.axes_var, wraplength=820).grid(row=2, column=1, sticky="w", padx=8, pady=6)
        ttk.Label(telemetry, text="按钮 Buttons").grid(row=3, column=0, sticky="nw", padx=8, pady=6)
        ttk.Label(telemetry, textvariable=self.buttons_var, wraplength=820).grid(
            row=3, column=1, sticky="w", padx=8, pady=6
        )
        ttk.Label(telemetry, text="十字键 Hats").grid(row=4, column=0, sticky="nw", padx=8, pady=6)
        ttk.Label(telemetry, textvariable=self.hats_var, wraplength=820).grid(
            row=4, column=1, sticky="w", padx=8, pady=6
        )

        log_frame = ttk.LabelFrame(body, text="日志")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log_text = scrolledtext.ScrolledText(log_frame, height=8, state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)

        body.add(telemetry, weight=1)
        body.add(log_frame, weight=3)
        self._build_demo_ui(demo_tab)
        self.virtual_track_panel = VirtualTrackPanel(
            virtual_track_tab,
            host_var=self.demo_robot_ip_var,
            port_var=self.demo_robot_port_var,
            connection_var=self.demo_connection_var,
            client_factory=self._create_demo_client,
            shared_log=self._demo_log,
            save_map=self._demo_save_map,
            test_track=self._demo_test_virtual_track,
            tracks_changed=self._virtual_tracks_changed,
        )
        self.virtual_track_panel.pack(fill="both", expand=True)
        self.virtual_wall_panel = VirtualWallPanel(
            virtual_wall_tab,
            host_var=self.demo_robot_ip_var,
            port_var=self.demo_robot_port_var,
            connection_var=self.demo_connection_var,
            client_factory=self._create_demo_client,
            shared_log=self._demo_log,
            save_map=self._demo_save_map,
            edit_guard=self._map_edit_block_reason,
        )
        self.virtual_wall_panel.pack(fill="both", expand=True)


    def _build_demo_ui(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=0)
        parent.rowconfigure(1, weight=4)
        parent.rowconfigure(2, weight=0)
        parent.rowconfigure(3, weight=5)

        header = ttk.LabelFrame(parent, text="机器人连接")
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 3))
        header.columnconfigure(15, weight=1)
        ttk.Label(header, text="机器人IP").grid(row=0, column=0, sticky="w", padx=(8, 3), pady=4)
        ttk.Entry(header, textvariable=self.demo_robot_ip_var, width=15).grid(row=0, column=1, sticky="w", padx=3, pady=4)
        ttk.Label(header, text="端口").grid(row=0, column=2, sticky="w", padx=(8, 3), pady=4)
        ttk.Entry(header, textvariable=self.demo_robot_port_var, width=7).grid(row=0, column=3, sticky="w", padx=3, pady=4)
        ttk.Button(header, text="检测连接", command=self._demo_test_connection).grid(row=0, column=4, padx=4, pady=4)
        ttk.Button(header, text="刷新POI", command=self._demo_refresh_pois).grid(row=0, column=5, padx=4, pady=4)
        ttk.Button(header, text="保存地图", command=self._demo_save_map).grid(row=0, column=6, padx=4, pady=4)
        ttk.Button(header, text="回充电桩", command=self._demo_go_home).grid(row=0, column=7, padx=4, pady=4)
        ttk.Label(header, textvariable=self.demo_connection_var, width=10).grid(row=0, column=8, sticky="w", padx=(8, 4), pady=4)
        ttk.Label(header, text="当前位置").grid(row=0, column=9, sticky="w", padx=(8, 3), pady=4)
        ttk.Label(header, textvariable=self.demo_pose_var, width=30).grid(row=0, column=10, columnspan=5, sticky="w", padx=3, pady=4)

        reloc_frame = ttk.Frame(header)
        reloc_frame.grid(row=1, column=0, columnspan=15, sticky="w", padx=(8, 2), pady=(0, 3))
        ttk.Button(reloc_frame, text="重定位", command=self._demo_recover_localization).pack(side="left")
        ttk.Checkbutton(reloc_frame, text="限定区域", variable=self.demo_reloc_use_area_var).pack(side="left", padx=(8, 6))
        ttk.Label(reloc_frame, text="X").pack(side="left")
        ttk.Entry(reloc_frame, textvariable=self.demo_reloc_x_var, width=7).pack(side="left", padx=(2, 6))
        ttk.Label(reloc_frame, text="Y").pack(side="left")
        ttk.Entry(reloc_frame, textvariable=self.demo_reloc_y_var, width=7).pack(side="left", padx=(2, 6))
        ttk.Label(reloc_frame, text="Width").pack(side="left")
        ttk.Entry(reloc_frame, textvariable=self.demo_reloc_width_var, width=7).pack(side="left", padx=(2, 6))
        ttk.Label(reloc_frame, text="Height").pack(side="left")
        ttk.Entry(reloc_frame, textvariable=self.demo_reloc_height_var, width=7).pack(side="left", padx=(2, 8))
        ttk.Label(reloc_frame, text="不勾选时执行全局重定位").pack(side="left")

        main = ttk.PanedWindow(parent, orient=tk.HORIZONTAL)
        main.grid(row=1, column=0, sticky="nsew", padx=10, pady=4)

        poi_frame = ttk.LabelFrame(main, text="POI 列表")
        poi_frame.rowconfigure(1, weight=1)
        poi_frame.columnconfigure(0, weight=1)
        poi_buttons = ttk.Frame(poi_frame)
        poi_buttons.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        ttk.Button(poi_buttons, text="当前位置新增", command=self._demo_add_poi_from_current).pack(side="left")
        ttk.Button(poi_buttons, text="手动新增", command=self._demo_add_poi_manual).pack(side="left", padx=6)
        ttk.Button(poi_buttons, text="加入路线", command=self._demo_add_selected_pois_to_route).pack(side="left")
        ttk.Button(poi_buttons, text="删除POI", command=self._demo_delete_selected_pois).pack(side="left", padx=6)

        poi_columns = ("name", "x", "y", "yaw")
        self.demo_poi_tree = ttk.Treeview(poi_frame, columns=poi_columns, show="headings", selectmode="extended", height=4)
        self.demo_poi_tree.heading("name", text="POI")
        self.demo_poi_tree.heading("x", text="X")
        self.demo_poi_tree.heading("y", text="Y")
        self.demo_poi_tree.heading("yaw", text="Yaw")
        self.demo_poi_tree.column("name", width=118, anchor="w", stretch=False)
        self.demo_poi_tree.column("x", width=76, anchor="e", stretch=False)
        self.demo_poi_tree.column("y", width=76, anchor="e", stretch=False)
        self.demo_poi_tree.column("yaw", width=76, anchor="e", stretch=False)
        self.demo_poi_tree.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.demo_poi_tree.bind("<Double-1>", self._demo_add_selected_pois_to_route)

        route_frame = ttk.LabelFrame(main, text="巡逻路线")
        route_frame.rowconfigure(4, weight=1)
        route_frame.columnconfigure(0, weight=1)

        route_tools = ttk.Frame(route_frame)
        route_tools.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 3))
        ttk.Label(route_tools, text="导航模式").pack(side="left")
        self.demo_waypoint_mode_combo = ttk.Combobox(
            route_tools,
            textvariable=self.demo_waypoint_mode_var,
            values=[mode.label for mode in NAVIGATION_MODES],
            state="readonly",
            width=12,
        )
        self.demo_waypoint_mode_combo.pack(side="left", padx=6)
        ttk.Label(route_tools, text="控制模式").pack(side="left", padx=(10, 0))
        self.demo_waypoint_control_mode_combo = ttk.Combobox(
            route_tools,
            textvariable=self.demo_waypoint_control_mode_var,
            values=[mode.label for mode in CONTROL_MODES],
            state="readonly",
            width=14,
        )
        self.demo_waypoint_control_mode_combo.pack(side="left", padx=6)
        ttk.Button(route_tools, text="应用到选中路线点", command=self._demo_apply_mode_to_route_selection).pack(side="left")
        self.demo_waypoint_mode_combo.bind("<<ComboboxSelected>>", self._demo_track_controls_changed)

        track_tools = ttk.Frame(route_frame)
        track_tools.grid(row=1, column=0, sticky="ew", padx=6, pady=3)
        ttk.Label(track_tools, text="严格轨道策略").pack(side="left")
        self.demo_track_strategy_combo = ttk.Combobox(
            track_tools,
            textvariable=self.demo_track_strategy_var,
            values=(DEMO_TRACK_STRATEGY_AUTO, DEMO_TRACK_STRATEGY_SINGLE),
            state="disabled",
            width=25,
        )
        self.demo_track_strategy_combo.pack(side="left", padx=6)
        self.demo_track_strategy_combo.bind("<<ComboboxSelected>>", self._demo_track_controls_changed)
        ttk.Label(track_tools, text="轨道").pack(side="left", padx=(8, 0))
        self.demo_track_choice_combo = ttk.Combobox(
            track_tools,
            textvariable=self.demo_track_choice_var,
            state="disabled",
            width=28,
        )
        self.demo_track_choice_combo.pack(side="left", padx=6)
        ttk.Label(track_tools, text="覆盖航向").pack(side="left", padx=(8, 0))
        self.demo_track_yaw_mode_combo = ttk.Combobox(
            track_tools,
            textvariable=self.demo_track_yaw_mode_var,
            values=(YAW_MODE_LABELS[1], YAW_MODE_LABELS[2]),
            state="disabled",
            width=10,
        )
        self.demo_track_yaw_mode_combo.pack(side="left", padx=6)

        track_profile_tools = ttk.Frame(route_frame)
        track_profile_tools.grid(row=2, column=0, sticky="ew", padx=6, pady=(0, 3))
        ttk.Label(track_profile_tools, text="hold_yaw(rad)").pack(side="left")
        self.demo_track_hold_yaw_entry = ttk.Entry(track_profile_tools, textvariable=self.demo_track_hold_yaw_var, width=10, state="disabled")
        self.demo_track_hold_yaw_entry.pack(side="left", padx=6)
        ttk.Label(track_profile_tools, text="target_yaw(rad)").pack(side="left", padx=(8, 0))
        self.demo_track_target_yaw_entry = ttk.Entry(track_profile_tools, textvariable=self.demo_track_target_yaw_var, width=10, state="disabled")
        self.demo_track_target_yaw_entry.pack(side="left", padx=6)
        self.demo_track_use_station_yaw_check = ttk.Checkbutton(
            track_profile_tools,
            text="使用站点航向",
            variable=self.demo_track_use_station_yaw_var,
            state="disabled",
        )
        self.demo_track_use_station_yaw_check.pack(side="left", padx=8)
        ttk.Label(
            track_profile_tools,
            text="自动规划适合多轨道；指定单轨仅用于单条轨道调试",
        ).pack(side="left", padx=8)

        route_buttons = ttk.Frame(route_frame)
        route_buttons.grid(row=3, column=0, sticky="ew", padx=6, pady=3)
        ttk.Button(route_buttons, text="上移", command=lambda: self._demo_move_route_item(-1)).pack(side="left")
        ttk.Button(route_buttons, text="下移", command=lambda: self._demo_move_route_item(1)).pack(side="left", padx=6)
        ttk.Button(route_buttons, text="移除", command=self._demo_remove_route_selection).pack(side="left")
        ttk.Button(route_buttons, text="清空路线", command=self._demo_clear_route).pack(side="left", padx=6)

        route_columns = ("index", "name", "mode", "control_mode", "track", "x", "y", "yaw")
        self.demo_route_tree = ttk.Treeview(route_frame, columns=route_columns, show="headings", selectmode="extended", height=4)
        for column, title in (
            ("index", "#"),
            ("name", "POI"),
            ("mode", "导航模式"),
            ("control_mode", "控制模式"),
            ("track", "轨道策略"),
            ("x", "X"),
            ("y", "Y"),
            ("yaw", "Yaw"),
        ):
            self.demo_route_tree.heading(column, text=title)
        self.demo_route_tree.column("index", width=36, anchor="center", stretch=False)
        self.demo_route_tree.column("name", width=120, anchor="w", stretch=True)
        self.demo_route_tree.column("mode", width=86, anchor="center", stretch=False)
        self.demo_route_tree.column("control_mode", width=100, anchor="center", stretch=False)
        self.demo_route_tree.column("track", width=150, anchor="w", stretch=False)
        self.demo_route_tree.column("x", width=64, anchor="e", stretch=False)
        self.demo_route_tree.column("y", width=64, anchor="e", stretch=False)
        self.demo_route_tree.column("yaw", width=64, anchor="e", stretch=False)
        self.demo_route_tree.grid(row=4, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.demo_route_tree.bind("<<TreeviewSelect>>", self._demo_on_route_selection)

        main.add(poi_frame, weight=1)
        main.add(route_frame, weight=2)

        task_frame = ttk.LabelFrame(parent, text="任务控制")
        task_frame.grid(row=2, column=0, sticky="ew", padx=10, pady=4)
        for column in range(12):
            task_frame.columnconfigure(column, weight=0)
        task_frame.columnconfigure(11, weight=1)

        ttk.Label(task_frame, text="巡逻次数").grid(row=0, column=0, sticky="w", padx=(8, 4), pady=5)
        self.demo_rounds_spinbox = ttk.Spinbox(task_frame, from_=1, to=10000, textvariable=self.demo_rounds_var, width=8)
        self.demo_rounds_spinbox.grid(row=0, column=1, sticky="w", padx=4, pady=5)
        ttk.Checkbutton(task_frame, text="一直循环", variable=self.demo_loop_forever_var, command=self._demo_on_loop_forever_changed).grid(row=0, column=2, sticky="w", padx=6, pady=5)
        ttk.Label(task_frame, text="speed_ratio").grid(row=0, column=3, sticky="w", padx=(12, 4), pady=5)
        ttk.Entry(task_frame, textvariable=self.demo_speed_ratio_var, width=8).grid(row=0, column=4, sticky="w", padx=4, pady=5)
        ttk.Label(task_frame, text="结束后").grid(row=0, column=5, sticky="w", padx=(12, 4), pady=5)
        ttk.Radiobutton(task_frame, text="停留原点", variable=self.demo_end_action_var, value="停留在原点").grid(row=0, column=6, sticky="w", padx=4, pady=5)
        ttk.Radiobutton(task_frame, text="回充电桩", variable=self.demo_end_action_var, value="回充电桩").grid(row=0, column=7, sticky="w", padx=4, pady=5)
        ttk.Checkbutton(
            task_frame,
            text="到点成功后执行最后一段精确对位",
            variable=self.demo_precise_alignment_var,
        ).grid(row=1, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 5))
        ttk.Checkbutton(
            task_frame,
            text="到点后等待继续",
            variable=self.demo_wait_after_arrival_var,
        ).grid(row=1, column=3, columnspan=2, sticky="w", padx=8, pady=(0, 5))

        actions = ttk.Frame(task_frame)
        actions.grid(row=1, column=5, columnspan=4, sticky="ew", padx=(12, 8), pady=(0, 5))
        self.demo_start_button = ttk.Button(actions, text="开始巡逻", command=self._demo_start_patrol)
        self.demo_start_button.pack(side="left", fill="x", expand=True)
        self.demo_continue_button = ttk.Button(actions, text="继续下一点", command=self._demo_continue_patrol, state="disabled")
        self.demo_continue_button.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.demo_stop_button = ttk.Button(actions, text="停止巡逻", command=self._demo_stop_patrol, state="disabled")
        self.demo_stop_button.pack(side="left", fill="x", expand=True, padx=(8, 0))

        status_bar = ttk.Frame(task_frame)
        status_bar.grid(row=2, column=0, columnspan=12, sticky="w", padx=8, pady=(0, 5))
        self.demo_status_dot = tk.Canvas(status_bar, width=10, height=10, highlightthickness=0)
        self.demo_status_dot.grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.demo_status_dot_item = self.demo_status_dot.create_oval(1, 1, 9, 9, fill=DEMO_STATUS_DOT_COLORS["idle"], outline="")
        self._demo_add_status_field(
            status_bar,
            1,
            "状态",
            self.demo_status_display_var,
            self.demo_status_var,
            DEMO_STATUS_VALUE_CHARS,
        )
        self._demo_add_status_field(
            status_bar,
            3,
            "当前目标",
            self.demo_target_display_var,
            self.demo_target_var,
            DEMO_TARGET_VALUE_CHARS,
        )
        self._demo_add_status_field(
            status_bar,
            5,
            "进度",
            self.demo_progress_display_var,
            self.demo_progress_var,
            DEMO_PROGRESS_VALUE_CHARS,
        )
        self._demo_update_status_summary()

        bottom = ttk.Frame(parent)
        bottom.grid(row=3, column=0, sticky="nsew", padx=10, pady=(4, 10))
        bottom.columnconfigure(0, weight=0, minsize=300)
        bottom.columnconfigure(1, weight=1)
        bottom.rowconfigure(0, weight=1, minsize=250)

        remote_frame = ttk.LabelFrame(bottom, text="电脑端遥控")
        remote_frame.grid(row=0, column=0, sticky="nsw", padx=(0, 8), pady=0)
        remote_frame.configure(width=300, height=250)
        remote_frame.grid_propagate(False)
        remote_frame.columnconfigure(0, weight=1)
        remote_frame.columnconfigure(1, weight=1)
        remote_frame.columnconfigure(2, weight=1)
        remote_frame.rowconfigure(7, weight=1)
        ttk.Checkbutton(
            remote_frame,
            text="使能横向移动",
            variable=self.demo_remote_lateral_var,
            command=self._demo_remote_on_lateral_toggle,
        ).grid(row=0, column=0, columnspan=3, sticky="w", padx=8, pady=(6, 1))
        ttk.Label(remote_frame, textvariable=self.demo_remote_status_var, wraplength=270).grid(
            row=1, column=0, columnspan=3, sticky="w", padx=8, pady=0
        )
        ttk.Label(remote_frame, textvariable=self.demo_remote_chassis_var, wraplength=270).grid(
            row=2, column=0, columnspan=3, sticky="w", padx=8, pady=(0, 2)
        )
        speed_row = ttk.Frame(remote_frame)
        speed_row.grid(row=3, column=0, columnspan=3, sticky="ew", padx=8, pady=(0, 2))
        ttk.Label(speed_row, text="线").pack(side="left")
        ttk.Entry(speed_row, textvariable=self.demo_remote_linear_speed_var, width=5).pack(side="left", padx=(2, 6))
        ttk.Label(speed_row, text="横").pack(side="left")
        ttk.Entry(speed_row, textvariable=self.demo_remote_lateral_speed_var, width=5).pack(side="left", padx=(2, 6))
        ttk.Label(speed_row, text="角").pack(side="left")
        ttk.Entry(speed_row, textvariable=self.demo_remote_angular_speed_var, width=5).pack(side="left", padx=(2, 0))
        self._demo_remote_add_button(remote_frame, "forward", "前", 4, 1)
        self._demo_remote_add_button(remote_frame, "left", "左", 5, 0)
        self._demo_remote_stop_button = tk.Button(remote_frame, text="停止", width=6, height=1, takefocus=False, command=self._demo_remote_stop)
        self._demo_remote_stop_button.grid(row=5, column=1, padx=3, pady=2, sticky="nsew")
        self._demo_remote_add_button(remote_frame, "right", "右", 5, 2)
        self._demo_remote_add_button(remote_frame, "back", "后", 6, 1)

        log_frame = ttk.LabelFrame(bottom, text="演示日志")
        log_frame.grid(row=0, column=1, sticky="nsew", padx=(0, 0), pady=0)
        log_frame.rowconfigure(1, weight=1)
        log_frame.columnconfigure(0, weight=1)

        log_tools = ttk.Frame(log_frame)
        log_tools.grid(row=0, column=0, sticky="ew", padx=8, pady=(5, 2))
        log_tools.columnconfigure(0, weight=1)
        ttk.Checkbutton(log_tools, text="记录 API 调用", variable=self.demo_log_api_calls_var).grid(row=0, column=1, sticky="e")
        ttk.Checkbutton(log_tools, text="记录遥控指令", variable=self.demo_log_remote_commands_var).grid(
            row=0, column=2, sticky="e", padx=(8, 0)
        )
        ttk.Button(log_tools, text="清空日志", command=self._demo_clear_log).grid(row=0, column=3, sticky="e", padx=(8, 0))

        self.demo_log_text = scrolledtext.ScrolledText(log_frame, height=8, state="disabled")
        self.demo_log_text.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))

        self._demo_render_route()
        self._demo_track_controls_changed()
        self._demo_remote_update_availability()
        self.after(300, self._demo_auto_refresh_pose)

    def _demo_add_status_field(
        self,
        parent: ttk.Frame,
        column: int,
        title: str,
        display_var: tk.StringVar,
        full_var: tk.StringVar,
        width: int,
    ) -> None:
        ttk.Label(parent, text=title, width=8 if title == "当前目标" else 4, anchor="w").grid(
            row=0, column=column, sticky="w", padx=(0, 3)
        )
        value_label = ttk.Label(parent, textvariable=display_var, width=width, anchor="w")
        value_label.grid(row=0, column=column + 1, sticky="w", padx=(0, 16))
        VariableTooltip(value_label, full_var)

    def _demo_update_status_summary(self, *_args) -> None:
        status = self._demo_strip_summary_prefix(self.demo_status_var.get(), "当前状态")
        target = self._demo_strip_summary_prefix(self.demo_target_var.get(), "当前目标")
        progress = self._demo_format_progress_summary(self.demo_progress_var.get())
        self.demo_status_display_var.set(self._demo_ellipsize(status, DEMO_STATUS_VALUE_CHARS))
        self.demo_target_display_var.set(self._demo_ellipsize(target, DEMO_TARGET_VALUE_CHARS))
        self.demo_progress_display_var.set(self._demo_ellipsize(progress, DEMO_PROGRESS_VALUE_CHARS))
        self._demo_update_status_dot(status)

    def _demo_strip_summary_prefix(self, value: str, prefix: str) -> str:
        text = value.strip()
        for separator in ("：", ":"):
            label = prefix + separator
            if text.startswith(label):
                return text[len(label):].strip() or "-"
        return text or "-"

    def _demo_format_progress_summary(self, value: str) -> str:
        text = self._demo_strip_summary_prefix(value, "进度")
        if text == "-":
            return text
        numbers = re.findall(r"\d+", text)
        if len(numbers) >= 4:
            return f"{numbers[0]}/{numbers[1]}轮 {numbers[2]}/{numbers[3]}点"
        if len(numbers) >= 2:
            return f"{numbers[0]} / {numbers[1]}"
        return text

    def _demo_ellipsize(self, value: str, max_chars: int) -> str:
        text = value.strip() or "-"
        if len(text) <= max_chars:
            return text
        return text[: max_chars - 1] + "…"

    def _demo_update_status_dot(self, status: str) -> None:
        dot = getattr(self, "demo_status_dot", None)
        item = getattr(self, "demo_status_dot_item", None)
        if dot is None or item is None:
            return
        text = status.strip()
        if any(keyword in text for keyword in ("失败", "异常", "错误", "不可用")):
            color = DEMO_STATUS_DOT_COLORS["error"]
        elif any(keyword in text for keyword in ("等待", "暂停", "建图模式")):
            color = DEMO_STATUS_DOT_COLORS["paused"]
        elif any(keyword in text for keyword in ("完成", "成功", "已回充")):
            color = DEMO_STATUS_DOT_COLORS["done"]
        elif any(keyword in text for keyword in ("停止", "未开始", "取消")):
            color = DEMO_STATUS_DOT_COLORS["idle"]
        elif any(keyword in text for keyword in ("运行", "正在", "前往", "巡逻", "重定位", "保存", "下发")):
            color = DEMO_STATUS_DOT_COLORS["running"]
        else:
            color = DEMO_STATUS_DOT_COLORS["idle"]
        dot.itemconfigure(item, fill=color)

    def _demo_remote_add_button(
        self,
        parent: ttk.Frame,
        direction: str,
        text: str,
        row: int,
        column: int,
    ) -> None:
        button = tk.Button(parent, text=text, width=6, height=1, takefocus=False, relief="raised")
        button.grid(row=row, column=column, padx=3, pady=2, sticky="nsew")
        button.bind("<ButtonPress-1>", lambda _event, value=direction: self._demo_remote_button_press(value))
        button.bind("<ButtonRelease-1>", lambda _event, value=direction: self._demo_remote_button_release(value))
        self.demo_remote_buttons[direction] = button
        if self.demo_remote_default_bg is None:
            self.demo_remote_default_bg = button.cget("background")

    def _labeled_entry(self, parent: ttk.Frame, label: str, variable: tk.StringVar, column: int) -> None:
        ttk.Label(parent, text=label).grid(row=0, column=column, sticky="w", padx=8, pady=8)
        ttk.Entry(parent, textvariable=variable, width=10).grid(row=0, column=column + 1, sticky="w", padx=8, pady=8)

    def _browse_config(self) -> None:
        path = filedialog.askopenfilename(
            title="选择手柄配置文件",
            filetypes=(("YAML", "*.yaml *.yml"), ("JSON", "*.json"), ("所有文件", "*.*")),
        )
        if path:
            self.config_path_var.set(path)
            self._load_config_to_form(path)

    def _load_config_to_form(self, path: str) -> None:
        try:
            config = load_config(path)
        except Exception as exc:
            messagebox.showerror("配置文件错误", str(exc))
            return
        self.input_backend_var.set(
            config.input_backend if config.input_backend != "auto"
            else ("xinput" if sys.platform.startswith("win") else "pygame")
        )
        self.device_var.set(config.device)
        self.pygame_index_var.set(str(config.pygame_index))
        self.transport_var.set(config.robot.transport)
        self.api_url_var.set(config.robot.api_url)
        self._split_url_to_parts(config.robot.api_url)
        self.demo_robot_ip_var.set(self.robot_ip_var.get())
        self.demo_robot_port_var.set(self.robot_port_var.get())
        self.api_mode_var.set(config.robot.api_mode)
        self.guard_var.set(config.robot.current_action_guard)
        self.allow_takeover_var.set(config.robot.allow_takeover)
        self.max_vx_var.set(str(config.control.max_vx))
        self.max_vy_var.set(str(config.control.max_vy))
        self.max_omega_var.set(str(config.control.max_omega))
        self.deadzone_var.set(str(config.control.deadzone))

    def _start(self) -> None:
        if self.running:
            return
        try:
            config = self._build_config()
            device = create_input_device(config)
        except Exception as exc:
            message = friendly_start_error(exc)
            messagebox.showerror("启动失败", message)
            self._append_log("ERROR " + message)
            return

        self.status_var.set("运行中")
        self._append_log("开始读取手柄")
        self._append_log(f"输入设备: {device.name}")
        self._append_log(f"输出方式: {config.robot.transport}")

        self.config = config
        self.device = device
        self.motion_controller = UiMotionController(config, self._post_controller_event)
        self.state = JoystickState()
        self.logic = ControlLogic(config.buttons, config.control)
        self.planner = VelocityPlanner(config)
        self.last_sent_command = None
        self.last_sent_at = 0.0
        self.sent_active_command = False
        self.last_runtime_log_at = 0.0
        self.last_runtime_log_signature = ""
        self.running = True
        if self.mapping_mode_var.get():
            self._append_log("映射模式已开启：只读取手柄，不会输出机器人速度")
        elif config.robot.transport == "console":
            self._append_log("当前输出方式是 console：只打印速度，不会控制机器人；实车验证请切换到 http")
        else:
            self._append_log(
                f"HTTP遥控已准备：Guard={config.robot.current_action_guard} "
                f"AllowTakeover={config.robot.allow_takeover} API={config.robot.api_url}"
            )
        if config.control.max_vy == 0:
            self._append_log("横移已禁用：左摇杆左右不会输出 vy，旋转仅由右摇杆左右控制")
        self.after(20, self._poll_controller)

    def _detect_devices(self) -> None:
        self._append_log("检测手柄设备")
        for line in describe_input_devices():
            self._append_log(line)

    def _build_url_from_parts(self) -> None:
        path = self.api_path_var.get().strip()
        if not path.startswith("/"):
            path = "/" + path
        self.api_url_var.set(f"http://{self.robot_ip_var.get().strip()}:{self.robot_port_var.get().strip()}{path}")
        self._demo_remote_close_controller()
        self._append_log(f"API URL: {self.api_url_var.get()}")

    def _split_url_to_parts(self, url: str) -> None:
        parsed = urllib.parse.urlparse(url)
        if parsed.hostname:
            self.robot_ip_var.set(parsed.hostname)
        if parsed.port:
            self.robot_port_var.set(str(parsed.port))
        if parsed.path:
            self.api_path_var.set(parsed.path)

    def _set_var_if_changed(self, variable: tk.StringVar, value: str) -> None:
        if variable.get() != value:
            variable.set(value)

    def _sync_demo_network_from_joystick(self, *_args) -> None:
        if self._network_syncing:
            return
        self._network_syncing = True
        try:
            self._set_var_if_changed(self.demo_robot_ip_var, self.robot_ip_var.get())
            self._set_var_if_changed(self.demo_robot_port_var, self.robot_port_var.get())
            self._demo_remote_close_controller()
        finally:
            self._network_syncing = False

    def _sync_joystick_network_from_demo(self, *_args) -> None:
        if self._network_syncing:
            return
        self._network_syncing = True
        try:
            self._set_var_if_changed(self.robot_ip_var, self.demo_robot_ip_var.get())
            self._set_var_if_changed(self.robot_port_var, self.demo_robot_port_var.get())
            path = self.api_path_var.get().strip() or "/api/core/motion/v1/actions"
            if not path.startswith("/"):
                path = "/" + path
            self.api_url_var.set(
                f"http://{self.robot_ip_var.get().strip()}:{self.robot_port_var.get().strip()}{path}"
            )
            self._demo_remote_close_controller()
        finally:
            self._network_syncing = False

    def _test_robot_api(self) -> None:
        self._build_url_from_parts()
        current_action_url = self._current_action_url(self.api_url_var.get())
        self._append_log(f"测试机器人API: GET {current_action_url}")
        request = urllib.request.Request(current_action_url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=1.0) as response:
                body = response.read().decode("utf-8", errors="replace")
            self._append_log(f"机器人API连接成功: HTTP 200 {body[:300]}")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 404:
                self._append_log("机器人API连接成功: HTTP 404，当前没有运动Action")
            else:
                self._append_log(f"机器人API错误: HTTP {exc.code} {exc.reason} {body[:300]}")
        except Exception as exc:
            self._append_log(f"机器人API不可达: {exc}")
            hint = self._build_ap_route_hint(self.robot_ip_var.get(), self.robot_port_var.get())
            if hint:
                self._append_log(hint)

    def _current_action_url(self, api_url: str) -> str:
        parsed = urllib.parse.urlparse(api_url)
        path = parsed.path.rstrip("/")
        if path.endswith("/actions"):
            current_path = path + "/:current"
        elif path.endswith("/speed"):
            current_path = path[: -len("/speed")] + "/actions/:current"
        else:
            current_path = path + "/actions/:current"
        return urllib.parse.urlunparse(parsed._replace(path=current_path))

    def _stop(self) -> None:
        if not self.running:
            return
        self._append_log("停止读取手柄")
        self.running = False
        if self.sent_active_command and self.motion_controller is not None:
            try:
                self.motion_controller.stop()
            except Exception as exc:
                self._append_log("ERROR stop failed: " + str(exc))
        if self.motion_controller is not None:
            self.motion_controller.close()
        if self.device is not None:
            try:
                self.device.close()
            except Exception as exc:
                self._append_log("ERROR close failed: " + str(exc))
        self.device = None
        self.motion_controller = None
        self.state = None
        self.logic = None
        self.planner = None
        self.status_var.set("已停止")
        self._demo_remote_update_availability()

    def _build_config(self) -> AppConfig:
        config = load_config(self.config_path_var.get())
        self._build_url_from_parts()
        deadzone = float(self.deadzone_var.get())
        control = control_with_default_profile_limits(
            config.control,
            float(self.max_vx_var.get()),
            float(self.max_vy_var.get()),
            float(self.max_omega_var.get()),
        )
        control = replace(
            control,
            deadzone=deadzone,
            deadzone_enter=deadzone,
            deadzone_exit=min(deadzone * 0.75, deadzone),
        )
        robot = replace(
            config.robot,
            transport=self.transport_var.get(),
            api_url=self.api_url_var.get(),
            api_mode=self.api_mode_var.get(),
            current_action_guard=self.guard_var.get(),
            allow_takeover=self.allow_takeover_var.get(),
        )
        return replace(
            config,
            input_backend=self.input_backend_var.get(),
            device=self.device_var.get(),
            pygame_index=int(self.pygame_index_var.get()),
            control=control,
            robot=robot,
        )

    def _build_demo_remote_config(self) -> AppConfig:
        config = load_config(self.config_path_var.get())
        deadzone = float(self.deadzone_var.get())
        control = control_with_default_profile_limits(
            config.control,
            float(self.max_vx_var.get()),
            float(self.max_vy_var.get()),
            float(self.max_omega_var.get()),
        )
        control = replace(
            control,
            deadzone=deadzone,
            deadzone_enter=deadzone,
            deadzone_exit=min(deadzone * 0.75, deadzone),
        )
        robot = replace(
            config.robot,
            transport=self.transport_var.get(),
            api_url=self._demo_remote_api_url(),
            api_mode=self.api_mode_var.get(),
            current_action_guard=self.guard_var.get(),
            allow_takeover=self.allow_takeover_var.get(),
        )
        return replace(
            config,
            control=control,
            robot=robot,
        )

    def _poll_controller(self) -> None:
        if not self.running:
            return
        assert self.config is not None
        assert self.device is not None
        assert self.motion_controller is not None
        assert self.state is not None
        assert self.logic is not None
        assert self.planner is not None

        try:
            events = self.device.poll(0.0)
            self.state.mark_alive()
            for event in events:
                self.state.apply(event)
                if self.mapping_mode_var.get():
                    self._append_log(f"原始输入 {format_raw_value(event.event_type, event.number, event.value)}")

            if self.mapping_mode_var.get():
                self._handle_event({"type": "state", "mode": "MAPPING", "state": self.state, "command": MotionCommand()})
                self._log_runtime_state("MAPPING", MotionCommand(), False, False)
            else:
                enabled, _, mode = self.logic.update(self.state)
                takeover_requested = self.state.button(self.config.buttons.takeover)
                command = self.planner.update(self.state, enabled)
                self._handle_event({"type": "state", "mode": mode, "state": self.state, "command": command})
                self._log_runtime_state(mode, command, enabled, takeover_requested)
                self._maybe_send(command, enabled, takeover_requested)
        except Exception as exc:
            self._append_log("ERROR " + str(exc))
            self.status_var.set("错误")
            self.running = False

        self.after(20, self._poll_controller)

    def _maybe_send(self, command: MotionCommand, enabled: bool, takeover_requested: bool) -> None:
        assert self.config is not None
        assert self.motion_controller is not None

        now = time.monotonic()
        send_interval = self.config.control.send_interval_ms / 1000.0
        has_sent_active = self.last_sent_command is not None and not self.last_sent_command.is_zero()
        should_send = False

        if not enabled and command.is_zero() and not has_sent_active:
            return
        if self.last_sent_command is None:
            should_send = True
        elif self.last_sent_command.is_zero() and not command.is_zero():
            should_send = True
        elif (
            self.config.control.send_zero_on_disable
            and self.last_sent_command is not None
            and not self.last_sent_command.is_zero()
            and command.is_zero()
        ):
            should_send = True
        elif (
            enabled
            and not command.is_zero()
            and self.last_sent_command is not None
            and command_delta(self.last_sent_command, command) >= self.config.control.command_change_threshold
        ):
            should_send = True
        elif enabled and not command.is_zero() and now - self.last_sent_at >= send_interval:
            should_send = True

        if not should_send:
            return

        try:
            sent = self.motion_controller.send_velocity(command, takeover_requested=takeover_requested)
            if sent:
                self.last_sent_command = command
                if not command.is_zero():
                    self.sent_active_command = True
                self.last_sent_at = now
            else:
                self.last_sent_at = now
        except Exception as exc:
            self._append_log("ERROR send failed: " + str(exc))

    def _log_runtime_state(
        self,
        mode: str,
        command: MotionCommand,
        enabled: bool,
        takeover_requested: bool,
    ) -> None:
        assert self.config is not None
        now = time.monotonic()
        rounded = command.rounded()
        signature = (
            f"{mode}|{enabled}|{takeover_requested}|{self.config.robot.transport}|"
            f"{rounded.vx:+.2f}|{rounded.vy:+.2f}|{rounded.omega:+.2f}"
        )
        if signature == self.last_runtime_log_signature and now - self.last_runtime_log_at < 1.0:
            return
        if now - self.last_runtime_log_at < 0.2:
            return

        self.last_runtime_log_signature = signature
        self.last_runtime_log_at = now
        if mode == "MAPPING":
            self._append_log("状态 映射模式：只显示原始输入，不发送速度")
            return

        send_hint = "会发送" if enabled else "不发送"
        send_target = "HTTP" if self.config.robot.transport == "http" else "console"
        speed_mode = self._speed_mode_label()
        self._append_log(
            f"状态 {to_display_mode(mode)} enabled={enabled} takeover={takeover_requested} "
            f"speed={speed_mode} {format_command(command)} {send_hint}->{send_target}"
        )

    def _speed_mode_label(self) -> str:
        assert self.config is not None
        assert self.state is not None
        if self.planner is not None:
            return getattr(self.planner, "current_profile_name", "normal")
        if self.state.button(self.config.buttons.slow_mode):
            return "slow"
        if self.state.button(self.config.buttons.fast_mode):
            return "fast"
        return "normal"

    def _post_controller_event(self, event: dict) -> None:
        self.after(0, lambda value=event: self._handle_controller_event(value))
    def _handle_controller_event(self, event: dict) -> None:
        self._handle_event(event)

    def _handle_event(self, event: dict) -> None:
        event_type = event.get("type")
        if event_type == "state":
            state = event["state"]
            command = event["command"]
            self.mode_var.set(to_display_mode(event["mode"]))
            self.velocity_var.set(format_command(command))
            self.axes_var.set(" ".join(f"a{k}={v:+.3f}" for k, v in sorted(state.axes.items())) or "-")
            self.buttons_var.set(" ".join(f"b{k}={v}" for k, v in sorted(state.buttons.items())) or "-")
            self.hats_var.set(" ".join(f"hat{k}={v}" for k, v in sorted(state.hats.items())) or "-")
        elif event_type == "log":
            self._append_log(event["message"])
        elif event_type == "raw":
            self._append_log("raw " + event["message"])
        elif event_type == "error":
            self._append_log("ERROR " + event["message"])
            self.status_var.set("错误")
        elif event_type == "stopped":
            self.status_var.set("已停止")

    def _on_notebook_tab_changed(self, _event=None) -> None:
        self._demo_remote_update_availability()
        if getattr(self, "notebook", None) is not None and self.notebook.select() == str(self.demo_tab):
            self.demo_tab.focus_set()
        else:
            self._demo_remote_stop()

    def _demo_remote_on_lateral_toggle(self) -> None:
        if self.demo_remote_active_direction in ("left", "right"):
            self._demo_remote_stop()
        self._demo_remote_update_availability()

    def _demo_remote_button_press(self, direction: str) -> str:
        self._demo_remote_start_direction(direction, "按钮")
        return "break"

    def _demo_remote_button_release(self, direction: str) -> str:
        if self.demo_remote_active_direction == direction:
            self._demo_remote_stop()
        return "break"

    def _demo_remote_key_press(self, event) -> str | None:
        if not self._demo_remote_keyboard_allowed():
            return None
        keysym = event.keysym
        if keysym in self.demo_remote_active_keys:
            return "break"
        direction = DEMO_REMOTE_KEY_DIRECTIONS.get(keysym)
        if direction is None:
            return None
        if self._demo_remote_start_direction(direction, "键盘"):
            self.demo_remote_active_keys.append(keysym)
        return "break"

    def _demo_remote_key_release(self, event) -> str | None:
        if not self._demo_remote_keyboard_allowed():
            return None
        keysym = event.keysym
        direction = DEMO_REMOTE_KEY_DIRECTIONS.get(keysym)
        if direction is None:
            return None
        self.demo_remote_active_keys = [key for key in self.demo_remote_active_keys if key != keysym]
        if self.demo_remote_active_direction == direction:
            if self.demo_remote_active_keys:
                next_direction = DEMO_REMOTE_KEY_DIRECTIONS.get(self.demo_remote_active_keys[-1])
                if next_direction is not None:
                    self._demo_remote_start_direction(next_direction, "键盘")
            else:
                self._demo_remote_stop()
        elif not self.demo_remote_active_keys:
            self._demo_remote_stop()
        return "break"

    def _demo_remote_keyboard_allowed(self) -> bool:
        if getattr(self, "notebook", None) is None or self.notebook.select() != str(self.demo_tab):
            return False
        focus = self.focus_get()
        if focus is None:
            return True
        if focus.winfo_class() in {"Entry", "TEntry", "Text", "TCombobox", "TSpinbox", "Spinbox"}:
            return False
        return True

    def _demo_remote_start_direction(self, direction: str, source: str) -> bool:
        reason = self._demo_remote_availability_reason()
        if reason:
            self.demo_remote_status_var.set(f"电脑遥控不可用：{reason}")
            return False
        lateral_reason = self._demo_remote_lateral_block_reason(direction)
        if lateral_reason:
            self.demo_remote_status_var.set(f"横移不可用：{lateral_reason}")
            self._demo_log(f"[DemoMode] 电脑端遥控未发送：{lateral_reason}")
            return False
        self.demo_remote_active_direction = direction
        self._demo_remote_set_active_direction(direction)
        if not self._demo_remote_send_active(source):
            self.demo_remote_active_direction = None
            self._demo_remote_set_active_direction(None)
            return False
        self._demo_remote_schedule_repeat()
        return True

    def _demo_remote_send_active(self, source: str) -> bool:
        direction = self.demo_remote_active_direction
        if direction is None:
            return False
        try:
            config = self._demo_remote_get_config()
            linear, lateral, angular = self._demo_remote_read_speeds(config)
            command = build_demo_remote_command(
                direction,
                lateral_enabled=self.demo_remote_lateral_var.get(),
                linear_speed=linear,
                lateral_speed=lateral,
                angular_speed=angular,
                duration_ms=config.control.command_duration_ms,
                smooth_stop=config.control.smooth_stop,
            )
            controller = self._demo_remote_get_controller(config)
            controller.send_velocity(command, takeover_requested=self.allow_takeover_var.get())
            self.demo_remote_status_var.set(f"电脑遥控：{demo_remote_direction_label(direction, self.demo_remote_lateral_var.get())}")
            return True
        except Exception as exc:
            self.demo_remote_status_var.set("电脑遥控发送失败")
            self._demo_log(f"[DemoMode] 电脑端遥控发送失败 source={source} direction={direction} error={exc}")
            return False

    def _demo_remote_schedule_repeat(self) -> None:
        if self.demo_remote_repeat_after_id is not None:
            self.after_cancel(self.demo_remote_repeat_after_id)
        self.demo_remote_repeat_after_id = self.after(100, self._demo_remote_repeat)

    def _demo_remote_repeat(self) -> None:
        self.demo_remote_repeat_after_id = None
        if self.demo_remote_active_direction is None:
            return
        if not self._demo_remote_send_active("持续"):
            self._demo_remote_stop()
            return
        self._demo_remote_schedule_repeat()

    def _demo_remote_stop(self) -> None:
        if self.demo_remote_repeat_after_id is not None:
            self.after_cancel(self.demo_remote_repeat_after_id)
            self.demo_remote_repeat_after_id = None
        was_active = self.demo_remote_active_direction is not None
        self.demo_remote_active_direction = None
        self.demo_remote_active_keys.clear()
        self._demo_remote_set_active_direction(None)
        if not was_active:
            return
        try:
            controller = self._demo_remote_get_controller(self._demo_remote_get_config())
            controller.send_velocity(MotionCommand(), takeover_requested=self.allow_takeover_var.get())
            self.demo_remote_status_var.set("电脑遥控：已停止")
        except Exception as exc:
            self.demo_remote_status_var.set("电脑遥控停止失败")
            self._demo_log(f"[DemoMode] 电脑端遥控停止失败：{exc}")

    def _demo_remote_get_config(self) -> AppConfig:
        signature = self._demo_remote_config_signature()
        if self.demo_remote_config is None or self.demo_remote_config_signature != signature:
            self._demo_remote_close_controller()
            self.demo_remote_config = self._build_demo_remote_config()
            self.demo_remote_config_signature = signature
        return self.demo_remote_config

    def _demo_remote_get_controller(self, config: AppConfig) -> UiMotionController:
        if self.demo_remote_motion_controller is None:
            self.demo_remote_motion_controller = UiMotionController(config, self._post_controller_event)
        return self.demo_remote_motion_controller

    def _demo_remote_config_signature(self) -> tuple[str, ...]:
        return (
            self.config_path_var.get(),
            self.transport_var.get(),
            self.api_mode_var.get(),
            self._demo_remote_api_url(),
            self.max_vx_var.get(),
            self.max_vy_var.get(),
            self.max_omega_var.get(),
            self.deadzone_var.get(),
            str(self.guard_var.get()),
            str(self.allow_takeover_var.get()),
        )

    def _demo_remote_api_url(self) -> str:
        path = self.api_path_var.get().strip()
        if not path.startswith("/"):
            path = "/" + path
        return f"http://{self.demo_robot_ip_var.get().strip()}:{self.demo_robot_port_var.get().strip()}{path}"

    def _demo_remote_read_speeds(self, config: AppConfig) -> tuple[float, float, float]:
        linear = parse_demo_remote_speed("线速度", self.demo_remote_linear_speed_var.get(), config.control.max_vx)
        lateral = parse_demo_remote_speed("横移速度", self.demo_remote_lateral_speed_var.get(), config.control.max_vy)
        angular = parse_demo_remote_speed("角速度", self.demo_remote_angular_speed_var.get(), config.control.max_omega)
        return linear, lateral, angular

    def _demo_remote_availability_reason(self) -> str:
        if self.patrol_controller.is_running():
            return "巡逻任务执行中，请先停止巡逻"
        if self.mapping_mode_var.get():
            return "映射模式下不可用"
        if self.transport_var.get() != "http":
            return "请将输出方式切换为 http"
        if self.api_mode_var.get() != "manual_action":
            return "请将 API模式切换为 manual_action"
        return ""

    def _demo_remote_lateral_block_reason(self, direction: str) -> str:
        if direction not in ("left", "right") or not self.demo_remote_lateral_var.get():
            return ""
        if self.demo_lateral_supported is False:
            return f"底盘模型 {self.demo_chassis_motion_model or '-'} 不支持横向移动"
        try:
            if float(self.max_vy_var.get()) <= 0.0:
                return "Max vy 横移上限为 0"
        except ValueError:
            return "Max vy 横移上限不是有效数字"
        return ""

    def _demo_remote_update_availability(self) -> None:
        if not self.demo_remote_buttons:
            return
        reason = self._demo_remote_availability_reason()
        lateral_reason = self._demo_remote_lateral_block_reason("left")
        for direction, button in self.demo_remote_buttons.items():
            disabled = bool(reason) or bool(self._demo_remote_lateral_block_reason(direction))
            button.configure(state="disabled" if disabled else "normal")
        if reason:
            self.demo_remote_status_var.set(f"电脑遥控不可用：{reason}")
        elif lateral_reason:
            self.demo_remote_status_var.set(f"电脑遥控：{lateral_reason}")
        else:
            self.demo_remote_status_var.set("电脑遥控：按住按钮或方向键移动，松开停止")

    def _demo_remote_set_active_direction(self, direction: str | None) -> None:
        default_bg = self.demo_remote_default_bg or "SystemButtonFace"
        for name, button in self.demo_remote_buttons.items():
            if name == direction:
                button.configure(relief="sunken", background="#b7dcff")
            else:
                button.configure(relief="raised", background=default_bg)

    def _demo_remote_close_controller(self) -> None:
        if self.demo_remote_motion_controller is not None:
            self.demo_remote_motion_controller.close()
        self.demo_remote_motion_controller = None
        self.demo_remote_config = None
        self.demo_remote_config_signature = None


    def _create_demo_client(self, timeout_sec: float = 5.0) -> RobotDemoApiClient:
        request_logger = self._demo_log_api_request if self.demo_log_api_calls_enabled else None
        return RobotDemoApiClient.from_host_port(
            self.demo_robot_ip_var.get(),
            self.demo_robot_port_var.get(),
            timeout_sec=timeout_sec,
            request_logger=request_logger,
        )

    def _demo_log_api_request(self, message: str) -> None:
        if not self.demo_log_api_calls_enabled:
            return
        self.after(0, lambda value=message: self._demo_log(value))

    def _demo_sync_log_switches(self, *_args) -> None:
        self.demo_log_api_calls_enabled = self.demo_log_api_calls_var.get()
        self.demo_log_remote_commands_enabled = self.demo_log_remote_commands_var.get()

    def _demo_log(self, message: str) -> None:
        self._append_log(message)
        log_text = getattr(self, "demo_log_text", None)
        if log_text is None:
            return
        log_text.configure(state="normal")
        log_text.insert("end", time.strftime("%H:%M:%S ") + message + "\n")
        log_text.see("end")
        log_text.configure(state="disabled")

    def _demo_clear_log(self) -> None:
        log_text = getattr(self, "demo_log_text", None)
        if log_text is None:
            return
        log_text.configure(state="normal")
        log_text.delete("1.0", "end")
        log_text.configure(state="disabled")

    def _demo_run_async(
        self,
        work: Callable[[], object],
        on_success: Callable[[object], None],
        on_error: Callable[[DemoApiError], None] | None = None,
    ) -> None:
        def runner() -> None:
            try:
                result = work()
            except DemoApiError as exc:
                handler = on_error or self._demo_show_api_error
                self.after(0, lambda error=exc: handler(error))
            except Exception as exc:
                self.after(0, lambda error=exc: messagebox.showerror("操作失败", str(error)))
            else:
                self.after(0, lambda value=result: on_success(value))

        threading.Thread(target=runner, daemon=True).start()

    def _demo_show_api_error(self, exc: DemoApiError) -> None:
        self.demo_save_busy = False
        self.demo_recover_busy = False
        if exc.status is None:
            self.demo_connection_var.set("未连接")
        self._demo_log(format_api_error("[DemoMode] API 调用失败", exc))
        ap_hint = self._build_ap_route_hint(self.demo_robot_ip_var.get(), self.demo_robot_port_var.get())
        if exc.status is None and ap_hint:
            self._demo_log(ap_hint)
        if exc.status == 404:
            message = "机器人当前状态不可用，请检查定位或资源是否存在。"
        elif exc.status in (400, 422):
            message = "请求参数无效，请检查输入内容。"
        elif exc.status == 403:
            message = "当前机器人状态不允许执行该操作。"
        elif exc.status == 409:
            message = "机器人正在执行其他任务，请稍后再试。"
        elif exc.status is None:
            if ap_hint:
                message = "机器人未连接。当前电脑不在机器人 AP 网段，请先连接机器人 Wi-Fi/AP 后重试。"
            else:
                message = "机器人未连接，请检查机器人网络连接。"
        else:
            message = "操作失败，请重试。"
        messagebox.showerror("操作失败", message)

    def _build_ap_route_hint(self, host: str, port: str) -> str:
        source_ip = local_route_source_ip(host, port)
        return format_ap_route_hint(host, source_ip)

    def _demo_test_connection(self) -> None:
        self.demo_connection_var.set("正在检测...")
        self.demo_pose_refresh_failures = 0

        def work() -> object:
            return self._create_demo_client().get_robot_info()

        def done(result: object) -> None:
            info = result if isinstance(result, dict) else {}
            name = info.get("modelName") or info.get("deviceID") or "机器人"
            self.demo_connection_var.set("已连接")
            self._demo_log(f"[DemoMode] 机器人连接正常：{name}")
            self._demo_refresh_motion_model()
            self._demo_refresh_pois()

        def failed(exc: DemoApiError) -> None:
            self.demo_connection_var.set("未连接")
            self._demo_show_api_error(exc)

        self._demo_run_async(work, done, failed)

    def _demo_refresh_motion_model(self) -> None:
        def work() -> object:
            return self._create_demo_client(timeout_sec=1.5).get_system_parameter("chassis.motion_model")

        def done(result: object) -> None:
            model = str(result or "").strip()
            support = motion_model_supports_lateral(model)
            self.demo_chassis_motion_model = model or None
            self.demo_lateral_supported = support
            if support is True:
                self.demo_remote_chassis_var.set(f"底盘模型：{model}，支持横移")
            elif support is False:
                self.demo_remote_chassis_var.set(f"底盘模型：{model}，不支持横移")
                if self.demo_remote_lateral_var.get():
                    self.demo_remote_lateral_var.set(False)
                    self._demo_remote_stop()
            else:
                self.demo_remote_chassis_var.set("底盘模型：未识别，横移需现场确认")
            self._demo_remote_update_availability()

        def failed(exc: DemoApiError) -> None:
            self.demo_chassis_motion_model = None
            self.demo_lateral_supported = None
            self.demo_remote_chassis_var.set("底盘模型：未检测到，横移需现场确认")
            self._demo_remote_update_availability()
            self._demo_log(format_api_error("[DemoMode] 读取 chassis.motion_model 失败", exc))

        self._demo_run_async(work, done, failed)

    def _demo_auto_refresh_pose(self) -> None:
        if self.demo_closing:
            return
        if not self.demo_pose_refresh_busy:
            self.demo_pose_refresh_busy = True

            def runner() -> None:
                try:
                    pose = self._create_demo_client(timeout_sec=0.45).get_pose()
                except DemoApiError:
                    self.after(0, self._demo_pose_refresh_failed)
                else:
                    self.after(0, lambda value=pose: self._demo_pose_refresh_done(value))

            threading.Thread(target=runner, daemon=True).start()
        self.after(300, self._demo_auto_refresh_pose)

    def _demo_pose_refresh_done(self, pose: Pose2D) -> None:
        self.demo_pose_refresh_busy = False
        self.demo_pose_refresh_failures = 0
        if self.demo_connection_var.get() in ("未检测", "未连接"):
            self.demo_connection_var.set("已连接")
        self.demo_pose_var.set(f"x={pose.x:.3f} y={pose.y:.3f} yaw={pose.yaw:.3f}")

    def _demo_pose_refresh_failed(self) -> None:
        self.demo_pose_refresh_busy = False
        self.demo_pose_refresh_failures += 1
        if self.demo_pose_refresh_failures >= 3:
            self.demo_connection_var.set("未连接")
            if self.demo_pose_var.get() == "-":
                self.demo_pose_var.set("-")

    def _demo_refresh_pose(self) -> None:
        self.demo_pose_var.set("读取中...")

        def work() -> object:
            return self._create_demo_client().get_pose()

        def done(result: object) -> None:
            pose = result
            if isinstance(pose, Pose2D):
                self._demo_pose_refresh_done(pose)
                self._demo_log(f"[DemoMode] 当前位姿 x={pose.x:.3f} y={pose.y:.3f} yaw={pose.yaw:.3f}")

        self._demo_run_async(work, done)

    def _demo_refresh_pois(self) -> None:
        self._demo_log("[DemoMode] 正在刷新 POI 列表")

        def work() -> object:
            return self._create_demo_client().get_pois()

        def done(result: object) -> None:
            pois = result if isinstance(result, list) else []
            self._demo_set_pois(pois)
            self._demo_log(f"[DemoMode] POI 数量：{len(pois)}")

        self._demo_run_async(work, done)

    def _demo_recover_localization(self) -> None:
        if self.patrol_controller.is_running():
            messagebox.showwarning("无法重定位", "巡逻任务执行中，请先停止巡逻。")
            return
        if self.demo_recover_busy:
            return
        use_area = self.demo_reloc_use_area_var.get()
        area = self._demo_read_relocalization_area() if use_area else None
        if use_area and area is None:
            return
        self.demo_recover_busy = True
        self.demo_status_var.set("正在重定位...")
        if area is None:
            self._demo_log("[DemoMode] 下发重定位任务 mode=全局重定位 options={}")
        else:
            self._demo_log(
                f"[DemoMode] 下发重定位任务 mode=限定区域 "
                f"area x={area.x} y={area.y} width={area.width} height={area.height}"
            )

        def work() -> object:
            client = self._create_demo_client()
            action = client.recover_localization(area)
            action_id = get_action_id(action)
            ok = self.patrol_controller.wait_action_done(client, action_id, "重定位", respect_stop=False)
            return {"ok": ok, "action_id": action_id}

        def done(result: object) -> None:
            self.demo_recover_busy = False
            data = result if isinstance(result, dict) else {}
            action_id = data.get("action_id", "-")
            if data.get("ok"):
                self.demo_status_var.set(f"重定位完成 action_id={action_id}")
                self._demo_log(f"[DemoMode] 重定位完成 action_id={action_id}")
                messagebox.showinfo("重定位完成", "重定位任务已完成。")
            else:
                self.demo_status_var.set(f"重定位失败 action_id={action_id}")
                self._demo_log(f"[DemoMode] 重定位失败 action_id={action_id}")
                messagebox.showerror("重定位失败", "重定位失败，请查看演示日志。")

        self._demo_run_async(work, done)

    def _demo_set_pois(self, pois: list[DemoPoi]) -> None:
        self.demo_pois = pois
        virtual_track_panel = getattr(self, "virtual_track_panel", None)
        if virtual_track_panel is not None:
            virtual_track_panel.set_pois(pois)
        virtual_wall_panel = getattr(self, "virtual_wall_panel", None)
        if virtual_wall_panel is not None:
            virtual_wall_panel.set_pois(pois)
        self.demo_poi_by_row = {}
        self.demo_poi_tree.delete(*self.demo_poi_tree.get_children())
        for index, poi in enumerate(pois):
            row_id = poi.id or f"poi-{index}"
            while row_id in self.demo_poi_by_row:
                row_id = row_id + "_"
            self.demo_poi_by_row[row_id] = poi
            self.demo_poi_tree.insert(
                "",
                "end",
                iid=row_id,
                values=(poi.name, f"{poi.pose.x:.3f}", f"{poi.pose.y:.3f}", f"{poi.pose.yaw:.3f}"),
            )

    def _demo_selected_poi_rows(self) -> list[str]:
        selected = list(self.demo_poi_tree.selection())
        focus = self.demo_poi_tree.focus()
        if not selected and focus:
            selected = [focus]
        return [row_id for row_id in selected if row_id in self.demo_poi_by_row]

    def _demo_add_selected_pois_to_route(self, _event: object = None) -> None:
        selected = self._demo_selected_poi_rows()
        if not selected:
            messagebox.showwarning("无法加入", "请先在 POI 列表中选择点位。")
            return
        mode = self._demo_selected_mode_value()
        control_mode = self._demo_selected_control_mode_value()
        try:
            track_option = self._demo_selected_track_option(mode, control_mode)
        except (ValueError, VirtualTrackError) as exc:
            messagebox.showwarning("严格轨道参数无效", str(exc))
            return
        added = 0
        first_new_index = len(self.demo_route)
        for row_id in selected:
            poi = self.demo_poi_by_row.get(row_id)
            if poi is None:
                continue
            self.demo_route.append(
                PatrolWaypoint(
                    poi=poi,
                    mode=mode,
                    control_mode=control_mode,
                    track_option=track_option,
                )
            )
            added += 1
        self._demo_render_route()
        if added:
            new_item_id = str(first_new_index)
            self.demo_route_tree.selection_set(new_item_id)
            self.demo_route_tree.see(new_item_id)
            track_text = f"track_id={track_option.track_id}" if track_option is not None else "track=auto"
            self._demo_log(
                f"[DemoMode] 已加入路线点位 {added} 个，mode={mode} "
                f"control_mode={control_mode} {track_text}"
            )
        else:
            messagebox.showwarning("无法加入", "未找到有效的 POI 点位。")

    def _demo_delete_selected_pois(self) -> None:
        selected = self._demo_selected_poi_rows()
        if not selected:
            messagebox.showwarning("无法删除", "请先在 POI 列表中选择要删除的点位。")
            return
        pois = [self.demo_poi_by_row[row_id] for row_id in selected]
        names = "、".join(poi.name for poi in pois[:5])
        if len(pois) > 5:
            names += f" 等 {len(pois)} 个"
        if not messagebox.askyesno("删除 POI", f"确定删除 {names}？", parent=self):
            return
        self._demo_log(f"[DemoMode] 正在删除 POI：{names}")

        def work() -> object:
            client = self._create_demo_client()
            deleted_ids: list[str] = []
            failed_names: list[str] = []
            for poi in pois:
                if not poi.id:
                    failed_names.append(poi.name)
                    continue
                if client.delete_poi(poi.id):
                    deleted_ids.append(poi.id)
                else:
                    failed_names.append(poi.name)
            return deleted_ids, failed_names

        def done(result: object) -> None:
            deleted_ids, failed_names = result if isinstance(result, tuple) else ([], [])
            deleted_id_set = set(deleted_ids)
            if deleted_id_set:
                before = len(self.demo_route)
                self.demo_route = [waypoint for waypoint in self.demo_route if waypoint.poi.id not in deleted_id_set]
                removed_route_count = before - len(self.demo_route)
                if removed_route_count:
                    self._demo_render_route()
                    self._demo_log(f"[DemoMode] 已从巡逻路线移除被删除 POI {removed_route_count} 个")
            if failed_names:
                messagebox.showerror("删除失败", "以下 POI 删除失败：" + "、".join(failed_names))
                self._demo_log("[DemoMode] POI 删除失败：" + "、".join(failed_names))
            else:
                messagebox.showinfo("删除成功", "POI 已删除，请记得保存地图。")
                self._demo_log("[DemoMode] POI 删除成功，请保存地图")
            self._demo_refresh_pois()

        self._demo_run_async(work, done)

    def _demo_on_route_selection(self, _event: object = None) -> None:
        selected = self.demo_route_tree.selection()
        if not selected:
            return
        try:
            index = int(selected[0])
        except ValueError:
            return
        if 0 <= index < len(self.demo_route):
            waypoint = self.demo_route[index]
            self.demo_waypoint_mode_var.set(self._demo_mode_label(waypoint.mode))
            self.demo_waypoint_control_mode_var.set(self._demo_control_mode_label(waypoint.control_mode))
            if waypoint.track_option is None:
                self.demo_track_strategy_var.set(DEMO_TRACK_STRATEGY_AUTO)
            else:
                self.demo_track_strategy_var.set(DEMO_TRACK_STRATEGY_SINGLE)
                label = self._demo_track_label_for_id(waypoint.track_option.track_id)
                self.demo_track_choice_var.set(label)
                profile = waypoint.track_option.profile_override
                self.demo_track_yaw_mode_var.set(YAW_MODE_LABELS.get(profile.yaw_mode, YAW_MODE_LABELS[2]))
                self.demo_track_hold_yaw_var.set(str(profile.hold_yaw))
                self.demo_track_target_yaw_var.set(str(profile.target_yaw))
                self.demo_track_use_station_yaw_var.set(profile.use_station_yaw)
            self._demo_track_controls_changed()

    def _demo_apply_mode_to_route_selection(self) -> None:
        selected = self.demo_route_tree.selection()
        if not selected:
            messagebox.showwarning("无法修改", "请先选择路线中的点位。")
            return
        mode = self._demo_selected_mode_value()
        control_mode = self._demo_selected_control_mode_value()
        try:
            track_option = self._demo_selected_track_option(mode, control_mode)
        except (ValueError, VirtualTrackError) as exc:
            messagebox.showwarning("严格轨道参数无效", str(exc))
            return
        for item_id in selected:
            index = int(item_id)
            if 0 <= index < len(self.demo_route):
                waypoint = self.demo_route[index]
                self.demo_route[index] = PatrolWaypoint(
                    poi=waypoint.poi,
                    mode=mode,
                    control_mode=control_mode,
                    track_option=track_option,
                )
        self._demo_render_route()
        self._demo_log(
            f"[DemoMode] 已修改选中路线点：导航模式={self._demo_mode_label(mode)} "
            f"控制模式={self._demo_control_mode_label(control_mode)} "
            + (f"指定轨道ID={track_option.track_id}" if track_option is not None else "轨道=自动规划")
        )

    def _demo_move_route_item(self, offset: int) -> None:
        selected = self.demo_route_tree.selection()
        if len(selected) != 1:
            messagebox.showwarning("无法移动", "请只选择一个路线点。")
            return
        index = int(selected[0])
        new_index = index + offset
        if new_index < 0 or new_index >= len(self.demo_route):
            return
        self.demo_route[index], self.demo_route[new_index] = self.demo_route[new_index], self.demo_route[index]
        self._demo_render_route()
        self.demo_route_tree.selection_set(str(new_index))

    def _demo_remove_route_selection(self) -> None:
        selected = sorted((int(item_id) for item_id in self.demo_route_tree.selection()), reverse=True)
        if not selected:
            return
        for index in selected:
            if 0 <= index < len(self.demo_route):
                self.demo_route.pop(index)
        self._demo_render_route()
        self._demo_log(f"[DemoMode] 已移除路线点 {len(selected)} 个")

    def _demo_clear_route(self) -> None:
        self.demo_route.clear()
        self._demo_render_route()
        self._demo_log("[DemoMode] 已清空巡逻路线")

    def _demo_render_route(self) -> None:
        if not hasattr(self, "demo_route_tree"):
            return
        self.demo_route_tree.delete(*self.demo_route_tree.get_children())
        for index, waypoint in enumerate(self.demo_route):
            poi = waypoint.poi
            self.demo_route_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    index + 1,
                    poi.name,
                    self._demo_mode_label(waypoint.mode),
                    self._demo_control_mode_label(waypoint.control_mode),
                    self._demo_track_option_summary(waypoint.track_option),
                    f"{poi.pose.x:.3f}",
                    f"{poi.pose.y:.3f}",
                    f"{poi.pose.yaw:.3f}",
                ),
            )

    def _demo_on_loop_forever_changed(self) -> None:
        if self.demo_loop_forever_var.get():
            self.demo_rounds_var.set("10000")
            self.demo_rounds_spinbox.configure(state="disabled")
        else:
            self.demo_rounds_var.set("1")
            self.demo_rounds_spinbox.configure(state="normal")

    def _demo_add_poi_from_current(self) -> None:
        name = simpledialog.askstring("新增 POI", "请输入 POI 名称：", parent=self)
        if name is None:
            return
        name = name.strip()
        if not name:
            messagebox.showwarning("输入无效", "POI 名称不能为空。")
            return
        if self._demo_poi_name_exists(name, self.demo_pois):
            messagebox.showwarning("名称重复", f"POI 列表中已存在「{name}」，请换一个名称。")
            return
        self._demo_log(f"[DemoMode] 根据当前位置创建 POI：{name}")

        def work() -> object:
            client = self._create_demo_client()
            pois = client.get_pois()
            if self._demo_poi_name_exists(name, pois):
                return {"duplicate": True, "pois": pois}
            pose = client.get_pose()
            ok = client.create_poi(name, pose)
            return {"ok": ok, "pose": pose}

        def done(result: object) -> None:
            data = result if isinstance(result, dict) else {}
            if data.get("duplicate"):
                self._demo_set_pois(data.get("pois", []))
                messagebox.showwarning("名称重复", f"POI 列表中已存在「{name}」，请换一个名称。")
                self._demo_log(f"[DemoMode] 已取消创建 POI：名称重复 {name}")
                return
            if not data.get("ok"):
                messagebox.showerror("创建失败", "POI创建失败，请检查名称或坐标。")
                return
            pose = data.get("pose")
            if isinstance(pose, Pose2D):
                self._demo_pose_refresh_done(pose)
            self._demo_log("[DemoMode] POI 创建成功，请保存地图")
            messagebox.showinfo("创建成功", "POI创建成功，请记得保存地图。")
            self._demo_refresh_pois()

        self._demo_run_async(work, done)

    def _demo_add_poi_manual(self) -> None:
        values = self._demo_open_manual_poi_dialog()
        if values is None:
            return
        name, pose = values
        if self._demo_poi_name_exists(name, self.demo_pois):
            messagebox.showwarning("名称重复", f"POI 列表中已存在「{name}」，请换一个名称。")
            return
        self._demo_log(f"[DemoMode] 手动创建 POI：{name} x={pose.x} y={pose.y} yaw={pose.yaw}")

        def work() -> object:
            client = self._create_demo_client()
            pois = client.get_pois()
            if self._demo_poi_name_exists(name, pois):
                return {"duplicate": True, "pois": pois}
            return {"ok": client.create_poi(name, pose)}

        def done(result: object) -> None:
            data = result if isinstance(result, dict) else {}
            if data.get("duplicate"):
                self._demo_set_pois(data.get("pois", []))
                messagebox.showwarning("名称重复", f"POI 列表中已存在「{name}」，请换一个名称。")
                self._demo_log(f"[DemoMode] 已取消创建 POI：名称重复 {name}")
                return
            if not data.get("ok"):
                messagebox.showerror("创建失败", "POI创建失败，请检查名称或坐标。")
                return
            self._demo_log("[DemoMode] POI 创建成功，请保存地图")
            messagebox.showinfo("创建成功", "POI创建成功，请记得保存地图。")
            self._demo_refresh_pois()

        self._demo_run_async(work, done)

    def _demo_poi_name_exists(self, name: str, pois: list[DemoPoi]) -> bool:
        normalized = name.strip().casefold()
        return any(poi.name.strip().casefold() == normalized for poi in pois)

    def _demo_open_manual_poi_dialog(self) -> tuple[str, Pose2D] | None:
        dialog = tk.Toplevel(self)
        dialog.title("手动新增 POI")
        dialog.transient(self)
        dialog.grab_set()
        fields = {
            "name": tk.StringVar(),
            "x": tk.StringVar(),
            "y": tk.StringVar(),
            "yaw": tk.StringVar(),
        }
        ttk.Label(dialog, text="POI 名称").grid(row=0, column=0, sticky="w", padx=12, pady=(12, 4))
        ttk.Entry(dialog, textvariable=fields["name"], width=28).grid(row=0, column=1, sticky="ew", padx=12, pady=(12, 4))
        ttk.Label(dialog, text="X").grid(row=1, column=0, sticky="w", padx=12, pady=4)
        ttk.Entry(dialog, textvariable=fields["x"], width=28).grid(row=1, column=1, sticky="ew", padx=12, pady=4)
        ttk.Label(dialog, text="Y").grid(row=2, column=0, sticky="w", padx=12, pady=4)
        ttk.Entry(dialog, textvariable=fields["y"], width=28).grid(row=2, column=1, sticky="ew", padx=12, pady=4)
        ttk.Label(dialog, text="Yaw").grid(row=3, column=0, sticky="w", padx=12, pady=4)
        ttk.Entry(dialog, textvariable=fields["yaw"], width=28).grid(row=3, column=1, sticky="ew", padx=12, pady=4)
        dialog.columnconfigure(1, weight=1)
        result: dict[str, tuple[str, Pose2D]] = {}

        def ok() -> None:
            name = fields["name"].get().strip()
            if not name:
                messagebox.showwarning("输入无效", "POI 名称不能为空。", parent=dialog)
                return
            try:
                pose = Pose2D(x=float(fields["x"].get()), y=float(fields["y"].get()), yaw=float(fields["yaw"].get()))
            except ValueError:
                messagebox.showwarning("输入无效", "X、Y、Yaw 必须是数字。", parent=dialog)
                return
            result["value"] = (name, pose)
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e", padx=12, pady=12)
        ttk.Button(buttons, text="确定", command=ok).pack(side="left")
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side="left", padx=(8, 0))
        self.wait_window(dialog)
        return result.get("value")

    def _demo_save_map(self) -> None:
        if self.demo_save_busy:
            return
        self.demo_save_busy = True
        self.demo_status_var.set("正在检查 SLAM 模式...")
        self._demo_log("[DemoMode] 正在检查 SLAM 模式")

        def work() -> object:
            return self._create_demo_client().get_slam_mode()

        def done(result: object) -> None:
            mode = str(result or "").strip().lower()
            if mode == "mapping":
                self.demo_save_busy = False
                self.demo_status_var.set("当前仍在建图模式")
                should_switch = messagebox.askyesno(
                    "保存地图",
                    "当前还在建图模式，是否切换为定位模式后保存地图？",
                    parent=self,
                )
                if not should_switch:
                    self.demo_status_var.set("已取消保存地图")
                    self._demo_log("[DemoMode] 用户取消：仍处于建图模式，未保存地图")
                    return
                self._demo_save_map_after_mode_check(switch_to_localization=True)
                return

            if mode:
                self._demo_log(f"[DemoMode] 当前 SLAM 模式：{mode}，开始保存地图")
            else:
                self._demo_log("[DemoMode] 未识别 SLAM 模式，继续尝试保存地图")
            self._demo_save_map_after_mode_check(switch_to_localization=False)

        self._demo_run_async(work, done)

    def _demo_save_map_after_mode_check(self, *, switch_to_localization: bool) -> None:
        self.demo_save_busy = True
        if switch_to_localization:
            self.demo_status_var.set("正在切换到定位模式...")
            self._demo_log("[DemoMode] 正在切换到定位模式，然后保存地图")
        else:
            self.demo_status_var.set("正在保存地图...")
            self._demo_log("[DemoMode] 正在保存地图到机器人")

        def work() -> object:
            client = self._create_demo_client()
            if switch_to_localization:
                client.set_slam_mode("localization")
                if not client.wait_for_slam_mode("localization"):
                    raise DemoApiError(
                        "切换定位模式超时",
                        method="GET",
                        url=client.base_url + "/api/core/slam/v1/mode",
                    )
            return client.save_map()

        def done(result: object) -> None:
            self.demo_save_busy = False
            if result:
                self.demo_status_var.set("地图保存成功")
                self._demo_log("[DemoMode] 地图保存成功")
                virtual_wall_panel = getattr(self, "virtual_wall_panel", None)
                if virtual_wall_panel is not None:
                    virtual_wall_panel.mark_map_saved()
                messagebox.showinfo("保存成功", "地图保存成功。")
            else:
                self.demo_status_var.set("地图保存失败")
                messagebox.showerror("保存失败", "地图保存失败，请重试。")

        self._demo_run_async(work, done)

    def _demo_parse_float(self, label: str, variable: tk.StringVar) -> float | None:
        try:
            return float(variable.get().strip())
        except ValueError:
            messagebox.showwarning("输入无效", f"{label} 必须是数字。")
            return None

    def _demo_parse_speed_ratio(self) -> float | None:
        value = self._demo_parse_float("speed_ratio", self.demo_speed_ratio_var)
        if value is None:
            return None
        if value <= 0.0 or value > 1.0:
            messagebox.showwarning("输入无效", "speed_ratio 必须满足 0 < speed_ratio <= 1。")
            return None
        return value

    def _demo_read_relocalization_area(self) -> RelocalizationArea | None:
        x = self._demo_parse_float("重定位 X", self.demo_reloc_x_var)
        y = self._demo_parse_float("重定位 Y", self.demo_reloc_y_var)
        width = self._demo_parse_float("重定位 Width", self.demo_reloc_width_var)
        height = self._demo_parse_float("重定位 Height", self.demo_reloc_height_var)
        if x is None or y is None or width is None or height is None:
            return None
        if width <= 0.0:
            messagebox.showwarning("输入无效", "重定位 Width 必须大于 0。")
            return None
        if height <= 0.0:
            messagebox.showwarning("输入无效", "重定位 Height 必须大于 0。")
            return None
        return RelocalizationArea(x=x, y=y, width=width, height=height)

    def _demo_start_patrol(self) -> None:
        if self.running:
            messagebox.showwarning("无法开始", "请先停止摇杆控制，再开始演示巡逻。")
            return
        if self.patrol_controller.is_running():
            return
        if not self.demo_route:
            messagebox.showwarning("无法开始", "请先把 POI 加入巡逻路线。")
            return
        missing_track_ids = sorted(
            {
                waypoint.track_option.track_id
                for waypoint in self.demo_route
                if waypoint.track_option is not None
                and self.virtual_track_catalog.track_by_id(waypoint.track_option.track_id) is None
            }
        )
        if missing_track_ids:
            messagebox.showwarning(
                "严格轨道已失效",
                "以下指定轨道已不在当前底盘轨道列表中，请刷新并重新配置："
                + "、".join(str(value) for value in missing_track_ids),
            )
            return
        if self.demo_loop_forever_var.get():
            rounds = 10000
            self.demo_rounds_var.set("10000")
        else:
            try:
                rounds = int(self.demo_rounds_var.get())
            except ValueError:
                messagebox.showwarning("输入无效", "巡逻次数必须是 1 到 10000 的整数。")
                return
            if rounds < 1 or rounds > 10000:
                messagebox.showwarning("输入无效", "巡逻次数必须是 1 到 10000 的整数。")
                return
        speed_ratio = self._demo_parse_speed_ratio()
        if speed_ratio is None:
            return
        end_action = PatrolEndAction.GO_HOME if self.demo_end_action_var.get() == "回充电桩" else PatrolEndAction.STAY
        plan = PatrolPlan(
            waypoints=list(self.demo_route),
            rounds=rounds,
            end_action=end_action,
            speed_ratio=speed_ratio,
            precise_alignment=self.demo_precise_alignment_var.get(),
            wait_after_arrival=self.demo_wait_after_arrival_var.get(),
        )
        if not self.patrol_controller.start(plan):
            messagebox.showwarning("无法开始", "已有巡逻任务正在执行。")
            return
        self.demo_start_button.configure(state="disabled")
        self.demo_continue_button.configure(state="disabled")
        self.demo_stop_button.configure(state="normal")
        self._demo_log(
            f"[DemoMode] 开始巡逻：点位={len(self.demo_route)} 轮次={rounds} "
            f"speed_ratio={speed_ratio} 精确对位={self.demo_precise_alignment_var.get()} "
            f"到点等待={self.demo_wait_after_arrival_var.get()} "
            f"结束动作={self.demo_end_action_var.get()}"
        )

    def _demo_stop_patrol(self) -> None:
        self.patrol_controller.stop()
        self.demo_continue_button.configure(state="disabled")
        self.demo_stop_button.configure(state="disabled")

    def _demo_continue_patrol(self) -> None:
        if self.patrol_controller.continue_next():
            self.demo_continue_button.configure(state="disabled")
            self._demo_log("[DemoMode] 点击继续下一点")

    def _demo_go_home(self) -> None:
        if self.patrol_controller.is_running():
            messagebox.showwarning("无法回充", "巡逻任务执行中，请先停止巡逻。")
            return
        self.demo_status_var.set("正在下发回充任务...")
        self._demo_log("[DemoMode] 下发回充电桩任务")

        def work() -> object:
            return self._create_demo_client().go_home()

        def done(result: object) -> None:
            action = result if isinstance(result, dict) else {}
            action_id = action.get("action_id", "-")
            self.demo_status_var.set(f"已下发回充任务 action_id={action_id}")
            self._demo_log(f"[DemoMode] 回充任务已下发 action_id={action_id}")

        self._demo_run_async(work, done)

    def _virtual_tracks_changed(self, catalog: TrackCatalog, aliases: dict[int, str]) -> None:
        self.virtual_track_catalog = catalog
        self.virtual_track_aliases = dict(aliases)
        choices: dict[str, VirtualTrack] = {}
        for track in sorted(catalog.tracks, key=lambda item: item.track_id):
            alias = aliases.get(track.track_id, f"轨道 {track.track_id}")
            label = (
                f"{alias} | ID={track.track_id} | "
                f"({track.start.x:.2f},{track.start.y:.2f})->({track.end.x:.2f},{track.end.y:.2f})"
            )
            choices[label] = track
        self.demo_track_choice_by_label = choices
        if hasattr(self, "demo_track_choice_combo"):
            self.demo_track_choice_combo.configure(values=list(choices))
        selected_label = self.demo_track_choice_var.get()
        if selected_label not in choices:
            selected_id = self._demo_track_id_from_label(selected_label)
            replacement = self._demo_track_label_for_id(selected_id) if selected_id is not None else ""
            self.demo_track_choice_var.set(replacement if replacement in choices else "")
        self._demo_render_route()
        self._demo_track_controls_changed()

    def _map_edit_block_reason(self) -> str:
        if self.running:
            return "摇杆控制正在运行，请先停止摇杆控制。"
        if self.patrol_controller.is_running():
            return "巡逻任务正在运行，请先停止巡逻任务。"
        if self.demo_recover_busy:
            return "重定位任务正在执行，请等待任务结束。"
        if self.demo_remote_active_direction is not None:
            return "电脑遥控正在运行，请先松开方向键或点击停止。"
        return ""

    def _demo_track_controls_changed(self, _event: object = None) -> None:
        strict = self._demo_selected_mode_value() == 1
        strategy_state = "readonly" if strict else "disabled"
        if hasattr(self, "demo_track_strategy_combo"):
            self.demo_track_strategy_combo.configure(state=strategy_state)
        specified = strict and self.demo_track_strategy_var.get() == DEMO_TRACK_STRATEGY_SINGLE
        combo_state = "readonly" if specified else "disabled"
        entry_state = "normal" if specified else "disabled"
        for name in ("demo_track_choice_combo", "demo_track_yaw_mode_combo"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(state=combo_state)
        for name in ("demo_track_hold_yaw_entry", "demo_track_target_yaw_entry"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(state=entry_state)
        if hasattr(self, "demo_track_use_station_yaw_check"):
            self.demo_track_use_station_yaw_check.configure(state=entry_state)

    def _demo_selected_track_option(self, mode: int, control_mode: int) -> MoveTrackOption | None:
        if mode != 1 or self.demo_track_strategy_var.get() == DEMO_TRACK_STRATEGY_AUTO:
            return None
        label = self.demo_track_choice_var.get()
        track = self.demo_track_choice_by_label.get(label)
        if track is None:
            raise ValueError("请选择一条已从底盘刷新得到的真实轨道")
        yaw_mode_by_label = {YAW_MODE_LABELS[1]: 1, YAW_MODE_LABELS[2]: 2}
        yaw_mode = yaw_mode_by_label.get(self.demo_track_yaw_mode_var.get())
        if yaw_mode is None:
            raise ValueError("任务级覆盖只支持沿轨朝向或保持航向")
        try:
            hold_yaw = float(self.demo_track_hold_yaw_var.get().strip())
            target_yaw = float(self.demo_track_target_yaw_var.get().strip())
        except ValueError as exc:
            raise ValueError("hold_yaw 和 target_yaw 必须是数字") from exc
        option = MoveTrackOption(
            track_id=track.track_id,
            profile_override=TrackYawProfile(
                yaw_mode=yaw_mode,
                hold_yaw=hold_yaw,
                target_yaw=target_yaw,
                use_station_yaw=self.demo_track_use_station_yaw_var.get(),
            ),
        )
        option.validate(mode, control_mode)
        return option

    def _demo_track_option_summary(self, option: MoveTrackOption | None) -> str:
        if option is None:
            return "自动规划"
        alias = self.virtual_track_aliases.get(option.track_id, f"轨道{option.track_id}")
        mode_label = YAW_MODE_LABELS.get(option.profile_override.yaw_mode, str(option.profile_override.yaw_mode))
        return f"{alias}#{option.track_id} / {mode_label}"

    def _demo_track_label_for_id(self, track_id: int | None) -> str:
        if track_id is None:
            return ""
        for label, track in self.demo_track_choice_by_label.items():
            if track.track_id == track_id:
                return label
        return ""

    def _demo_track_id_from_label(self, label: str) -> int | None:
        match = re.search(r"\bID=(-?\d+)\b", label)
        return int(match.group(1)) if match else None

    def _demo_test_virtual_track(self, track: VirtualTrack, reverse: bool) -> None:
        if self.running:
            messagebox.showwarning("无法测试", "请先停止摇杆控制。")
            return
        if self.patrol_controller.is_running():
            messagebox.showwarning("无法测试", "巡逻任务正在执行，请先停止巡逻。")
            return
        profile = track.reverse_profile if reverse else track.forward_profile
        if profile.yaw_mode not in (1, 2):
            messagebox.showwarning("无法测试", "任务级轨道覆盖仅支持 yaw_mode=1 或 2。")
            return
        station_id = track.station_start_id if reverse else track.station_end_id
        station = self.virtual_track_catalog.station_by_id(station_id)
        point = track.start if reverse else track.end
        target_yaw = station.yaw if station is not None else profile.target_yaw
        control_mode = 2 if profile.yaw_mode == 2 else 0
        option = MoveTrackOption(track_id=track.track_id, profile_override=profile)
        alias = self.virtual_track_aliases.get(track.track_id, f"轨道 {track.track_id}")
        direction_text = "反向前往起点" if reverse else "正向前往终点"
        if not messagebox.askyesno(
            "单轨测试",
            f"轨道：{alias} (ID={track.track_id})\n"
            f"方向：{direction_text}\n"
            f"yaw_mode={profile.yaw_mode} control_mode={control_mode}\n"
            f"目标：x={point.x:.3f}, y={point.y:.3f}, yaw={target_yaw:.3f}\n\n"
            "将以严格轨道模式下发，是否继续？",
            parent=self,
        ):
            return
        speed_ratio = self._demo_parse_speed_ratio()
        if speed_ratio is None:
            return
        poi = DemoPoi(
            id=f"track-{track.track_id}-{'start' if reverse else 'end'}",
            name=f"{alias} {direction_text}",
            pose=Pose2D(x=point.x, y=point.y, yaw=target_yaw),
            poi_type="virtual_track_test",
        )
        self.demo_status_var.set(f"正在测试轨道 ID={track.track_id}")
        self._demo_log(
            f"[DemoMode] 单轨测试：track_id={track.track_id} direction={'reverse' if reverse else 'forward'} "
            f"yaw_mode={profile.yaw_mode} hold_yaw={profile.hold_yaw} control_mode={control_mode}"
        )

        def work() -> object:
            client = self._create_demo_client()
            action = client.start_move_to(
                poi,
                mode=1,
                control_mode=control_mode,
                speed_ratio=speed_ratio,
                track_option=option,
            )
            action_id = get_action_id(action)
            ok = self.patrol_controller.wait_action_done(client, action_id, poi, respect_stop=False)
            return {"ok": ok, "action_id": action_id}

        def done(result: object) -> None:
            data = result if isinstance(result, dict) else {}
            action_id = data.get("action_id", "-")
            if data.get("ok"):
                self.demo_status_var.set(f"单轨测试完成 action_id={action_id}")
                self._demo_log(f"[DemoMode] 单轨测试完成 action_id={action_id}")
                messagebox.showinfo("测试完成", "单轨测试任务执行成功。", parent=self)
            else:
                self.demo_status_var.set(f"单轨测试失败 action_id={action_id}")
                self._demo_log(f"[DemoMode] 单轨测试失败 action_id={action_id}")
                messagebox.showerror("测试失败", "请查看演示日志中的动作状态和 API 返回。", parent=self)

        self._demo_run_async(work, done)

    def _demo_selected_mode_value(self) -> int:
        label = self.demo_waypoint_mode_var.get()
        for mode in NAVIGATION_MODES:
            if mode.label == label:
                return mode.mode
        return NAVIGATION_MODES[0].mode

    def _demo_selected_control_mode_value(self) -> int:
        label = self.demo_waypoint_control_mode_var.get()
        for mode in CONTROL_MODES:
            if mode.label == label:
                return mode.control_mode
        return CONTROL_MODES[0].control_mode

    def _demo_mode_label(self, value: int) -> str:
        for mode in NAVIGATION_MODES:
            if mode.mode == value:
                return mode.label
        return str(value)

    def _demo_control_mode_label(self, value: int) -> str:
        for mode in CONTROL_MODES:
            if mode.control_mode == value:
                return mode.label
        return str(value)

    def _handle_patrol_snapshot(self, snapshot: PatrolSnapshot) -> None:
        self.after(0, lambda value=snapshot: self._apply_patrol_snapshot(value))

    def _apply_patrol_snapshot(self, snapshot: PatrolSnapshot) -> None:
        self.demo_status_var.set(f"当前状态：{snapshot.message}")
        self.demo_target_var.set(f"当前目标：{snapshot.current_target}")
        if snapshot.total_rounds and snapshot.total_pois:
            self.demo_progress_var.set(
                f"进度：第 {snapshot.round_index} / {snapshot.total_rounds} 轮，"
                f"第 {snapshot.poi_index} / {snapshot.total_pois} 个点"
            )
        else:
            self.demo_progress_var.set("进度：-")
        if snapshot.running:
            self.demo_start_button.configure(state="disabled")
            self.demo_stop_button.configure(state="normal")
            continue_state = "normal" if snapshot.state == PatrolState.WAITING_NEXT else "disabled"
            self.demo_continue_button.configure(state=continue_state)
        else:
            self.demo_start_button.configure(state="normal")
            self.demo_stop_button.configure(state="disabled")
            self.demo_continue_button.configure(state="disabled")
        self._demo_remote_update_availability()
    def _on_close(self) -> None:
        self.demo_closing = True
        self._demo_remote_stop()
        self._demo_remote_close_controller()
        if self.patrol_controller.is_running():
            self.patrol_controller.stop()
        self._stop()
        self.destroy()

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", time.strftime("%H:%M:%S ") + message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")


def format_command(command: MotionCommand) -> str:
    command = command.rounded()
    return f"vx={command.vx:+.3f}  vy={command.vy:+.3f}  omega={command.omega:+.3f}"


def format_raw_value(event_type: str, number: int, value: object) -> str:
    if isinstance(value, tuple):
        return f"{event_type}{number}={value}"
    if isinstance(value, (float, int)):
        return f"{event_type}{number}={float(value):+.3f}"
    return f"{event_type}{number}={value}"


def to_display_mode(mode: str) -> str:
    return {
        "MAPPING": "映射确认 MAPPING",
        "DISABLED": "未使能 DISABLED",
        "MANUAL": "手动遥控 MANUAL",
        "ESTOP": "急停 ESTOP",
        "DISCONNECTED": "手柄失联 DISCONNECTED",
    }.get(mode, mode)


def parse_demo_remote_speed(label: str, raw: str, max_limit: float) -> float:
    if max_limit <= 0.0:
        return 0.0
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{label} 必须是数字") from exc
    if value <= 0.0:
        raise ValueError(f"{label} 必须大于 0")
    return min(value, max_limit)


def build_demo_remote_command(
    direction: str,
    *,
    lateral_enabled: bool,
    linear_speed: float,
    lateral_speed: float,
    angular_speed: float,
    duration_ms: int,
    smooth_stop: bool,
) -> MotionCommand:
    if direction == "forward":
        return MotionCommand(vx=linear_speed, duration_ms=duration_ms, smooth_stop=smooth_stop)
    if direction == "back":
        return MotionCommand(vx=-linear_speed, duration_ms=duration_ms, smooth_stop=smooth_stop)
    if direction == "left":
        if lateral_enabled:
            return MotionCommand(vy=lateral_speed, duration_ms=duration_ms, smooth_stop=smooth_stop)
        return MotionCommand(omega=angular_speed, duration_ms=duration_ms, smooth_stop=smooth_stop)
    if direction == "right":
        if lateral_enabled:
            return MotionCommand(vy=-lateral_speed, duration_ms=duration_ms, smooth_stop=smooth_stop)
        return MotionCommand(omega=-angular_speed, duration_ms=duration_ms, smooth_stop=smooth_stop)
    raise ValueError(f"未知电脑遥控方向：{direction}")


def demo_remote_direction_label(direction: str, lateral_enabled: bool) -> str:
    if direction == "forward":
        return "前进"
    if direction == "back":
        return "后退"
    if direction == "left":
        return "左横移" if lateral_enabled else "左转"
    if direction == "right":
        return "右横移" if lateral_enabled else "右转"
    return direction


def motion_model_supports_lateral(value: object) -> bool | None:
    text = str(value or "").strip().lower()
    if not text:
        return None
    supported_tokens = ("omni", "holonomic", "mecanum", "swerve", "4w4s", "4ws", "omnidirectional")
    unsupported_tokens = ("differential", "diff", "ackermann", "tricycle", "two_wheel", "skid")
    if any(token in text for token in supported_tokens):
        return True
    if any(token in text for token in unsupported_tokens):
        return False
    return None


def local_route_source_ip(host: str, port: str | int) -> str | None:
    host = (host or "").strip()
    if not host:
        return None
    try:
        port_value = int(str(port).strip() or "1448")
    except ValueError:
        port_value = 1448
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((host, port_value))
            return str(sock.getsockname()[0])
    except OSError:
        return None


def format_ap_route_hint(host: str, source_ip: str | None) -> str:
    host = (host or "").strip()
    if not host.startswith(ROBOT_AP_PREFIX) or not source_ip:
        return ""
    if source_ip.startswith(ROBOT_AP_PREFIX):
        return ""
    return (
        f"[DemoMode] AP 网络提示：当前电脑访问 {host} 时使用本机地址 {source_ip}，"
        f"不在 {ROBOT_AP_PREFIX}x 网段；请先连接机器人 Wi-Fi/AP 后再检测连接。"
    )


def friendly_start_error(exc: Exception) -> str:
    text = str(exc)
    if "joystick index" in text or "not found" in text or "未检测" in text:
        return (
            f"{text}\n\n"
            "没有检测到手柄输入设备。请按顺序检查：\n"
            "1. USB接收器是否已插入；\n"
            "2. 手柄是否开机，必要时按 HOME/模式键唤醒；\n"
            "3. UI里 Input 优先选择 xinput，仍不行再试 pygame；\n"
            "4. 点击“检测手柄”确认 xinput 或 pygame 是否能看到设备；\n"
            "5. 关闭可能占用手柄的游戏、Steam、浏览器游戏页等程序。"
        )
    return text


def main() -> None:
    JoystickControllerApp().mainloop()


if __name__ == "__main__":
    main()





















