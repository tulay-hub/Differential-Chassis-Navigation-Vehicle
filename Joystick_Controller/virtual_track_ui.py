"""Tkinter panel for remote virtual-track management."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Any, Callable

from virtual_track import (
    DIRECTION_LABELS,
    YAW_MODE_LABELS,
    Point2D,
    RouteTrackRef,
    StoredTrackRoute,
    TrackCatalog,
    TrackDraft,
    TrackLocalStore,
    TrackYawProfile,
    VirtualTrack,
    VirtualTrackError,
    VirtualTrackService,
    robot_store_key,
    validate_route_topology,
)


YAW_LABEL_TO_VALUE = {label: value for value, label in YAW_MODE_LABELS.items()}
DIRECTION_LABEL_TO_VALUE = {label: value for value, label in DIRECTION_LABELS.items()}
CURVE_LABEL_TO_VALUE = {"直线": 0, "三次贝塞尔": 1}


class VirtualTrackPanel(ttk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        host_var: tk.StringVar,
        port_var: tk.StringVar,
        connection_var: tk.StringVar,
        client_factory: Callable[[], Any],
        shared_log: Callable[[str], None],
        save_map: Callable[[], None],
        test_track: Callable[[VirtualTrack, bool], None],
        tracks_changed: Callable[[TrackCatalog, dict[int, str]], None],
    ) -> None:
        super().__init__(parent)
        self.host_var = host_var
        self.port_var = port_var
        self.connection_var = connection_var
        self.client_factory = client_factory
        self.shared_log = shared_log
        self.save_map_callback = save_map
        self.test_track_callback = test_track
        self.tracks_changed_callback = tracks_changed
        self.store = TrackLocalStore()
        self.catalog = TrackCatalog(tracks=(), stations=())
        self.pois: list[Any] = []
        self.poi_by_label: dict[str, Any] = {}
        self.selected_track_id: int | None = None
        self.route_items: list[RouteTrackRef] = []
        self.busy = False

        self.endpoint_var = tk.StringVar()
        self.status_var = tk.StringVar(value="请连接机器人并刷新轨道")
        self.search_var = tk.StringVar()
        self.track_id_var = tk.StringVar(value="自动生成")
        self.alias_var = tk.StringVar()
        self.start_poi_var = tk.StringVar()
        self.end_poi_var = tk.StringVar()
        self.start_x_var = tk.StringVar(value="0.0")
        self.start_y_var = tk.StringVar(value="0.0")
        self.start_yaw_var = tk.StringVar(value="0.0")
        self.start_station_var = tk.StringVar(value="自动关联")
        self.end_x_var = tk.StringVar(value="1.0")
        self.end_y_var = tk.StringVar(value="0.0")
        self.end_yaw_var = tk.StringVar(value="0.0")
        self.end_station_var = tk.StringVar(value="自动关联")
        self.direction_var = tk.StringVar(value=DIRECTION_LABELS[0])
        self.curve_type_var = tk.StringVar(value="直线")
        self.cp1_x_var = tk.StringVar(value="0.33")
        self.cp1_y_var = tk.StringVar(value="0.0")
        self.cp2_x_var = tk.StringVar(value="0.67")
        self.cp2_y_var = tk.StringVar(value="0.0")
        self.forward_vars = self._new_profile_vars()
        self.reverse_vars = self._new_profile_vars()
        self.route_name_var = tk.StringVar()
        self.route_select_var = tk.StringVar()
        self.route_direction_var = tk.StringVar(value="正向")
        self.route_validation_var = tk.StringVar(value="尚未校验")

        self._build_ui()
        self.search_var.trace_add("write", lambda *_args: self._render_track_list())
        self.curve_type_var.trace_add("write", lambda *_args: self._update_curve_controls())
        self.host_var.trace_add("write", lambda *_args: self._network_changed())
        self.port_var.trace_add("write", lambda *_args: self._network_changed())
        self._update_endpoint_text()
        self._load_route_names()

    def _new_profile_vars(self) -> dict[str, tk.Variable]:
        return {
            "yaw_mode": tk.StringVar(value=YAW_MODE_LABELS[0]),
            "hold_yaw": tk.StringVar(value="0.0"),
            "target_yaw": tk.StringVar(value="0.0"),
            "use_station_yaw": tk.BooleanVar(value=True),
        }

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        top = ttk.LabelFrame(self, text="机器人与轨道操作")
        top.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        top.columnconfigure(7, weight=1)
        ttk.Label(top, text="当前机器人").grid(row=0, column=0, padx=(8, 3), pady=5)
        ttk.Label(top, textvariable=self.endpoint_var, width=24).grid(row=0, column=1, sticky="w", padx=3, pady=5)
        ttk.Label(top, textvariable=self.connection_var, width=10).grid(row=0, column=2, sticky="w", padx=(4, 8), pady=5)
        ttk.Button(top, text="刷新轨道", command=self.refresh_tracks).grid(row=0, column=3, padx=4, pady=5)
        ttk.Button(top, text="新建轨道", command=self.new_track).grid(row=0, column=4, padx=4, pady=5)
        ttk.Button(top, text="保存地图", command=self.save_map_callback).grid(row=0, column=5, padx=4, pady=5)
        ttk.Label(top, textvariable=self.status_var).grid(row=0, column=6, columnspan=2, sticky="w", padx=8, pady=5)

        vertical = ttk.PanedWindow(self, orient=tk.VERTICAL)
        vertical.grid(row=1, column=0, sticky="nsew", padx=10, pady=(4, 10))

        upper = ttk.PanedWindow(vertical, orient=tk.HORIZONTAL)
        list_frame = ttk.LabelFrame(upper, text="虚拟轨道列表")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(1, weight=1)
        search = ttk.Frame(list_frame)
        search.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        search.columnconfigure(1, weight=1)
        ttk.Label(search, text="搜索").grid(row=0, column=0, padx=(0, 4))
        ttk.Entry(search, textvariable=self.search_var).grid(row=0, column=1, sticky="ew")
        columns = ("alias", "id", "start", "end", "direction")
        self.track_tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=10)
        for name, title in (
            ("alias", "名称"),
            ("id", "ID"),
            ("start", "起点"),
            ("end", "终点"),
            ("direction", "方向"),
        ):
            self.track_tree.heading(name, text=title)
        self.track_tree.column("alias", width=105, stretch=True)
        self.track_tree.column("id", width=48, anchor="center", stretch=False)
        self.track_tree.column("start", width=105, anchor="e", stretch=False)
        self.track_tree.column("end", width=105, anchor="e", stretch=False)
        self.track_tree.column("direction", width=62, anchor="center", stretch=False)
        self.track_tree.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.track_tree.bind("<<TreeviewSelect>>", self._on_track_selected)

        editor = self._build_editor(upper)
        upper.add(list_frame, weight=1)
        upper.add(editor, weight=2)

        lower = ttk.PanedWindow(vertical, orient=tk.HORIZONTAL)
        route_frame = self._build_route_manager(lower)
        log_frame = ttk.LabelFrame(lower, text="轨道操作日志")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = scrolledtext.ScrolledText(log_frame, height=8, state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        lower.add(route_frame, weight=3)
        lower.add(log_frame, weight=2)

        vertical.add(upper, weight=3)
        vertical.add(lower, weight=2)

    def _build_editor(self, parent: tk.Misc) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(parent, text="轨道参数编辑")
        for column in range(8):
            frame.columnconfigure(column, weight=1 if column in (1, 3, 5, 7) else 0)

        ttk.Label(frame, text="本机名称").grid(row=0, column=0, sticky="e", padx=(8, 3), pady=4)
        ttk.Entry(frame, textvariable=self.alias_var).grid(row=0, column=1, sticky="ew", padx=3, pady=4)
        ttk.Label(frame, text="轨道ID").grid(row=0, column=2, sticky="e", padx=(8, 3), pady=4)
        ttk.Entry(frame, textvariable=self.track_id_var, state="readonly", width=10).grid(row=0, column=3, sticky="ew", padx=3, pady=4)
        ttk.Label(frame, text="方向").grid(row=0, column=4, sticky="e", padx=(8, 3), pady=4)
        ttk.Combobox(
            frame,
            textvariable=self.direction_var,
            values=list(DIRECTION_LABEL_TO_VALUE),
            state="readonly",
            width=9,
        ).grid(row=0, column=5, sticky="ew", padx=3, pady=4)
        ttk.Label(frame, text="曲线").grid(row=0, column=6, sticky="e", padx=(8, 3), pady=4)
        ttk.Combobox(
            frame,
            textvariable=self.curve_type_var,
            values=list(CURVE_LABEL_TO_VALUE),
            state="readonly",
            width=11,
        ).grid(row=0, column=7, sticky="ew", padx=(3, 8), pady=4)

        poi_picker = ttk.Frame(frame)
        poi_picker.grid(row=1, column=0, columnspan=8, sticky="ew", padx=8, pady=2)
        poi_picker.columnconfigure(1, weight=1)
        poi_picker.columnconfigure(4, weight=1)
        ttk.Label(poi_picker, text="起点POI").grid(row=0, column=0, sticky="e", padx=(0, 3))
        self.start_poi_combo = ttk.Combobox(
            poi_picker,
            textvariable=self.start_poi_var,
            state="readonly",
            width=31,
        )
        self.start_poi_combo.grid(row=0, column=1, sticky="ew", padx=3)
        self.start_poi_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_poi("start"))
        ttk.Button(poi_picker, text="填入起点", command=lambda: self._apply_poi("start")).grid(
            row=0, column=2, padx=(3, 10)
        )
        ttk.Label(poi_picker, text="终点POI").grid(row=0, column=3, sticky="e", padx=(0, 3))
        self.end_poi_combo = ttk.Combobox(
            poi_picker,
            textvariable=self.end_poi_var,
            state="readonly",
            width=31,
        )
        self.end_poi_combo.grid(row=0, column=4, sticky="ew", padx=3)
        self.end_poi_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_poi("end"))
        ttk.Button(poi_picker, text="填入终点", command=lambda: self._apply_poi("end")).grid(
            row=0, column=5, padx=(3, 0)
        )

        self._coordinate_row(frame, 2, "起点", self.start_x_var, self.start_y_var, self.start_yaw_var, self.start_station_var)
        self._coordinate_row(frame, 3, "终点", self.end_x_var, self.end_y_var, self.end_yaw_var, self.end_station_var)

        cp_frame = ttk.Frame(frame)
        cp_frame.grid(row=4, column=0, columnspan=8, sticky="ew", padx=8, pady=2)
        self.curve_widgets: list[tk.Widget] = []
        for text, variable in (
            ("控制点1 X", self.cp1_x_var),
            ("Y", self.cp1_y_var),
            ("控制点2 X", self.cp2_x_var),
            ("Y", self.cp2_y_var),
        ):
            label = ttk.Label(cp_frame, text=text)
            entry = ttk.Entry(cp_frame, textvariable=variable, width=9)
            label.pack(side="left", padx=(0, 3))
            entry.pack(side="left", padx=(0, 8))
            self.curve_widgets.extend((label, entry))

        profiles = ttk.Frame(frame)
        profiles.grid(row=5, column=0, columnspan=8, sticky="nsew", padx=8, pady=4)
        profiles.columnconfigure(0, weight=1)
        profiles.columnconfigure(1, weight=1)
        self._build_profile_fields(profiles, "正向航向参数", self.forward_vars, 0)
        self._build_profile_fields(profiles, "反向航向参数", self.reverse_vars, 1)

        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, columnspan=8, sticky="ew", padx=8, pady=(3, 7))
        ttk.Button(buttons, text="保存轨道", command=self.save_track).pack(side="left")
        ttk.Button(buttons, text="取消修改", command=self._reload_selected).pack(side="left", padx=6)
        ttk.Button(buttons, text="删除轨道", command=self.delete_track).pack(side="left")
        ttk.Separator(buttons, orient=tk.VERTICAL).pack(side="left", fill="y", padx=10)
        ttk.Button(buttons, text="测试前往终点", command=lambda: self._test_selected(False)).pack(side="left")
        ttk.Button(buttons, text="测试前往起点", command=lambda: self._test_selected(True)).pack(side="left", padx=6)
        ttk.Label(buttons, text="测试采用严格轨道并临时覆盖当前方向的航向参数").pack(side="left", padx=8)
        self._update_curve_controls()
        return frame

    def _coordinate_row(
        self,
        parent: ttk.LabelFrame,
        row: int,
        title: str,
        x_var: tk.StringVar,
        y_var: tk.StringVar,
        yaw_var: tk.StringVar,
        station_var: tk.StringVar,
    ) -> None:
        ttk.Label(parent, text=title).grid(row=row, column=0, sticky="e", padx=(8, 3), pady=4)
        line = ttk.Frame(parent)
        line.grid(row=row, column=1, columnspan=7, sticky="ew", padx=(3, 8), pady=4)
        for text, variable, width in (
            ("X", x_var, 10),
            ("Y", y_var, 10),
            ("Yaw(rad)", yaw_var, 10),
            ("Station ID", station_var, 28),
        ):
            ttk.Label(line, text=text).pack(side="left", padx=(0, 3))
            state = "readonly" if variable is station_var else "normal"
            ttk.Entry(line, textvariable=variable, width=width, state=state).pack(side="left", padx=(0, 10))

    def _build_profile_fields(
        self,
        parent: ttk.Frame,
        title: str,
        variables: dict[str, tk.Variable],
        column: int,
    ) -> None:
        frame = ttk.LabelFrame(parent, text=title)
        frame.grid(row=0, column=column, sticky="nsew", padx=(0, 4) if column == 0 else (4, 0))
        for index in range(4):
            frame.columnconfigure(index, weight=1 if index in (1, 3) else 0)
        ttk.Label(frame, text="yaw_mode").grid(row=0, column=0, sticky="e", padx=(6, 3), pady=4)
        ttk.Combobox(
            frame,
            textvariable=variables["yaw_mode"],
            values=list(YAW_LABEL_TO_VALUE),
            state="readonly",
            width=14,
        ).grid(row=0, column=1, sticky="ew", padx=3, pady=4)
        ttk.Label(frame, text="hold_yaw").grid(row=0, column=2, sticky="e", padx=(8, 3), pady=4)
        ttk.Entry(frame, textvariable=variables["hold_yaw"], width=10).grid(row=0, column=3, sticky="ew", padx=(3, 6), pady=4)
        ttk.Label(frame, text="target_yaw").grid(row=1, column=0, sticky="e", padx=(6, 3), pady=4)
        ttk.Entry(frame, textvariable=variables["target_yaw"], width=10).grid(row=1, column=1, sticky="ew", padx=3, pady=4)
        ttk.Checkbutton(frame, text="使用站点航向", variable=variables["use_station_yaw"]).grid(
            row=1, column=2, columnspan=2, sticky="w", padx=8, pady=4
        )

    def _build_route_manager(self, parent: tk.Misc) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(parent, text="串联路线配置（本机保存）")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        header = ttk.Frame(frame)
        header.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        ttk.Label(header, text="路线").pack(side="left")
        self.route_combo = ttk.Combobox(header, textvariable=self.route_select_var, state="readonly", width=20)
        self.route_combo.pack(side="left", padx=4)
        self.route_combo.bind("<<ComboboxSelected>>", self._load_selected_route)
        ttk.Label(header, text="名称").pack(side="left", padx=(8, 0))
        ttk.Entry(header, textvariable=self.route_name_var, width=18).pack(side="left", padx=4)
        ttk.Button(header, text="新建", command=self._new_route).pack(side="left", padx=3)
        ttk.Button(header, text="保存", command=self._save_route).pack(side="left", padx=3)
        ttk.Button(header, text="删除", command=self._delete_route).pack(side="left", padx=3)

        tools = ttk.Frame(frame)
        tools.grid(row=1, column=0, sticky="ew", padx=6, pady=(0, 4))
        ttk.Label(tools, text="加入方向").pack(side="left")
        ttk.Combobox(
            tools,
            textvariable=self.route_direction_var,
            values=("正向", "反向"),
            state="readonly",
            width=7,
        ).pack(side="left", padx=4)
        ttk.Button(tools, text="添加左侧选中轨道", command=self._add_track_to_route).pack(side="left", padx=3)
        ttk.Button(tools, text="上移", command=lambda: self._move_route_item(-1)).pack(side="left", padx=3)
        ttk.Button(tools, text="下移", command=lambda: self._move_route_item(1)).pack(side="left", padx=3)
        ttk.Button(tools, text="切换方向", command=self._toggle_route_direction).pack(side="left", padx=3)
        ttk.Button(tools, text="移除", command=self._remove_route_item).pack(side="left", padx=3)
        ttk.Button(tools, text="校验连接", command=self._validate_route).pack(side="left", padx=(10, 3))

        columns = ("index", "alias", "id", "run_direction", "from", "to")
        self.route_tree = ttk.Treeview(frame, columns=columns, show="headings", height=6)
        for name, title in (
            ("index", "#"),
            ("alias", "轨道"),
            ("id", "ID"),
            ("run_direction", "执行方向"),
            ("from", "起点Station"),
            ("to", "终点Station"),
        ):
            self.route_tree.heading(name, text=title)
        self.route_tree.column("index", width=34, anchor="center", stretch=False)
        self.route_tree.column("alias", width=110, stretch=True)
        self.route_tree.column("id", width=48, anchor="center", stretch=False)
        self.route_tree.column("run_direction", width=72, anchor="center", stretch=False)
        self.route_tree.column("from", width=145, stretch=True)
        self.route_tree.column("to", width=145, stretch=True)
        self.route_tree.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 3))
        ttk.Label(frame, textvariable=self.route_validation_var).grid(row=3, column=0, sticky="w", padx=6, pady=(0, 6))
        return frame

    def _robot_key(self) -> str:
        return robot_store_key(self.host_var.get(), self.port_var.get())

    def _network_changed(self) -> None:
        self._update_endpoint_text()
        self.connection_var.set("未检测")
        self.status_var.set("机器人地址已变化，请重新刷新轨道")
        self.catalog = TrackCatalog(tracks=(), stations=())
        self.selected_track_id = None
        self.set_pois([])
        self._render_track_list()
        self._load_route_names()
        self.tracks_changed_callback(self.catalog, {})

    def _update_endpoint_text(self) -> None:
        self.endpoint_var.set(f"{self.host_var.get().strip()}:{self.port_var.get().strip()}")

    def refresh_tracks(self) -> None:
        def done(result: object) -> None:
            catalog, pois, poi_error = result  # type: ignore[misc]
            assert isinstance(catalog, TrackCatalog)
            self.catalog = catalog
            if isinstance(pois, list):
                self.set_pois(pois)
            self.connection_var.set("已连接")
            self.status_var.set(
                f"轨道 {len(catalog.tracks)} 条，Station {len(catalog.stations)} 个，POI {len(self.pois)} 个"
            )
            self._render_track_list()
            aliases = self.store.aliases(self._robot_key())
            self.tracks_changed_callback(catalog, aliases)
            self._log(
                f"刷新完成：轨道={len(catalog.tracks)} Station={len(catalog.stations)} POI={len(self.pois)}"
            )
            if poi_error:
                self._log(f"POI 刷新失败，已保留轨道数据：{poi_error}")

        def work() -> object:
            client = self.client_factory()
            catalog = VirtualTrackService(client).refresh()
            try:
                pois = client.get_pois()
            except Exception as exc:
                return catalog, None, str(exc)
            return catalog, pois, ""

        self._run_async(work, done, "刷新轨道")

    def set_pois(self, pois: list[Any]) -> None:
        """Update POI pickers from the shared demo-page POI catalog."""
        start_selection = self.start_poi_var.get()
        end_selection = self.end_poi_var.get()
        self.pois = list(pois)
        self.poi_by_label = {}
        labels: list[str] = []
        for index, poi in enumerate(self.pois, start=1):
            pose = getattr(poi, "pose", None)
            if pose is None:
                continue
            name = str(getattr(poi, "name", "") or f"POI {index}")
            poi_id = str(getattr(poi, "id", "") or "-")
            label = (
                f"{index}. {name} | x={float(pose.x):.3f} y={float(pose.y):.3f} "
                f"yaw={float(pose.yaw):.3f} | {poi_id[:8]}"
            )
            labels.append(label)
            self.poi_by_label[label] = poi
        if hasattr(self, "start_poi_combo"):
            self.start_poi_combo.configure(values=labels)
            self.end_poi_combo.configure(values=labels)
        self.start_poi_var.set(start_selection if start_selection in self.poi_by_label else "")
        self.end_poi_var.set(end_selection if end_selection in self.poi_by_label else "")

    def _apply_poi(self, endpoint: str) -> None:
        selection_var = self.start_poi_var if endpoint == "start" else self.end_poi_var
        poi = self.poi_by_label.get(selection_var.get())
        if poi is None:
            messagebox.showwarning("未选择 POI", "请先从列表中选择一个 POI。", parent=self)
            return
        pose = poi.pose
        if endpoint == "start":
            x_var, y_var, yaw_var, station_var, endpoint_name = (
                self.start_x_var,
                self.start_y_var,
                self.start_yaw_var,
                self.start_station_var,
                "起点",
            )
        else:
            x_var, y_var, yaw_var, station_var, endpoint_name = (
                self.end_x_var,
                self.end_y_var,
                self.end_yaw_var,
                self.end_station_var,
                "终点",
            )
        x_var.set(f"{float(pose.x):.6f}")
        y_var.set(f"{float(pose.y):.6f}")
        yaw_var.set(f"{float(pose.yaw):.6f}")
        station_var.set("自动关联")
        self.status_var.set(f"已将 POI「{poi.name}」填入轨道{endpoint_name}")
        self._log(
            f"POI 填入{endpoint_name}：{poi.name} x={float(pose.x):.3f} "
            f"y={float(pose.y):.3f} yaw={float(pose.yaw):.3f}"
        )

    def new_track(self) -> None:
        self.selected_track_id = None
        self.track_id_var.set("自动生成")
        self.alias_var.set("")
        self.start_poi_var.set("")
        self.end_poi_var.set("")
        self.start_x_var.set("0.0")
        self.start_y_var.set("0.0")
        self.start_yaw_var.set("0.0")
        self.start_station_var.set("自动关联")
        self.end_x_var.set("1.0")
        self.end_y_var.set("0.0")
        self.end_yaw_var.set("0.0")
        self.end_station_var.set("自动关联")
        self.direction_var.set(DIRECTION_LABELS[0])
        self.curve_type_var.set("直线")
        self._set_profile_vars(self.forward_vars, TrackYawProfile())
        self._set_profile_vars(self.reverse_vars, TrackYawProfile())
        self.track_tree.selection_remove(self.track_tree.selection())
        self.status_var.set("正在新建轨道，ID 将由底盘生成")

    def save_track(self) -> None:
        try:
            draft = self._read_draft()
        except (ValueError, VirtualTrackError) as exc:
            messagebox.showwarning("参数无效", str(exc), parent=self)
            return
        aliases = self.store.aliases(self._robot_key())
        duplicate = next(
            (
                track_id
                for track_id, alias in aliases.items()
                if alias.casefold() == draft.alias.casefold() and track_id != self.selected_track_id
            ),
            None,
        )
        if duplicate is not None:
            messagebox.showwarning("名称重复", f"本机已有同名轨道，ID={duplicate}", parent=self)
            return
        selected = self.catalog.track_by_id(self.selected_track_id) if self.selected_track_id is not None else None

        def work() -> object:
            service = VirtualTrackService(self.client_factory())
            return service.update_track(selected, draft) if selected is not None else service.create_track(draft)

        def done(result: object) -> None:
            track, catalog = result  # type: ignore[misc]
            assert isinstance(track, VirtualTrack) and isinstance(catalog, TrackCatalog)
            self.store.set_alias(self._robot_key(), track.track_id, draft.alias)
            self.catalog = catalog
            self.selected_track_id = track.track_id
            self._render_track_list()
            if self.track_tree.exists(str(track.track_id)):
                self.track_tree.selection_set(str(track.track_id))
                self.track_tree.see(str(track.track_id))
            self._load_track(track)
            self.tracks_changed_callback(catalog, self.store.aliases(self._robot_key()))
            self.status_var.set(f"轨道保存成功，ID={track.track_id}；请保存地图")
            self._log(f"轨道保存成功：{draft.alias} ID={track.track_id}，运行时拓扑已修改，请保存地图")
            messagebox.showinfo("保存成功", f"轨道已写入底盘，真实 ID={track.track_id}。\n请确认后保存地图。", parent=self)

        self._run_async(work, done, "保存轨道")

    def delete_track(self) -> None:
        track = self.catalog.track_by_id(self.selected_track_id) if self.selected_track_id is not None else None
        if track is None:
            messagebox.showwarning("无法删除", "请先选择底盘中的轨道。", parent=self)
            return
        aliases = self.store.aliases(self._robot_key())
        alias = aliases.get(track.track_id, f"轨道 {track.track_id}")
        route_names = [route.name for route in self.store.routes(self._robot_key()) if any(item.track_id == track.track_id for item in route.tracks)]
        warning = f"确定删除「{alias}」(ID={track.track_id})？"
        if route_names:
            warning += "\n本机路线仍引用该轨道：" + "、".join(route_names)
        if not messagebox.askyesno("删除轨道", warning, parent=self):
            return

        def done(result: object) -> None:
            assert isinstance(result, TrackCatalog)
            self.store.remove_alias(self._robot_key(), track.track_id)
            self.catalog = result
            self.new_track()
            self._render_track_list()
            self.tracks_changed_callback(result, self.store.aliases(self._robot_key()))
            self.status_var.set(f"轨道 ID={track.track_id} 已删除；请保存地图")
            self._log(f"轨道删除成功：ID={track.track_id}；本机路线引用已保留为失效项")

        self._run_async(lambda: VirtualTrackService(self.client_factory()).delete_track(track), done, "删除轨道")

    def _read_draft(self) -> TrackDraft:
        if self.start_poi_var.get() and self.start_poi_var.get() == self.end_poi_var.get():
            raise VirtualTrackError("起点 POI 和终点 POI 不能选择同一个点位")
        curve_type = CURVE_LABEL_TO_VALUE[self.curve_type_var.get()]
        cp1 = Point2D(float(self.cp1_x_var.get()), float(self.cp1_y_var.get())) if curve_type == 1 else None
        cp2 = Point2D(float(self.cp2_x_var.get()), float(self.cp2_y_var.get())) if curve_type == 1 else None
        draft = TrackDraft(
            alias=self.alias_var.get().strip(),
            start=Point2D(float(self.start_x_var.get()), float(self.start_y_var.get())),
            end=Point2D(float(self.end_x_var.get()), float(self.end_y_var.get())),
            start_yaw=float(self.start_yaw_var.get()),
            end_yaw=float(self.end_yaw_var.get()),
            direction=DIRECTION_LABEL_TO_VALUE[self.direction_var.get()],
            curve_type=curve_type,
            control_point1=cp1,
            control_point2=cp2,
            forward_profile=self._read_profile(self.forward_vars),
            reverse_profile=self._read_profile(self.reverse_vars),
        )
        draft.validate()
        return draft

    def _read_profile(self, variables: dict[str, tk.Variable]) -> TrackYawProfile:
        profile = TrackYawProfile(
            yaw_mode=YAW_LABEL_TO_VALUE[str(variables["yaw_mode"].get())],
            hold_yaw=float(variables["hold_yaw"].get()),
            target_yaw=float(variables["target_yaw"].get()),
            use_station_yaw=bool(variables["use_station_yaw"].get()),
        )
        profile.validate()
        return profile

    def _render_track_list(self) -> None:
        if not hasattr(self, "track_tree"):
            return
        selected = self.selected_track_id
        aliases = self.store.aliases(self._robot_key())
        needle = self.search_var.get().strip().casefold()
        self.track_tree.delete(*self.track_tree.get_children())
        for track in sorted(self.catalog.tracks, key=lambda item: item.track_id):
            alias = aliases.get(track.track_id, f"轨道 {track.track_id}")
            haystack = f"{alias} {track.track_id} {track.station_start_id} {track.station_end_id}".casefold()
            if needle and needle not in haystack:
                continue
            self.track_tree.insert(
                "",
                "end",
                iid=str(track.track_id),
                values=(
                    alias,
                    track.track_id,
                    f"{track.start.x:.3f}, {track.start.y:.3f}",
                    f"{track.end.x:.3f}, {track.end.y:.3f}",
                    DIRECTION_LABELS.get(track.direction, str(track.direction)),
                ),
            )
        if selected is not None and self.track_tree.exists(str(selected)):
            self.track_tree.selection_set(str(selected))

    def _on_track_selected(self, _event: object = None) -> None:
        selected = self.track_tree.selection()
        if not selected:
            return
        try:
            track_id = int(selected[0])
        except ValueError:
            return
        track = self.catalog.track_by_id(track_id)
        if track is not None:
            self.selected_track_id = track_id
            self._load_track(track)

    def _load_track(self, track: VirtualTrack) -> None:
        aliases = self.store.aliases(self._robot_key())
        start_station = self.catalog.station_by_id(track.station_start_id)
        end_station = self.catalog.station_by_id(track.station_end_id)
        self.track_id_var.set(str(track.track_id))
        self.alias_var.set(aliases.get(track.track_id, f"轨道 {track.track_id}"))
        self.start_x_var.set(f"{track.start.x:.6f}")
        self.start_y_var.set(f"{track.start.y:.6f}")
        self.start_yaw_var.set(f"{(start_station.yaw if start_station else 0.0):.6f}")
        self.start_station_var.set(track.station_start_id or "缺失")
        self.end_x_var.set(f"{track.end.x:.6f}")
        self.end_y_var.set(f"{track.end.y:.6f}")
        self.end_yaw_var.set(f"{(end_station.yaw if end_station else 0.0):.6f}")
        self.end_station_var.set(track.station_end_id or "缺失")
        self.start_poi_var.set(self._matching_poi_label(track.start.x, track.start.y))
        self.end_poi_var.set(self._matching_poi_label(track.end.x, track.end.y))
        self.direction_var.set(DIRECTION_LABELS.get(track.direction, DIRECTION_LABELS[0]))
        self.curve_type_var.set("三次贝塞尔" if track.curve_type == 1 else "直线")
        if track.control_point1:
            self.cp1_x_var.set(str(track.control_point1.x))
            self.cp1_y_var.set(str(track.control_point1.y))
        if track.control_point2:
            self.cp2_x_var.set(str(track.control_point2.x))
            self.cp2_y_var.set(str(track.control_point2.y))
        self._set_profile_vars(self.forward_vars, track.forward_profile)
        self._set_profile_vars(self.reverse_vars, track.reverse_profile)
        self.status_var.set(f"已选择轨道 ID={track.track_id}")

    def _matching_poi_label(self, x: float, y: float) -> str:
        for label, poi in self.poi_by_label.items():
            pose = getattr(poi, "pose", None)
            if pose is not None and abs(float(pose.x) - x) <= 1e-4 and abs(float(pose.y) - y) <= 1e-4:
                return label
        return ""

    def _reload_selected(self) -> None:
        track = self.catalog.track_by_id(self.selected_track_id) if self.selected_track_id is not None else None
        if track is None:
            self.new_track()
        else:
            self._load_track(track)

    def _set_profile_vars(self, variables: dict[str, tk.Variable], profile: TrackYawProfile) -> None:
        variables["yaw_mode"].set(YAW_MODE_LABELS.get(profile.yaw_mode, YAW_MODE_LABELS[0]))
        variables["hold_yaw"].set(str(profile.hold_yaw))
        variables["target_yaw"].set(str(profile.target_yaw))
        variables["use_station_yaw"].set(profile.use_station_yaw)

    def _update_curve_controls(self) -> None:
        state = "normal" if self.curve_type_var.get() == "三次贝塞尔" else "disabled"
        for widget in getattr(self, "curve_widgets", []):
            try:
                widget.configure(state=state)
            except tk.TclError:
                pass

    def _test_selected(self, reverse: bool) -> None:
        track = self.catalog.track_by_id(self.selected_track_id) if self.selected_track_id is not None else None
        if track is None:
            messagebox.showwarning("无法测试", "请先选择一条轨道。", parent=self)
            return
        if reverse and track.direction not in (0, -1):
            messagebox.showwarning("方向不允许", "该轨道只允许正向运行。", parent=self)
            return
        if not reverse and track.direction not in (0, 1):
            messagebox.showwarning("方向不允许", "该轨道只允许反向运行。", parent=self)
            return
        profile = track.reverse_profile if reverse else track.forward_profile
        if profile.yaw_mode not in (1, 2):
            messagebox.showwarning(
                "无法临时覆盖",
                "单轨测试的任务级覆盖仅支持 yaw_mode=1（沿轨）或 2（Hold Yaw）。请先修改该方向的航向参数。",
                parent=self,
            )
            return
        self.test_track_callback(track, reverse)

    def _load_route_names(self) -> None:
        routes = self.store.routes(self._robot_key())
        names = [route.name for route in routes]
        if hasattr(self, "route_combo"):
            self.route_combo.configure(values=names)
        if self.route_select_var.get() not in names:
            self.route_select_var.set("")

    def _new_route(self) -> None:
        self.route_select_var.set("")
        self.route_name_var.set("")
        self.route_items = []
        self.route_validation_var.set("尚未校验")
        self._render_route()

    def _load_selected_route(self, _event: object = None) -> None:
        name = self.route_select_var.get()
        route = next((item for item in self.store.routes(self._robot_key()) if item.name == name), None)
        if route is None:
            return
        self.route_name_var.set(route.name)
        self.route_items = list(route.tracks)
        self.route_validation_var.set("已加载，保存或执行前请重新校验")
        self._render_route()

    def _save_route(self) -> None:
        name = self.route_name_var.get().strip()
        if not name:
            messagebox.showwarning("名称为空", "请输入串联路线名称。", parent=self)
            return
        if not self.route_items:
            messagebox.showwarning("路线为空", "请先加入轨道。", parent=self)
            return
        route = StoredTrackRoute(name=name, tracks=list(self.route_items))
        issues = validate_route_topology(route, self.catalog)
        if issues:
            messagebox.showwarning("路线校验未通过", "\n".join(issues), parent=self)
            self.route_validation_var.set(f"校验失败：{issues[0]}")
            return
        self.store.save_route(self._robot_key(), route)
        self.route_select_var.set(name)
        self._load_route_names()
        self.route_validation_var.set("校验通过并已保存；底盘仍由严格轨道规划器自动选路")
        self._log(f"本机串联路线已保存：{name}，轨道数={len(route.tracks)}")

    def _delete_route(self) -> None:
        name = self.route_select_var.get() or self.route_name_var.get().strip()
        if not name:
            return
        if not messagebox.askyesno("删除路线", f"确定删除本机路线「{name}」？", parent=self):
            return
        self.store.delete_route(self._robot_key(), name)
        self._new_route()
        self._load_route_names()

    def _add_track_to_route(self) -> None:
        track = self.catalog.track_by_id(self.selected_track_id) if self.selected_track_id is not None else None
        if track is None:
            messagebox.showwarning("无法添加", "请先在左侧选择轨道。", parent=self)
            return
        reverse = self.route_direction_var.get() == "反向"
        aliases = self.store.aliases(self._robot_key())
        self.route_items.append(
            RouteTrackRef(
                track_id=track.track_id,
                reverse=reverse,
                alias=aliases.get(track.track_id, f"轨道 {track.track_id}"),
                station_start_id=track.station_start_id,
                station_end_id=track.station_end_id,
            )
        )
        self.route_validation_var.set("路线已修改，请校验")
        self._render_route()

    def _selected_route_index(self) -> int | None:
        selected = self.route_tree.selection()
        if not selected:
            return None
        try:
            return int(selected[0])
        except ValueError:
            return None

    def _move_route_item(self, offset: int) -> None:
        index = self._selected_route_index()
        if index is None:
            return
        target = index + offset
        if target < 0 or target >= len(self.route_items):
            return
        self.route_items[index], self.route_items[target] = self.route_items[target], self.route_items[index]
        self._render_route()
        self.route_tree.selection_set(str(target))
        self.route_validation_var.set("路线已修改，请校验")

    def _toggle_route_direction(self) -> None:
        index = self._selected_route_index()
        if index is None:
            return
        item = self.route_items[index]
        self.route_items[index] = RouteTrackRef(
            track_id=item.track_id,
            reverse=not item.reverse,
            alias=item.alias,
            station_start_id=item.station_start_id,
            station_end_id=item.station_end_id,
        )
        self._render_route()
        self.route_tree.selection_set(str(index))
        self.route_validation_var.set("路线已修改，请校验")

    def _remove_route_item(self) -> None:
        index = self._selected_route_index()
        if index is None:
            return
        self.route_items.pop(index)
        self._render_route()
        self.route_validation_var.set("路线已修改，请校验")

    def _validate_route(self) -> None:
        route = StoredTrackRoute(name=self.route_name_var.get().strip() or "未命名", tracks=list(self.route_items))
        issues = validate_route_topology(route, self.catalog)
        if issues:
            self.route_validation_var.set(f"校验失败：{issues[0]}")
            messagebox.showwarning("连接校验", "\n".join(issues), parent=self)
        else:
            self.route_validation_var.set("校验通过：相邻 Station ID 和执行方向一致")
            messagebox.showinfo("连接校验", "路线拓扑校验通过。\n这不代表底盘存在原生串联路线接口。", parent=self)

    def _render_route(self) -> None:
        self.route_tree.delete(*self.route_tree.get_children())
        aliases = self.store.aliases(self._robot_key())
        for index, item in enumerate(self.route_items):
            track = self.catalog.track_by_id(item.track_id)
            start_id = track.station_start_id if track else item.station_start_id
            end_id = track.station_end_id if track else item.station_end_id
            from_id, to_id = (end_id, start_id) if item.reverse else (start_id, end_id)
            self.route_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    index + 1,
                    aliases.get(item.track_id, item.alias or f"轨道 {item.track_id}"),
                    item.track_id,
                    "反向" if item.reverse else "正向",
                    from_id or "缺失",
                    to_id or "缺失",
                ),
            )

    def _run_async(self, work: Callable[[], object], done: Callable[[object], None], action: str) -> None:
        if self.busy:
            messagebox.showinfo("请稍候", "已有轨道操作正在执行。", parent=self)
            return
        self.busy = True
        self.status_var.set(f"正在{action}...")
        self._log(f"开始{action}")

        def runner() -> None:
            try:
                result = work()
            except Exception as exc:
                self.after(0, lambda error=exc: self._operation_failed(action, error))
            else:
                self.after(0, lambda value=result: self._operation_done(done, value))

        threading.Thread(target=runner, daemon=True).start()

    def _operation_done(self, done: Callable[[object], None], result: object) -> None:
        self.busy = False
        done(result)

    def _operation_failed(self, action: str, exc: Exception) -> None:
        self.busy = False
        self.connection_var.set("未连接" if getattr(exc, "status", None) is None else self.connection_var.get())
        method = getattr(exc, "method", "")
        url = getattr(exc, "url", "")
        status = getattr(exc, "status", None)
        body = getattr(exc, "body", "")
        detail = " | ".join(str(item) for item in (method, url, f"HTTP {status}" if status else "", body) if item)
        message = f"{action}失败：{exc}" + (f" | {detail}" if detail else "")
        self.status_var.set(message)
        self._log(message)
        messagebox.showerror(f"{action}失败", str(exc), parent=self)

    def _log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        self.shared_log(f"[VirtualTrack] {message}")
