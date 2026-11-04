"""Tkinter panel for Poseidon virtual-wall management."""

from __future__ import annotations

import math
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, simpledialog, ttk
from typing import Any, Callable

from demo_mode import get_action_status
from virtual_wall import (
    POI_DRIFT_TOLERANCE_M,
    VirtualWall,
    VirtualWallCatalog,
    VirtualWallError,
    VirtualWallLocalStore,
    VirtualWallService,
    WallDraft,
    WallLocalRecord,
    WallPoint,
    endpoint_from_angle,
    wall_store_key,
)


INPUT_MODE_COORDINATES = "起点+终点坐标"
INPUT_MODE_POIS = "POI快速选点"
INPUT_MODE_POLAR = "起点+角度+长度"
INPUT_MODES = (INPUT_MODE_COORDINATES, INPUT_MODE_POIS, INPUT_MODE_POLAR)


class VirtualWallPanel(ttk.Frame):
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
        edit_guard: Callable[[], str],
    ) -> None:
        super().__init__(parent)
        self.host_var = host_var
        self.port_var = port_var
        self.connection_var = connection_var
        self.client_factory = client_factory
        self.shared_log = shared_log
        self.save_map_callback = save_map
        self.edit_guard = edit_guard
        self.store = VirtualWallLocalStore()
        self.catalog = VirtualWallCatalog(walls=())
        self.selected_wall_id: int | None = None
        self.selected_baseline: VirtualWall | None = None
        self.pois: list[Any] = []
        self.poi_by_label: dict[str, Any] = {}
        self.poi_by_id: dict[str, Any] = {}
        self.busy = False
        self.map_dirty = False
        self.dirty_wall_ids: set[int] = set()

        self.endpoint_var = tk.StringVar()
        self.status_var = tk.StringVar(value="请连接机器人并刷新虚拟墙")
        self.map_state_var = tk.StringVar(value="地图状态：已同步")
        self.search_var = tk.StringVar()
        self.wall_id_var = tk.StringVar(value="自动生成")
        self.alias_var = tk.StringVar()
        self.input_mode_var = tk.StringVar(value=INPUT_MODE_COORDINATES)
        self.start_poi_var = tk.StringVar()
        self.end_poi_var = tk.StringVar()
        self.start_x_var = tk.StringVar(value="0.0")
        self.start_y_var = tk.StringVar(value="0.0")
        self.end_x_var = tk.StringVar(value="1.0")
        self.end_y_var = tk.StringVar(value="0.0")
        self.angle_degrees_var = tk.StringVar(value="0.0")
        self.length_var = tk.StringVar(value="1.0")
        self.geometry_var = tk.StringVar(value="长度 1.000m，地图绝对角 0.00° / 0.000rad")

        self._build_ui()
        self.search_var.trace_add("write", lambda *_args: self._render_wall_list())
        self.input_mode_var.trace_add("write", lambda *_args: self._update_input_mode())
        for variable in (self.start_x_var, self.start_y_var, self.end_x_var, self.end_y_var):
            variable.trace_add("write", lambda *_args: self._update_geometry_summary())
        self.host_var.trace_add("write", lambda *_args: self._network_changed())
        self.port_var.trace_add("write", lambda *_args: self._network_changed())
        self._update_endpoint_text()
        self._update_input_mode()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        top = ttk.LabelFrame(self, text="机器人与虚拟墙操作")
        top.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        top.columnconfigure(8, weight=1)
        ttk.Label(top, text="当前机器人").grid(row=0, column=0, padx=(8, 3), pady=5)
        ttk.Label(top, textvariable=self.endpoint_var, width=23).grid(row=0, column=1, sticky="w", padx=3, pady=5)
        ttk.Label(top, textvariable=self.connection_var, width=10).grid(row=0, column=2, sticky="w", padx=(3, 8), pady=5)
        ttk.Button(top, text="刷新虚拟墙", command=self.refresh_walls).grid(row=0, column=3, padx=4, pady=5)
        ttk.Button(top, text="新建虚拟墙", command=self.new_wall).grid(row=0, column=4, padx=4, pady=5)
        ttk.Button(top, text="保存地图", command=self._save_map).grid(row=0, column=5, padx=4, pady=5)
        ttk.Button(top, text="清空全部", command=self.clear_all_walls).grid(row=0, column=6, padx=4, pady=5)
        ttk.Label(top, textvariable=self.map_state_var, width=22).grid(row=0, column=7, padx=(8, 4), pady=5)
        ttk.Label(top, textvariable=self.status_var).grid(row=0, column=8, sticky="w", padx=6, pady=5)

        vertical = ttk.PanedWindow(self, orient=tk.VERTICAL)
        vertical.grid(row=1, column=0, sticky="nsew", padx=10, pady=(4, 10))
        upper = ttk.PanedWindow(vertical, orient=tk.HORIZONTAL)

        list_frame = ttk.LabelFrame(upper, text="虚拟墙列表")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(1, weight=1)
        search = ttk.Frame(list_frame)
        search.grid(row=0, column=0, sticky="ew", padx=6, pady=6)
        search.columnconfigure(1, weight=1)
        ttk.Label(search, text="搜索").grid(row=0, column=0, padx=(0, 4))
        ttk.Entry(search, textvariable=self.search_var).grid(row=0, column=1, sticky="ew")
        columns = ("alias", "id", "start", "end", "length", "state")
        self.wall_tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=13)
        for name, title in (
            ("alias", "名称"),
            ("id", "ID"),
            ("start", "起点"),
            ("end", "终点"),
            ("length", "长度"),
            ("state", "状态"),
        ):
            self.wall_tree.heading(name, text=title)
        self.wall_tree.column("alias", width=120, stretch=True)
        self.wall_tree.column("id", width=48, anchor="center", stretch=False)
        self.wall_tree.column("start", width=112, anchor="e", stretch=False)
        self.wall_tree.column("end", width=112, anchor="e", stretch=False)
        self.wall_tree.column("length", width=68, anchor="e", stretch=False)
        self.wall_tree.column("state", width=92, anchor="center", stretch=False)
        self.wall_tree.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 6))
        self.wall_tree.bind("<<TreeviewSelect>>", self._on_wall_selected)

        editor = self._build_editor(upper)
        upper.add(list_frame, weight=3)
        upper.add(editor, weight=2)

        log_frame = ttk.LabelFrame(vertical, text="虚拟墙操作日志")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = scrolledtext.ScrolledText(log_frame, height=7, state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        vertical.add(upper, weight=4)
        vertical.add(log_frame, weight=1)

    def _build_editor(self, parent: tk.Misc) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(parent, text="虚拟墙参数编辑")
        frame.columnconfigure(1, weight=1)
        frame.columnconfigure(3, weight=1)

        ttk.Label(frame, text="本机名称").grid(row=0, column=0, sticky="e", padx=(8, 3), pady=5)
        ttk.Entry(frame, textvariable=self.alias_var).grid(row=0, column=1, sticky="ew", padx=3, pady=5)
        ttk.Label(frame, text="虚拟墙ID").grid(row=0, column=2, sticky="e", padx=(8, 3), pady=5)
        ttk.Entry(frame, textvariable=self.wall_id_var, state="readonly", width=12).grid(
            row=0, column=3, sticky="ew", padx=(3, 8), pady=5
        )

        ttk.Label(frame, text="输入方式").grid(row=1, column=0, sticky="e", padx=(8, 3), pady=5)
        ttk.Combobox(
            frame,
            textvariable=self.input_mode_var,
            values=INPUT_MODES,
            state="readonly",
        ).grid(row=1, column=1, sticky="ew", padx=3, pady=5)
        ttk.Label(frame, text="墙为无方向线段，POI yaw 不参与计算").grid(
            row=1, column=2, columnspan=2, sticky="w", padx=8, pady=5
        )

        self.poi_frame = ttk.LabelFrame(frame, text="POI 快速选点")
        self.poi_frame.grid(row=2, column=0, columnspan=4, sticky="ew", padx=8, pady=4)
        self.poi_frame.columnconfigure(1, weight=1)
        self.poi_frame.columnconfigure(3, weight=1)
        ttk.Label(self.poi_frame, text="起点POI").grid(row=0, column=0, sticky="e", padx=(6, 3), pady=5)
        self.start_poi_combo = ttk.Combobox(
            self.poi_frame, textvariable=self.start_poi_var, state="readonly", width=26
        )
        self.start_poi_combo.grid(row=0, column=1, sticky="ew", padx=3, pady=5)
        self.start_poi_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_poi("start"))
        ttk.Label(self.poi_frame, text="终点POI").grid(row=0, column=2, sticky="e", padx=(8, 3), pady=5)
        self.end_poi_combo = ttk.Combobox(
            self.poi_frame, textvariable=self.end_poi_var, state="readonly", width=26
        )
        self.end_poi_combo.grid(row=0, column=3, sticky="ew", padx=(3, 6), pady=5)
        self.end_poi_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_poi("end"))

        coordinates = ttk.LabelFrame(frame, text="地图坐标（单位：m）")
        coordinates.grid(row=3, column=0, columnspan=4, sticky="ew", padx=8, pady=4)
        for column in range(8):
            coordinates.columnconfigure(column, weight=1 if column in (1, 3, 5, 7) else 0)
        for column, (label, variable) in enumerate(
            (
                ("起点 X", self.start_x_var),
                ("Y", self.start_y_var),
                ("终点 X", self.end_x_var),
                ("Y", self.end_y_var),
            )
        ):
            base = column * 2
            ttk.Label(coordinates, text=label).grid(row=0, column=base, sticky="e", padx=(6, 3), pady=5)
            ttk.Entry(coordinates, textvariable=variable, width=11).grid(
                row=0, column=base + 1, sticky="ew", padx=(3, 6), pady=5
            )
        ttk.Button(coordinates, text="当前位置设为起点", command=self.use_current_pose_as_start).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 5)
        )
        ttk.Label(coordinates, textvariable=self.geometry_var).grid(
            row=1, column=2, columnspan=6, sticky="w", padx=6, pady=(0, 5)
        )

        self.polar_frame = ttk.LabelFrame(frame, text="按地图绝对角与长度计算终点")
        self.polar_frame.grid(row=4, column=0, columnspan=4, sticky="ew", padx=8, pady=4)
        ttk.Label(self.polar_frame, text="角度(°)").pack(side="left", padx=(6, 3), pady=5)
        ttk.Entry(self.polar_frame, textvariable=self.angle_degrees_var, width=12).pack(side="left", padx=3, pady=5)
        ttk.Label(self.polar_frame, text="长度(m)").pack(side="left", padx=(10, 3), pady=5)
        ttk.Entry(self.polar_frame, textvariable=self.length_var, width=12).pack(side="left", padx=3, pady=5)
        ttk.Button(self.polar_frame, text="计算终点", command=self.calculate_endpoint).pack(
            side="left", padx=8, pady=5
        )

        warning = ttk.LabelFrame(frame, text="作用与安全提示")
        warning.grid(row=5, column=0, columnspan=4, sticky="ew", padx=8, pady=4)
        ttk.Label(
            warning,
            text="虚拟墙写入后可能立即改变规划和代价地图；运动任务执行中禁止增删改。修改墙后仍需保存地图。",
            wraplength=570,
            justify="left",
        ).pack(fill="x", padx=7, pady=6)

        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, columnspan=4, sticky="ew", padx=8, pady=(5, 8))
        ttk.Button(buttons, text="保存虚拟墙", command=self.save_wall).pack(side="left")
        ttk.Button(buttons, text="取消修改", command=self._reload_selected).pack(side="left", padx=6)
        ttk.Button(buttons, text="删除虚拟墙", command=self.delete_wall).pack(side="left")
        return frame

    def _robot_key(self) -> str:
        return wall_store_key(self.host_var.get(), self.port_var.get())

    def _network_changed(self) -> None:
        self._update_endpoint_text()
        self.catalog = VirtualWallCatalog(walls=())
        self.selected_wall_id = None
        self.selected_baseline = None
        self.map_dirty = False
        self.dirty_wall_ids.clear()
        self.set_pois([])
        self.connection_var.set("未检测")
        self.status_var.set("机器人地址已变化，请重新刷新虚拟墙")
        self.map_state_var.set("地图状态：待刷新")
        self._render_wall_list()

    def _update_endpoint_text(self) -> None:
        self.endpoint_var.set(f"{self.host_var.get().strip()}:{self.port_var.get().strip()}")

    def set_pois(self, pois: list[Any]) -> None:
        start_selection = self.start_poi_var.get()
        end_selection = self.end_poi_var.get()
        self.pois = list(pois)
        self.poi_by_label = {}
        self.poi_by_id = {}
        labels: list[str] = []
        for index, poi in enumerate(self.pois, start=1):
            pose = getattr(poi, "pose", None)
            if pose is None:
                continue
            poi_id = str(getattr(poi, "id", "") or "")
            name = str(getattr(poi, "name", "") or f"POI {index}")
            label = f"{index}. {name} | x={float(pose.x):.3f} y={float(pose.y):.3f} | {poi_id[:8] or '-'}"
            labels.append(label)
            self.poi_by_label[label] = poi
            if poi_id:
                self.poi_by_id[poi_id] = poi
        if hasattr(self, "start_poi_combo"):
            self.start_poi_combo.configure(values=labels)
            self.end_poi_combo.configure(values=labels)
        self.start_poi_var.set(start_selection if start_selection in self.poi_by_label else "")
        self.end_poi_var.set(end_selection if end_selection in self.poi_by_label else "")
        self._render_wall_list()

    def refresh_walls(self) -> None:
        def work() -> object:
            client = self.client_factory()
            catalog = VirtualWallService(client).refresh()
            try:
                pois = client.get_pois()
            except Exception as exc:
                return catalog, None, str(exc)
            return catalog, pois, ""

        def done(result: object) -> None:
            catalog, pois, poi_error = result  # type: ignore[misc]
            assert isinstance(catalog, VirtualWallCatalog)
            self.catalog = catalog
            if isinstance(pois, list):
                self.set_pois(pois)
            self.connection_var.set("已连接")
            self.status_var.set(f"虚拟墙 {len(catalog.walls)} 条，POI {len(self.pois)} 个")
            self._render_wall_list()
            self._log(f"刷新完成：虚拟墙={len(catalog.walls)} POI={len(self.pois)}")
            if poi_error:
                self._log(f"POI 刷新失败，已保留虚拟墙数据：{poi_error}")

        self._run_async(work, done, "刷新虚拟墙")

    def new_wall(self) -> None:
        self.selected_wall_id = None
        self.selected_baseline = None
        self.wall_id_var.set("自动生成")
        self.alias_var.set("")
        self.input_mode_var.set(INPUT_MODE_COORDINATES)
        self.start_poi_var.set("")
        self.end_poi_var.set("")
        self.start_x_var.set("0.0")
        self.start_y_var.set("0.0")
        self.end_x_var.set("1.0")
        self.end_y_var.set("0.0")
        self.angle_degrees_var.set("0.0")
        self.length_var.set("1.0")
        self.wall_tree.selection_remove(self.wall_tree.selection())
        self.status_var.set("正在新建虚拟墙，ID 将由底盘生成")

    def save_wall(self) -> None:
        reason = self.edit_guard()
        if reason:
            messagebox.showwarning("当前不可编辑地图", reason, parent=self)
            return
        try:
            draft = self._read_draft()
        except (ValueError, VirtualWallError) as exc:
            messagebox.showwarning("参数无效", str(exc), parent=self)
            return
        records = self.store.records(self._robot_key())
        duplicate = next(
            (
                wall_id
                for wall_id, record in records.items()
                if record.alias.casefold() == draft.alias.casefold() and wall_id != self.selected_wall_id
            ),
            None,
        )
        if duplicate is not None:
            messagebox.showwarning("名称重复", f"本机已有同名虚拟墙，ID={duplicate}", parent=self)
            return
        existing = self.selected_baseline

        def work() -> object:
            client = self.client_factory()
            self._assert_robot_idle(client)
            service = VirtualWallService(client)
            return service.update_wall(existing, draft) if existing is not None else service.create_wall(draft)

        def done(result: object) -> None:
            wall, catalog = result  # type: ignore[misc]
            assert isinstance(wall, VirtualWall) and isinstance(catalog, VirtualWallCatalog)
            self.store.set_record(
                self._robot_key(),
                wall.wall_id,
                WallLocalRecord(draft.alias, draft.start_poi_id, draft.end_poi_id),
            )
            self.catalog = catalog
            self.selected_wall_id = wall.wall_id
            self.selected_baseline = wall
            self.map_dirty = True
            self.dirty_wall_ids.add(wall.wall_id)
            self.map_state_var.set("地图状态：未保存地图")
            self._render_wall_list()
            if self.wall_tree.exists(str(wall.wall_id)):
                self.wall_tree.selection_set(str(wall.wall_id))
                self.wall_tree.see(str(wall.wall_id))
            self._load_wall(wall)
            self.status_var.set(f"虚拟墙保存成功，ID={wall.wall_id}；请保存地图")
            self._log(f"虚拟墙保存成功：{draft.alias} ID={wall.wall_id}；请保存地图")
            messagebox.showinfo(
                "保存成功",
                f"虚拟墙已写入底盘，真实 ID={wall.wall_id}。\n当前运行时已生效，请继续保存地图。",
                parent=self,
            )

        self._run_async(work, done, "保存虚拟墙")

    def delete_wall(self) -> None:
        reason = self.edit_guard()
        if reason:
            messagebox.showwarning("当前不可编辑地图", reason, parent=self)
            return
        wall = self.selected_baseline
        if wall is None:
            messagebox.showwarning("无法删除", "请先选择底盘中的虚拟墙。", parent=self)
            return
        alias = self.store.records(self._robot_key()).get(wall.wall_id, WallLocalRecord("")).alias
        label = alias or f"虚拟墙 {wall.wall_id}"
        if not messagebox.askyesno(
            "删除虚拟墙",
            f"确定删除「{label}」(ID={wall.wall_id})？\n删除后可能立即改变机器人规划范围。",
            parent=self,
        ):
            return

        def work() -> object:
            client = self.client_factory()
            self._assert_robot_idle(client)
            return VirtualWallService(client).delete_wall(wall)

        def done(result: object) -> None:
            assert isinstance(result, VirtualWallCatalog)
            self.store.remove_record(self._robot_key(), wall.wall_id)
            self.catalog = result
            self.map_dirty = True
            self.dirty_wall_ids.discard(wall.wall_id)
            self.map_state_var.set("地图状态：未保存地图")
            self.new_wall()
            self._render_wall_list()
            self.status_var.set(f"虚拟墙 ID={wall.wall_id} 已删除；请保存地图")
            self._log(f"虚拟墙删除成功：ID={wall.wall_id}；请保存地图")

        self._run_async(work, done, "删除虚拟墙")

    def clear_all_walls(self) -> None:
        reason = self.edit_guard()
        if reason:
            messagebox.showwarning("当前不可编辑地图", reason, parent=self)
            return
        if not self.catalog.walls:
            messagebox.showinfo("无需清空", "当前没有虚拟墙。", parent=self)
            return
        confirmation = simpledialog.askstring(
            "清空全部虚拟墙",
            f"该操作会删除当前楼层的 {len(self.catalog.walls)} 条虚拟墙。\n请输入“清空全部”确认：",
            parent=self,
        )
        if confirmation != "清空全部":
            self.status_var.set("已取消清空虚拟墙")
            return

        def work() -> object:
            client = self.client_factory()
            self._assert_robot_idle(client)
            return VirtualWallService(client).clear_walls()

        def done(result: object) -> None:
            assert isinstance(result, VirtualWallCatalog)
            self.store.clear_records(self._robot_key())
            self.catalog = result
            self.map_dirty = True
            self.dirty_wall_ids.clear()
            self.map_state_var.set("地图状态：未保存地图")
            self.new_wall()
            self._render_wall_list()
            self.status_var.set("全部虚拟墙已清空；请保存地图")
            self._log("当前楼层全部虚拟墙已清空；请保存地图")

        self._run_async(work, done, "清空虚拟墙")

    def _read_draft(self) -> WallDraft:
        draft = WallDraft(
            alias=self.alias_var.get().strip(),
            start=WallPoint(float(self.start_x_var.get()), float(self.start_y_var.get())),
            end=WallPoint(float(self.end_x_var.get()), float(self.end_y_var.get())),
            start_poi_id=self._selected_poi_id(self.start_poi_var.get()),
            end_poi_id=self._selected_poi_id(self.end_poi_var.get()),
        )
        draft.validate()
        return draft

    def _selected_poi_id(self, label: str) -> str:
        poi = self.poi_by_label.get(label)
        return str(getattr(poi, "id", "") or "") if poi is not None else ""

    def _apply_poi(self, endpoint: str) -> None:
        selection = self.start_poi_var.get() if endpoint == "start" else self.end_poi_var.get()
        poi = self.poi_by_label.get(selection)
        if poi is None:
            return
        if endpoint == "start":
            self.start_x_var.set(f"{float(poi.pose.x):.6f}")
            self.start_y_var.set(f"{float(poi.pose.y):.6f}")
            endpoint_name = "起点"
        else:
            self.end_x_var.set(f"{float(poi.pose.x):.6f}")
            self.end_y_var.set(f"{float(poi.pose.y):.6f}")
            endpoint_name = "终点"
        self.status_var.set(f"已将 POI「{poi.name}」填入虚拟墙{endpoint_name}")
        self._log(f"POI 填入{endpoint_name}：{poi.name} x={poi.pose.x:.3f} y={poi.pose.y:.3f}")

    def use_current_pose_as_start(self) -> None:
        def done(result: object) -> None:
            pose = result
            self.start_x_var.set(f"{float(pose.x):.6f}")
            self.start_y_var.set(f"{float(pose.y):.6f}")
            self.start_poi_var.set("")
            self.status_var.set(f"已使用当前位置作为起点 x={pose.x:.3f} y={pose.y:.3f}")
            self._log(f"当前位置填入起点：x={pose.x:.3f} y={pose.y:.3f}")

        self._run_async(lambda: self.client_factory().get_pose(), done, "读取当前位置")

    def calculate_endpoint(self) -> None:
        try:
            start = WallPoint(float(self.start_x_var.get()), float(self.start_y_var.get()))
            angle = float(self.angle_degrees_var.get())
            length = float(self.length_var.get())
            end = endpoint_from_angle(start, angle, length)
        except (ValueError, VirtualWallError) as exc:
            messagebox.showwarning("无法计算终点", str(exc), parent=self)
            return
        self.end_x_var.set(f"{end.x:.6f}")
        self.end_y_var.set(f"{end.y:.6f}")
        self.end_poi_var.set("")
        self.status_var.set(f"已按 {angle:.2f}°、{length:.3f}m 计算终点")

    def _update_geometry_summary(self) -> None:
        try:
            start_x = float(self.start_x_var.get())
            start_y = float(self.start_y_var.get())
            end_x = float(self.end_x_var.get())
            end_y = float(self.end_y_var.get())
        except ValueError:
            self.geometry_var.set("长度/角度：坐标未完整")
            return
        length = math.hypot(end_x - start_x, end_y - start_y)
        angle = math.atan2(end_y - start_y, end_x - start_x)
        self.geometry_var.set(f"长度 {length:.3f}m，地图绝对角 {math.degrees(angle):.2f}° / {angle:.3f}rad")

    def _update_input_mode(self) -> None:
        mode = self.input_mode_var.get()
        if mode == INPUT_MODE_POIS:
            self.poi_frame.grid()
            self.polar_frame.grid_remove()
        elif mode == INPUT_MODE_POLAR:
            self.poi_frame.grid_remove()
            self.polar_frame.grid()
        else:
            self.poi_frame.grid_remove()
            self.polar_frame.grid_remove()

    def _render_wall_list(self) -> None:
        if not hasattr(self, "wall_tree"):
            return
        selected = self.selected_wall_id
        records = self.store.records(self._robot_key())
        needle = self.search_var.get().strip().casefold()
        self.wall_tree.delete(*self.wall_tree.get_children())
        for wall in sorted(self.catalog.walls, key=lambda item: item.wall_id):
            record = records.get(wall.wall_id, WallLocalRecord(""))
            alias = record.alias or f"虚拟墙 {wall.wall_id}"
            state = self._wall_state(wall, record)
            haystack = f"{alias} {wall.wall_id} {state}".casefold()
            if needle and needle not in haystack:
                continue
            self.wall_tree.insert(
                "",
                "end",
                iid=str(wall.wall_id),
                values=(
                    alias,
                    wall.wall_id,
                    f"{wall.start.x:.3f}, {wall.start.y:.3f}",
                    f"{wall.end.x:.3f}, {wall.end.y:.3f}",
                    f"{wall.length:.3f}m",
                    state,
                ),
            )
        if selected is not None and self.wall_tree.exists(str(selected)):
            self.wall_tree.selection_set(str(selected))

    def _wall_state(self, wall: VirtualWall, record: WallLocalRecord) -> str:
        if wall.wall_id in self.dirty_wall_ids:
            return "未保存地图"
        for poi_id, point in ((record.start_poi_id, wall.start), (record.end_poi_id, wall.end)):
            if not poi_id:
                continue
            poi = self.poi_by_id.get(poi_id)
            if poi is None:
                return "源POI缺失"
            if math.hypot(float(poi.pose.x) - point.x, float(poi.pose.y) - point.y) > POI_DRIFT_TOLERANCE_M:
                return "源POI已变化"
        return "已同步"

    def _on_wall_selected(self, _event: object = None) -> None:
        selected = self.wall_tree.selection()
        if not selected:
            return
        try:
            wall_id = int(selected[0])
        except ValueError:
            return
        wall = self.catalog.wall_by_id(wall_id)
        if wall is not None:
            self.selected_wall_id = wall_id
            self.selected_baseline = wall
            self._load_wall(wall)

    def _load_wall(self, wall: VirtualWall) -> None:
        record = self.store.records(self._robot_key()).get(wall.wall_id, WallLocalRecord(""))
        self.wall_id_var.set(str(wall.wall_id))
        self.alias_var.set(record.alias or f"虚拟墙 {wall.wall_id}")
        self.start_x_var.set(f"{wall.start.x:.6f}")
        self.start_y_var.set(f"{wall.start.y:.6f}")
        self.end_x_var.set(f"{wall.end.x:.6f}")
        self.end_y_var.set(f"{wall.end.y:.6f}")
        self.angle_degrees_var.set(f"{math.degrees(wall.angle_rad):.6f}")
        self.length_var.set(f"{wall.length:.6f}")
        self.start_poi_var.set(self._poi_label_for_id(record.start_poi_id))
        self.end_poi_var.set(self._poi_label_for_id(record.end_poi_id))
        self.input_mode_var.set(INPUT_MODE_POIS if record.start_poi_id or record.end_poi_id else INPUT_MODE_COORDINATES)
        self.status_var.set(f"已选择虚拟墙 ID={wall.wall_id}")

    def _poi_label_for_id(self, poi_id: str) -> str:
        if not poi_id:
            return ""
        for label, poi in self.poi_by_label.items():
            if str(getattr(poi, "id", "") or "") == poi_id:
                return label
        return ""

    def _reload_selected(self) -> None:
        wall = self.catalog.wall_by_id(self.selected_wall_id)
        if wall is None:
            self.new_wall()
        else:
            self.selected_baseline = wall
            self._load_wall(wall)

    def _assert_robot_idle(self, client: Any) -> None:
        action = client.get_current_action()
        if action is not None and get_action_status(action) != 4:
            raise VirtualWallError("机器人当前仍有运动任务，禁止修改虚拟墙，请先停止任务")

    def _save_map(self) -> None:
        self.status_var.set("正在执行地图同步...")
        self.save_map_callback()

    def mark_map_saved(self) -> None:
        self.map_dirty = False
        self.dirty_wall_ids.clear()
        self.map_state_var.set("地图状态：已同步")
        self.status_var.set("虚拟墙地图已保存")
        self._render_wall_list()
        self._log("地图同步完成，虚拟墙已持久化")

    def _run_async(self, work: Callable[[], object], done: Callable[[object], None], action: str) -> None:
        if self.busy:
            messagebox.showinfo("请稍候", "已有虚拟墙操作正在执行。", parent=self)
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
        if getattr(exc, "status", None) is None and not isinstance(exc, VirtualWallError):
            self.connection_var.set("未连接")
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
        self.shared_log(f"[VirtualWall] {message}")
