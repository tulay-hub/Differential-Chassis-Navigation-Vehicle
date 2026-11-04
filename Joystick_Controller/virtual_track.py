"""Virtual-track models, topology validation, and remote CRUD orchestration."""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable


TRACK_ENDPOINT_MATCH_TOLERANCE_M = 0.01
TRACK_MIN_LENGTH_M = 0.10
TRACK_MAX_LENGTH_M = 100.0
YAW_MODE_LABELS = {
    0: "未指定",
    1: "沿轨朝向",
    2: "保持航向",
    3: "插值到目标航向",
}
DIRECTION_LABELS = {0: "双向", 1: "仅正向", -1: "仅反向"}


class VirtualTrackError(RuntimeError):
    pass


class TrackAssociationError(VirtualTrackError):
    pass


@dataclass(frozen=True)
class Point2D:
    x: float
    y: float


@dataclass(frozen=True)
class TrackYawProfile:
    yaw_mode: int = 0
    hold_yaw: float = 0.0
    target_yaw: float = 0.0
    use_station_yaw: bool = True

    def validate(self, *, task_override: bool = False) -> None:
        allowed = (1, 2) if task_override else (0, 1, 2, 3)
        if self.yaw_mode not in allowed:
            raise VirtualTrackError(f"yaw_mode 必须是 {allowed} 之一")
        if not math.isfinite(self.hold_yaw) or not math.isfinite(self.target_yaw):
            raise VirtualTrackError("hold_yaw 和 target_yaw 必须是有限数字")

    def to_dict(self) -> dict[str, Any]:
        return {
            "yaw_mode": self.yaw_mode,
            "hold_yaw": self.hold_yaw,
            "target_yaw": self.target_yaw,
            "use_station_yaw": self.use_station_yaw,
        }


@dataclass(frozen=True)
class TrackStation:
    station_id: str
    position: Point2D
    yaw: float = 0.0


@dataclass(frozen=True)
class VirtualTrack:
    track_id: int
    start: Point2D
    end: Point2D
    direction: int = 0
    curve_type: int = 0
    control_point1: Point2D | None = None
    control_point2: Point2D | None = None
    station_start_id: str = ""
    station_end_id: str = ""
    forward_profile: TrackYawProfile = field(default_factory=TrackYawProfile)
    reverse_profile: TrackYawProfile = field(default_factory=TrackYawProfile)

    @property
    def length(self) -> float:
        return math.hypot(self.end.x - self.start.x, self.end.y - self.start.y)


@dataclass(frozen=True)
class TrackDraft:
    alias: str
    start: Point2D
    end: Point2D
    start_yaw: float = 0.0
    end_yaw: float = 0.0
    direction: int = 0
    curve_type: int = 0
    control_point1: Point2D | None = None
    control_point2: Point2D | None = None
    forward_profile: TrackYawProfile = field(default_factory=TrackYawProfile)
    reverse_profile: TrackYawProfile = field(default_factory=TrackYawProfile)

    def validate(self) -> None:
        if not self.alias.strip():
            raise VirtualTrackError("轨道名称不能为空")
        values = (
            self.start.x,
            self.start.y,
            self.end.x,
            self.end.y,
            self.start_yaw,
            self.end_yaw,
        )
        if not all(math.isfinite(value) for value in values):
            raise VirtualTrackError("轨道坐标和航向必须是有限数字")
        length = math.hypot(self.end.x - self.start.x, self.end.y - self.start.y)
        if length < TRACK_MIN_LENGTH_M or length > TRACK_MAX_LENGTH_M:
            raise VirtualTrackError(
                f"轨道直线距离必须在 {TRACK_MIN_LENGTH_M:.2f}m 到 {TRACK_MAX_LENGTH_M:.0f}m 之间"
            )
        if self.direction not in (-1, 0, 1):
            raise VirtualTrackError("轨道方向必须是 -1、0 或 1")
        if self.curve_type not in (0, 1):
            raise VirtualTrackError("curve_type 必须是 0 或 1")
        if self.curve_type == 1 and (self.control_point1 is None or self.control_point2 is None):
            raise VirtualTrackError("贝塞尔轨道必须填写两个控制点")
        self.forward_profile.validate()
        self.reverse_profile.validate()


@dataclass(frozen=True)
class RouteTrackRef:
    track_id: int
    reverse: bool = False
    alias: str = ""
    station_start_id: str = ""
    station_end_id: str = ""


