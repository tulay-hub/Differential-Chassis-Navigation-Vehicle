"""Virtual-wall models, validation, remote CRUD, and local metadata storage."""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


WALL_MIN_LENGTH_M = 0.05
WALL_MATCH_TOLERANCE_M = 0.001
POI_DRIFT_TOLERANCE_M = 0.01


class VirtualWallError(RuntimeError):
    pass


class WallAssociationError(VirtualWallError):
    pass


class WallConflictError(VirtualWallError):
    pass


@dataclass(frozen=True)
class WallPoint:
    x: float
    y: float


@dataclass(frozen=True)
class VirtualWall:
    wall_id: int
    start: WallPoint
    end: WallPoint

    @property
    def length(self) -> float:
        return math.hypot(self.end.x - self.start.x, self.end.y - self.start.y)

    @property
    def angle_rad(self) -> float:
        return math.atan2(self.end.y - self.start.y, self.end.x - self.start.x)


@dataclass(frozen=True)
class WallDraft:
    alias: str
    start: WallPoint
    end: WallPoint
    start_poi_id: str = ""
    end_poi_id: str = ""

    def validate(self) -> None:
        if not self.alias.strip():
            raise VirtualWallError("虚拟墙名称不能为空")
        values = (self.start.x, self.start.y, self.end.x, self.end.y)
        if not all(math.isfinite(value) for value in values):
            raise VirtualWallError("虚拟墙起终点坐标必须是有限数字")
        length = math.hypot(self.end.x - self.start.x, self.end.y - self.start.y)
        if length < WALL_MIN_LENGTH_M:
            raise VirtualWallError(f"虚拟墙长度不能小于 {WALL_MIN_LENGTH_M:.2f}m")


@dataclass(frozen=True)
class WallLocalRecord:
    alias: str
    start_poi_id: str = ""
    end_poi_id: str = ""


@dataclass(frozen=True)
class VirtualWallCatalog:
    walls: tuple[VirtualWall, ...]

    def wall_by_id(self, wall_id: int | None) -> VirtualWall | None:
        if wall_id is None:
            return None
        return next((wall for wall in self.walls if wall.wall_id == wall_id), None)


def parse_virtual_wall(value: Any) -> VirtualWall | None:
    if not isinstance(value, dict):
        return None
    start = value.get("start")
    end = value.get("end")
    if not isinstance(start, dict) or not isinstance(end, dict):
        return None
    try:
        wall_id = int(value["id"])
        wall = VirtualWall(
            wall_id=wall_id,
            start=WallPoint(float(start["x"]), float(start["y"])),
            end=WallPoint(float(end["x"]), float(end["y"])),
        )
    except (KeyError, TypeError, ValueError):
        return None
    if wall_id <= 0 or not all(
        math.isfinite(number)
        for number in (wall.start.x, wall.start.y, wall.end.x, wall.end.y)
    ):
        return None
    return wall


def build_wall_payload(draft: WallDraft, *, wall_id: int | None = None) -> dict[str, Any]:
    draft.validate()
    payload: dict[str, Any] = {
        "start": {"x": draft.start.x, "y": draft.start.y},
        "end": {"x": draft.end.x, "y": draft.end.y},
    }
    if wall_id is not None:
        if wall_id <= 0:
            raise VirtualWallError("虚拟墙 ID 必须大于 0")
        payload["id"] = wall_id
    return payload


def endpoint_from_angle(start: WallPoint, angle_degrees: float, length: float) -> WallPoint:
    if not all(math.isfinite(value) for value in (start.x, start.y, angle_degrees, length)):
        raise VirtualWallError("起点、角度和长度必须是有限数字")
    if length < WALL_MIN_LENGTH_M:
        raise VirtualWallError(f"虚拟墙长度不能小于 {WALL_MIN_LENGTH_M:.2f}m")
    angle = math.radians(angle_degrees)
    return WallPoint(start.x + length * math.cos(angle), start.y + length * math.sin(angle))


def walls_match(first: VirtualWall, second: VirtualWall, tolerance: float = WALL_MATCH_TOLERANCE_M) -> bool:
    return bool(
        _point_distance(first.start, second.start) <= tolerance
        and _point_distance(first.end, second.end) <= tolerance
    )