@dataclass
class StoredTrackRoute:
    name: str
    tracks: list[RouteTrackRef] = field(default_factory=list)


@dataclass(frozen=True)
class TrackCatalog:
    tracks: tuple[VirtualTrack, ...]
    stations: tuple[TrackStation, ...]

    def track_by_id(self, track_id: int) -> VirtualTrack | None:
        return next((track for track in self.tracks if track.track_id == track_id), None)

    def station_by_id(self, station_id: str) -> TrackStation | None:
        return next((station for station in self.stations if station.station_id == station_id), None)


def parse_track_yaw_profile(value: Any) -> TrackYawProfile:
    data = value if isinstance(value, dict) else {}
    return TrackYawProfile(
        yaw_mode=_int_value(data.get("yaw_mode"), 0),
        hold_yaw=_float_value(data.get("hold_yaw"), 0.0),
        target_yaw=_float_value(data.get("target_yaw"), 0.0),
        use_station_yaw=_bool_value(data.get("use_station_yaw"), True),
    )


def parse_track_station(value: Any) -> TrackStation | None:
    if not isinstance(value, dict):
        return None
    station_id = str(value.get("station_id") or value.get("id") or "").strip()
    position = value.get("position")
    if not station_id or not isinstance(position, dict):
        return None
    try:
        return TrackStation(
            station_id=station_id,
            position=Point2D(float(position["x"]), float(position["y"])),
            yaw=_float_value(value.get("yaw"), 0.0),
        )
    except (KeyError, TypeError, ValueError):
        return None


def parse_virtual_track(value: Any) -> VirtualTrack | None:
    if not isinstance(value, dict):
        return None
    start = value.get("start")
    end = value.get("end")
    try:
        track_id = int(value["id"])
        if not isinstance(start, dict) or not isinstance(end, dict):
            return None
        return VirtualTrack(
            track_id=track_id,
            start=Point2D(float(start["x"]), float(start["y"])),
            end=Point2D(float(end["x"]), float(end["y"])),
            direction=_int_value(value.get("direction"), 0),
            curve_type=_int_value(value.get("curve_type"), 0),
            control_point1=_parse_point(value.get("control_point1")),
            control_point2=_parse_point(value.get("control_point2")),
            station_start_id=str(value.get("station_start_id") or ""),
            station_end_id=str(value.get("station_end_id") or ""),
            forward_profile=parse_track_yaw_profile(value.get("forward_profile")),
            reverse_profile=parse_track_yaw_profile(value.get("reverse_profile")),
        )
    except (KeyError, TypeError, ValueError):
        return None


def build_track_payload(
    draft: TrackDraft,
    station_start_id: str,
    station_end_id: str,
    *,
    track_id: int | None = None,
) -> dict[str, Any]:
    draft.validate()
    payload: dict[str, Any] = {
        "start": {"x": draft.start.x, "y": draft.start.y},
        "end": {"x": draft.end.x, "y": draft.end.y},
        "direction": draft.direction,
        "curve_type": draft.curve_type,
        "station_start_id": station_start_id,
        "station_end_id": station_end_id,
        "forward_profile": draft.forward_profile.to_dict(),
        "reverse_profile": draft.reverse_profile.to_dict(),
    }
    if track_id is not None:
        payload["id"] = track_id
    if draft.curve_type == 1:
        assert draft.control_point1 is not None and draft.control_point2 is not None
        payload["control_point1"] = asdict(draft.control_point1)
        payload["control_point2"] = asdict(draft.control_point2)
    return payload


def validate_route_topology(route: StoredTrackRoute, catalog: TrackCatalog) -> list[str]:
    issues: list[str] = []
    resolved: list[tuple[RouteTrackRef, VirtualTrack]] = []
    seen: set[int] = set()
    for index, item in enumerate(route.tracks, start=1):
        track = catalog.track_by_id(item.track_id)
        if track is None:
            issues.append(f"第 {index} 段轨道 ID={item.track_id} 在底盘中不存在")
            continue
        if item.track_id in seen:
            issues.append(f"第 {index} 段重复使用轨道 ID={item.track_id}")
        seen.add(item.track_id)
        if item.reverse and track.direction not in (0, -1):
            issues.append(f"第 {index} 段轨道 ID={item.track_id} 不允许反向运行")
        if not item.reverse and track.direction not in (0, 1):
            issues.append(f"第 {index} 段轨道 ID={item.track_id} 不允许正向运行")
        resolved.append((item, track))

    for index in range(len(resolved) - 1):
        current_ref, current = resolved[index]
        next_ref, following = resolved[index + 1]
        current_end = current.station_start_id if current_ref.reverse else current.station_end_id
        next_start = following.station_end_id if next_ref.reverse else following.station_start_id
        if not current_end or not next_start:
            issues.append(f"第 {index + 1}、{index + 2} 段缺少 Station ID，无法确认连接")
        elif current_end != next_start:
            issues.append(
                f"第 {index + 1} 段终点 Station={current_end} 与第 {index + 2} 段起点 Station={next_start} 不一致"
            )
    return issues


class VirtualTrackService:
    """Coordinates non-atomic Station/Track REST operations conservatively."""

    def __init__(self, client: Any, *, endpoint_tolerance_m: float = TRACK_ENDPOINT_MATCH_TOLERANCE_M) -> None:
        self.client = client
        self.endpoint_tolerance_m = endpoint_tolerance_m

    def refresh(self) -> TrackCatalog:
        tracks = tuple(filter(None, (parse_virtual_track(item) for item in self.client.get_tracks())))
        stations = tuple(filter(None, (parse_track_station(item) for item in self.client.get_track_stations())))
        return TrackCatalog(tracks=tracks, stations=stations)

    def create_track(self, draft: TrackDraft) -> tuple[VirtualTrack, TrackCatalog]:
        draft.validate()
        before = self.refresh()
        created_station_ids: list[str] = []
        try:
            start_id = self._resolve_create_station(before, draft.start, draft.start_yaw, created_station_ids)
            after_start = self.refresh()
            end_id = self._resolve_create_station(after_start, draft.end, draft.end_yaw, created_station_ids)
            payload = build_track_payload(draft, start_id, end_id)
            try:
                result = self.client.create_tracks([payload])
                if result is False:
                    raise VirtualTrackError("底盘返回轨道创建失败")
            except Exception:
                reconciled = self._find_created_track(before, self.refresh(), payload)
                if reconciled is None:
                    raise
                final_catalog = self.refresh()
                return reconciled, final_catalog
            final_catalog = self.refresh()
            created = self._find_created_track(before, final_catalog, payload)
            if created is None:
                raise TrackAssociationError("轨道已提交，但无法唯一关联底盘生成的 track_id，请刷新后人工核对")
            return created, final_catalog
        except Exception:
            self._cleanup_orphan_stations(created_station_ids)
            raise

    def update_track(self, existing: VirtualTrack, draft: TrackDraft) -> tuple[VirtualTrack, TrackCatalog]:
        draft.validate()
        before = self.refresh()
        current = before.track_by_id(existing.track_id)
        if current is None:
            raise VirtualTrackError(f"轨道 ID={existing.track_id} 已不存在，请先刷新")
        created_station_ids: list[str] = []
        start_id = self._resolve_update_station(
            before,
            current.station_start_id,
            draft.start,
            draft.start_yaw,
            current.track_id,
            created_station_ids,
        )
        interim = self.refresh()
        end_id = self._resolve_update_station(
            interim,
            current.station_end_id,
            draft.end,
            draft.end_yaw,
            current.track_id,
            created_station_ids,
        )
        payload = build_track_payload(draft, start_id, end_id, track_id=current.track_id)
        try:
            result = self.client.update_tracks([payload])
            if result is False:
                raise VirtualTrackError("底盘返回轨道更新失败")
        except Exception:
            refreshed = self.refresh()
            remote = refreshed.track_by_id(current.track_id)
            if remote is None or not _track_matches_payload(remote, payload, self.endpoint_tolerance_m):
                self._cleanup_orphan_stations(created_station_ids)
                raise
        final_catalog = self.refresh()
        updated = final_catalog.track_by_id(current.track_id)
        if updated is None:
            raise VirtualTrackError(f"更新后未查询到轨道 ID={current.track_id}")
        old_ids = {current.station_start_id, current.station_end_id} - {start_id, end_id}
        self._cleanup_orphan_stations([value for value in old_ids if value])
        return updated, self.refresh()

    def delete_track(self, track: VirtualTrack) -> TrackCatalog:
        result = self.client.delete_track(track.track_id)
        if result is False:
            raise VirtualTrackError(f"底盘返回轨道 ID={track.track_id} 删除失败")
        catalog = self.refresh()
        if catalog.track_by_id(track.track_id) is not None:
            raise VirtualTrackError(f"删除后仍查询到轨道 ID={track.track_id}")
        self._cleanup_orphan_stations([track.station_start_id, track.station_end_id])
        return self.refresh()

    def _resolve_create_station(
        self,
        catalog: TrackCatalog,
        point: Point2D,
        yaw: float,
        created_station_ids: list[str],
    ) -> str:
        match = _nearest_station(catalog.stations, point, self.endpoint_tolerance_m)
        if match is not None:
            return match.station_id
        created = parse_track_station(self.client.create_track_station(_station_payload(point, yaw)))
        if created is None:
            raise VirtualTrackError("底盘创建 Station 后未返回有效 station_id")
        created_station_ids.append(created.station_id)
        return created.station_id

    def _resolve_update_station(
        self,
        catalog: TrackCatalog,
        preferred_id: str,
        point: Point2D,
        yaw: float,
        track_id: int,
        created_station_ids: list[str],
    ) -> str:
        foreign_ids = _station_ids_referenced_by_other_tracks(catalog.tracks, track_id)
        foreign_stations = tuple(station for station in catalog.stations if station.station_id in foreign_ids)
        foreign = _nearest_station(foreign_stations, point, self.endpoint_tolerance_m)
        if foreign is not None:
            return foreign.station_id

        preferred = catalog.station_by_id(preferred_id)
        if preferred is not None and _distance(preferred.position, point) <= self.endpoint_tolerance_m:
            if preferred_id not in foreign_ids and abs(preferred.yaw - yaw) > 1e-9:
                self.client.update_track_station(preferred_id, _station_payload(point, yaw))
            return preferred_id

        existing = _nearest_station(catalog.stations, point, self.endpoint_tolerance_m)
        if existing is not None:
            return existing.station_id
        created = parse_track_station(self.client.create_track_station(_station_payload(point, yaw)))
        if created is None:
            raise VirtualTrackError("底盘创建 Station 后未返回有效 station_id")
        created_station_ids.append(created.station_id)
        return created.station_id

    def _find_created_track(
        self,
        before: TrackCatalog,
        after: TrackCatalog,
        payload: dict[str, Any],
    ) -> VirtualTrack | None:
        previous_ids = {track.track_id for track in before.tracks}
        candidates = [
            track
            for track in after.tracks
            if track.track_id not in previous_ids and _track_matches_payload(track, payload, self.endpoint_tolerance_m)
        ]
        if len(candidates) == 1:
            return candidates[0]
        return None

    def _cleanup_orphan_stations(self, station_ids: Iterable[str]) -> None:
        for station_id in dict.fromkeys(value for value in station_ids if value):
            try:
                catalog = self.refresh()
                if any(
                    station_id in (track.station_start_id, track.station_end_id)
                    for track in catalog.tracks
                ):
                    continue
                self.client.delete_track_station(station_id)
            except Exception:
                # Cleanup is best-effort; the caller's primary operation result wins.
                continue