class VirtualWallService:
    def __init__(self, client: Any, *, match_tolerance_m: float = WALL_MATCH_TOLERANCE_M) -> None:
        self.client = client
        self.match_tolerance_m = match_tolerance_m

    def refresh(self) -> VirtualWallCatalog:
        walls = tuple(filter(None, (parse_virtual_wall(item) for item in self.client.get_virtual_walls())))
        return VirtualWallCatalog(walls=walls)

    def create_wall(self, draft: WallDraft) -> tuple[VirtualWall, VirtualWallCatalog]:
        draft.validate()
        before = self.refresh()
        payload = build_wall_payload(draft)
        try:
            result = self.client.create_virtual_walls([payload])
            if result is False:
                raise VirtualWallError("底盘返回虚拟墙创建失败")
        except Exception:
            reconciled = self._find_created_wall(before, self.refresh(), payload)
            if reconciled is None:
                raise
            return reconciled, self.refresh()

        after = self.refresh()
        created = self._find_created_wall(before, after, payload)
        if created is None:
            raise WallAssociationError("虚拟墙已提交，但无法唯一关联底盘生成的 ID，请刷新后人工核对")
        return created, after

    def update_wall(
        self,
        existing: VirtualWall,
        draft: WallDraft,
    ) -> tuple[VirtualWall, VirtualWallCatalog]:
        draft.validate()
        current_catalog = self.refresh()
        current = current_catalog.wall_by_id(existing.wall_id)
        if current is None:
            raise WallConflictError(f"虚拟墙 ID={existing.wall_id} 已不存在，请刷新")
        if not walls_match(current, existing, self.match_tolerance_m):
            raise WallConflictError(f"虚拟墙 ID={existing.wall_id} 已被外部修改，请刷新后再编辑")

        payload = build_wall_payload(draft, wall_id=existing.wall_id)
        try:
            result = self.client.update_virtual_walls([payload])
            if result is False:
                raise VirtualWallError(f"底盘返回虚拟墙 ID={existing.wall_id} 修改失败")
        except Exception:
            reconciled = self.refresh().wall_by_id(existing.wall_id)
            if reconciled is None or not _wall_matches_payload(reconciled, payload, self.match_tolerance_m):
                raise
            return reconciled, self.refresh()

        final_catalog = self.refresh()
        updated = final_catalog.wall_by_id(existing.wall_id)
        if updated is None or not _wall_matches_payload(updated, payload, self.match_tolerance_m):
            raise VirtualWallError(f"虚拟墙 ID={existing.wall_id} 修改后回读不一致")
        return updated, final_catalog

    def delete_wall(self, existing: VirtualWall) -> VirtualWallCatalog:
        current = self.refresh().wall_by_id(existing.wall_id)
        if current is None:
            raise WallConflictError(f"虚拟墙 ID={existing.wall_id} 已不存在，请刷新")
        if not walls_match(current, existing, self.match_tolerance_m):
            raise WallConflictError(f"虚拟墙 ID={existing.wall_id} 已被外部修改，请刷新后再删除")
        result = self.client.delete_virtual_wall(existing.wall_id)
        if result is False:
            raise VirtualWallError(f"底盘返回虚拟墙 ID={existing.wall_id} 删除失败")
        catalog = self.refresh()
        if catalog.wall_by_id(existing.wall_id) is not None:
            raise VirtualWallError(f"虚拟墙 ID={existing.wall_id} 删除后仍可查询到")
        return catalog

    def clear_walls(self) -> VirtualWallCatalog:
        result = self.client.clear_virtual_walls()
        if result is False:
            raise VirtualWallError("底盘返回清空虚拟墙失败")
        catalog = self.refresh()
        if catalog.walls:
            raise VirtualWallError("清空后仍查询到虚拟墙")
        return catalog

    def _find_created_wall(
        self,
        before: VirtualWallCatalog,
        after: VirtualWallCatalog,
        payload: dict[str, Any],
    ) -> VirtualWall | None:
        previous_ids = {wall.wall_id for wall in before.walls}
        candidates = [
            wall
            for wall in after.walls
            if wall.wall_id not in previous_ids
            and _wall_matches_payload(wall, payload, self.match_tolerance_m)
        ]
        return candidates[0] if len(candidates) == 1 else None


class VirtualWallLocalStore:
    SCHEMA_VERSION = 1

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path is not None else default_wall_store_path()
        self.data = self._load()

    def records(self, robot_key: str) -> dict[int, WallLocalRecord]:
        result: dict[int, WallLocalRecord] = {}
        for wall_id, value in self._robot_node(robot_key).get("walls", {}).items():
            if not str(wall_id).isdigit() or not isinstance(value, dict):
                continue
            result[int(wall_id)] = WallLocalRecord(
                alias=str(value.get("alias") or ""),
                start_poi_id=str(value.get("start_poi_id") or ""),
                end_poi_id=str(value.get("end_poi_id") or ""),
            )
        return result

    def set_record(self, robot_key: str, wall_id: int, record: WallLocalRecord) -> None:
        self._robot_node(robot_key).setdefault("walls", {})[str(wall_id)] = asdict(record)
        self.save()

    def remove_record(self, robot_key: str, wall_id: int) -> None:
        self._robot_node(robot_key).setdefault("walls", {}).pop(str(wall_id), None)
        self.save()

    def clear_records(self, robot_key: str) -> None:
        self._robot_node(robot_key)["walls"] = {}
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=self.path.name, suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(self.data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(temp_name, self.path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _load(self) -> dict[str, Any]:
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                data = json.load(stream)
            if isinstance(data, dict) and data.get("schema_version") == self.SCHEMA_VERSION:
                data.setdefault("robots", {})
                return data
        except (OSError, ValueError):
            pass
        return {"schema_version": self.SCHEMA_VERSION, "robots": {}}

    def _robot_node(self, robot_key: str) -> dict[str, Any]:
        robots = self.data.setdefault("robots", {})
        node = robots.setdefault(robot_key, {"walls": {}})
        node.setdefault("walls", {})
        return node


def default_wall_store_path() -> Path:
    root = os.environ.get("APPDATA") or str(Path.home())
    return Path(root) / "Slamtec" / "PoseidonDebugTool" / "virtual_walls.json"


def wall_store_key(host: str, port: str, floor: str = "current") -> str:
    return f"{host.strip()}:{port.strip()}|{floor}"


def _wall_matches_payload(wall: VirtualWall, payload: dict[str, Any], tolerance: float) -> bool:
    parsed = parse_virtual_wall({"id": wall.wall_id, "start": payload.get("start"), "end": payload.get("end")})
    return parsed is not None and walls_match(wall, parsed, tolerance)


def _point_distance(first: WallPoint, second: WallPoint) -> float:
    return math.hypot(first.x - second.x, first.y - second.y)