class TrackLocalStore:
    SCHEMA_VERSION = 1

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path is not None else default_track_store_path()
        self.data = self._load()

    def aliases(self, robot_key: str) -> dict[int, str]:
        node = self._robot_node(robot_key)
        return {
            int(track_id): str(alias)
            for track_id, alias in node.get("aliases", {}).items()
            if str(track_id).lstrip("-").isdigit()
        }

    def set_alias(self, robot_key: str, track_id: int, alias: str) -> None:
        node = self._robot_node(robot_key)
        node.setdefault("aliases", {})[str(track_id)] = alias.strip()
        self.save()

    def remove_alias(self, robot_key: str, track_id: int) -> None:
        node = self._robot_node(robot_key)
        node.setdefault("aliases", {}).pop(str(track_id), None)
        self.save()

    def routes(self, robot_key: str) -> list[StoredTrackRoute]:
        result: list[StoredTrackRoute] = []
        for raw in self._robot_node(robot_key).get("routes", []):
            if not isinstance(raw, dict) or not str(raw.get("name", "")).strip():
                continue
            tracks: list[RouteTrackRef] = []
            for item in raw.get("tracks", []):
                if not isinstance(item, dict):
                    continue
                try:
                    tracks.append(
                        RouteTrackRef(
                            track_id=int(item["track_id"]),
                            reverse=bool(item.get("reverse", False)),
                            alias=str(item.get("alias", "")),
                            station_start_id=str(item.get("station_start_id", "")),
                            station_end_id=str(item.get("station_end_id", "")),
                        )
                    )
                except (KeyError, TypeError, ValueError):
                    continue
            result.append(StoredTrackRoute(name=str(raw["name"]), tracks=tracks))
        return result

    def save_route(self, robot_key: str, route: StoredTrackRoute) -> None:
        node = self._robot_node(robot_key)
        routes = [item for item in node.get("routes", []) if str(item.get("name", "")) != route.name]
        routes.append({"name": route.name, "tracks": [asdict(item) for item in route.tracks]})
        node["routes"] = routes
        self.save()

    def delete_route(self, robot_key: str, name: str) -> None:
        node = self._robot_node(robot_key)
        node["routes"] = [item for item in node.get("routes", []) if str(item.get("name", "")) != name]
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
        node = robots.setdefault(robot_key, {"aliases": {}, "routes": []})
        node.setdefault("aliases", {})
        node.setdefault("routes", [])
        return node


def default_track_store_path() -> Path:
    root = os.environ.get("APPDATA") or str(Path.home())
    return Path(root) / "Slamtec" / "PoseidonDebugTool" / "track_routes.json"


def robot_store_key(host: str, port: str, floor: str = "current") -> str:
    return f"{host.strip()}:{port.strip()}|{floor}"


def _track_matches_payload(track: VirtualTrack, payload: dict[str, Any], tolerance: float) -> bool:
    start = _parse_point(payload.get("start"))
    end = _parse_point(payload.get("end"))
    matches = bool(
        start
        and end
        and _distance(track.start, start) <= tolerance
        and _distance(track.end, end) <= tolerance
        and track.station_start_id == str(payload.get("station_start_id") or "")
        and track.station_end_id == str(payload.get("station_end_id") or "")
        and track.direction == _int_value(payload.get("direction"), 0)
        and track.curve_type == _int_value(payload.get("curve_type"), 0)
        and _profiles_match(track.forward_profile, parse_track_yaw_profile(payload.get("forward_profile")))
        and _profiles_match(track.reverse_profile, parse_track_yaw_profile(payload.get("reverse_profile")))
    )
    if not matches or track.curve_type != 1:
        return matches
    expected_cp1 = _parse_point(payload.get("control_point1"))
    expected_cp2 = _parse_point(payload.get("control_point2"))
    return bool(
        expected_cp1
        and expected_cp2
        and track.control_point1
        and track.control_point2
        and _distance(track.control_point1, expected_cp1) <= tolerance
        and _distance(track.control_point2, expected_cp2) <= tolerance
    )


def _profiles_match(actual: TrackYawProfile, expected: TrackYawProfile) -> bool:
    return bool(
        actual.yaw_mode == expected.yaw_mode
        and math.isclose(actual.hold_yaw, expected.hold_yaw, abs_tol=1e-9)
        and math.isclose(actual.target_yaw, expected.target_yaw, abs_tol=1e-9)
        and actual.use_station_yaw == expected.use_station_yaw
    )


def _station_ids_referenced_by_other_tracks(tracks: Iterable[VirtualTrack], track_id: int) -> set[str]:
    result: set[str] = set()
    for track in tracks:
        if track.track_id == track_id:
            continue
        if track.station_start_id:
            result.add(track.station_start_id)
        if track.station_end_id:
            result.add(track.station_end_id)
    return result


def _nearest_station(
    stations: Iterable[TrackStation], point: Point2D, tolerance: float
) -> TrackStation | None:
    matches = [(station, _distance(station.position, point)) for station in stations]
    matches = [item for item in matches if item[1] <= tolerance]
    if not matches:
        return None
    matches.sort(key=lambda item: (item[1], item[0].station_id))
    return matches[0][0]


def _station_payload(point: Point2D, yaw: float) -> dict[str, Any]:
    return {"position": {"x": point.x, "y": point.y}, "yaw": yaw}


def _parse_point(value: Any) -> Point2D | None:
    if not isinstance(value, dict):
        return None
    try:
        return Point2D(float(value["x"]), float(value["y"]))
    except (KeyError, TypeError, ValueError):
        return None


def _distance(a: Point2D, b: Point2D) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _float_value(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int_value(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _bool_value(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default
