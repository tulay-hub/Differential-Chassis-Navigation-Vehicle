"""Exhibition demo mode API client and patrol state machine."""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

from virtual_track import TrackYawProfile


DEFAULT_SPEED_RATIO = 0.5
PRECISE_FLAGS = ["precise"]
ACTION_POLL_INTERVAL_SEC = 0.3
ACTION_QUERY_GRACE_SEC = 3.0
ACTION_QUERY_ERROR_GRACE_SEC = 15.0
ARRIVAL_DISTANCE_TOLERANCE_M = 0.3
SENSITIVE_HEADER_PARTS = ("authorization", "cookie", "token", "secret", "key")
SHORT_RANGE_MOVE_OPTIONS = {
    "should_use_target_pose": True,
    "direction": 0,
    "path_mode": 1,
    "collision_mode": 4,
    "max_linear_speed": 0.15,
    "min_linear_speed": 0.02,
    "max_lateral_speed": 0.10,
    "min_lateral_speed": 0.02,
    "max_angular_speed": 0.30,
    "min_angular_speed": 0.05,
    "linear_tolerance": 0.02,
    "lateral_tolerance": 0.02,
    "angular_tolerance": 0.0174533,
    "overshoot_tolerance": 0.02,
    "time_allowance": 30.0,
    "allow_final_yaw_correction": True,
}

_ACTION_STATUS_NAMES = {
    "newborn": 0,
    "new_born": 0,
    "working": 1,
    "paused": 3,
    "done": 4,
}
_ACTION_RESULT_NAMES = {
    "success": 0,
    "succeeded": 0,
    "failed": -1,
    "aborted": -2,
}


class DemoApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        method: str = "",
        url: str = "",
        status: int | None = None,
        body: str = "",
    ) -> None:
        super().__init__(message)
        self.method = method
        self.url = url
        self.status = status
        self.body = body


@dataclass(frozen=True)
class Pose2D:
    x: float
    y: float
    yaw: float


@dataclass(frozen=True)
class RelocalizationArea:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class DemoPoi:
    id: str
    name: str
    pose: Pose2D
    poi_type: str = ""


@dataclass(frozen=True)
class NavigationMode:
    label: str
    mode: int


@dataclass(frozen=True)
class ControlMode:
    label: str
    control_mode: int


NAVIGATION_MODES: tuple[NavigationMode, ...] = (
    NavigationMode("自由导航", 0),
    NavigationMode("轨道优先", 2),
    NavigationMode("严格轨道", 1),
    NavigationMode("横向移动", 10),
    NavigationMode("全向移动", 11),
)

CONTROL_MODES: tuple[ControlMode, ...] = (
    ControlMode("普通控制", 0),
    ControlMode("横移控制", 1),
    ControlMode("保持朝向/全向", 2),
)


class PatrolState(str, Enum):
    IDLE = "IDLE"
    PREPARING = "PREPARING"
    NAVIGATING = "NAVIGATING"
    ARRIVED = "ARRIVED"
    WAITING_NEXT = "WAITING_NEXT"
    NEXT_POI = "NEXT_POI"
    NEXT_ROUND = "NEXT_ROUND"
    COMPLETED = "COMPLETED"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    API_FAILED = "API_FAILED"
    ROBOT_ERROR = "ROBOT_ERROR"


@dataclass
class PatrolSnapshot:
    state: PatrolState = PatrolState.IDLE
    message: str = "未开始"
    current_target: str = "-"
    round_index: int = 0
    total_rounds: int = 0
    poi_index: int = 0
    total_pois: int = 0
    running: bool = False


@dataclass(frozen=True)
class PatrolWaypoint:
    poi: DemoPoi
    mode: int
    control_mode: int = 0
    track_option: "MoveTrackOption | None" = None


@dataclass(frozen=True)
class MoveTrackOption:
    track_id: int
    profile_override: TrackYawProfile

    def validate(self, mode: int, control_mode: int) -> None:
        if mode != 1:
            raise ValueError("track_option 仅支持严格轨道模式 mode=1")
        if self.track_id <= 0:
            raise ValueError("track_id 必须大于 0")
        self.profile_override.validate(task_override=True)
        if self.profile_override.yaw_mode == 2 and control_mode != 2:
            raise ValueError("Hold Yaw 临时覆盖要求 control_mode=2")
        if self.profile_override.yaw_mode == 1 and control_mode not in (0, 1):
            raise ValueError("沿轨朝向临时覆盖要求 control_mode=0 或 1")

    def to_dict(self) -> dict[str, Any]:
        return {
            "has_profile_override": True,
            "track_id": self.track_id,
            "profile_override": self.profile_override.to_dict(),
        }


class PatrolEndAction(str, Enum):
    STAY = "stay"
    GO_HOME = "go_home"


@dataclass
class PatrolPlan:
    waypoints: list[PatrolWaypoint]
    rounds: int
    end_action: PatrolEndAction = PatrolEndAction.STAY
    speed_ratio: float = DEFAULT_SPEED_RATIO
    precise_alignment: bool = False
    wait_after_arrival: bool = False


def format_curl_request(method: str, url: str, headers: dict[str, str], body: str | None) -> str:
    parts = [
        f"curl -X '{_curl_quote(method.upper())}'",
        f"  '{_curl_quote(url)}'",
    ]
    for name, value in headers.items():
        safe_value = _redact_header_value(name, value)
        parts.append(f"  -H '{_curl_quote(name)}: {_curl_quote(safe_value)}'")
    if body is not None:
        parts.append(f"  -d '{_curl_quote(body)}'")
    return " \\\n".join(parts)


def _curl_quote(value: str) -> str:
    return value.replace("'", "'\"'\"'")


def _redact_header_value(name: str, value: str) -> str:
    lower_name = name.lower()
    if any(part in lower_name for part in SENSITIVE_HEADER_PARTS):
        return "<redacted>"
    return value


class RobotDemoApiClient:
    def __init__(
        self,
        base_url: str,
        timeout_sec: float = 2.0,
        request_logger: Callable[[str], None] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self.request_logger = request_logger

    @classmethod
    def from_host_port(
        cls,
        host: str,
        port: str,
        timeout_sec: float = 2.0,
        request_logger: Callable[[str], None] | None = None,
    ) -> "RobotDemoApiClient":
        return cls(f"http://{host.strip()}:{port.strip()}", timeout_sec=timeout_sec, request_logger=request_logger)

    def get_robot_info(self) -> dict[str, Any]:
        return self._request_json("GET", "/api/core/system/v1/robot/info")

    def get_health(self) -> dict[str, Any]:
        return self._request_json("GET", "/api/core/system/v1/robot/health")

    def get_pose(self) -> Pose2D:
        data = self._request_json("GET", "/api/core/slam/v1/localization/pose")
        return Pose2D(x=float(data["x"]), y=float(data["y"]), yaw=float(data["yaw"]))

    def get_pois(self) -> list[DemoPoi]:
        data = self._request_json("GET", "/api/core/artifact/v1/pois")
        if not isinstance(data, list):
            return []
        pois: list[DemoPoi] = []
        for item in data:
            poi = parse_poi(item)
            if poi is not None:
                pois.append(poi)
        return pois

    def create_poi(self, name: str, pose: Pose2D | None, poi_type: str = "demo") -> bool:
        payload: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "pose": None if pose is None else {"x": pose.x, "y": pose.y, "yaw": pose.yaw},
            "metadata": {"display_name": name.strip(), "type": poi_type},
        }
        result = self._request_json("POST", "/api/core/artifact/v1/pois", payload, allow_empty=True)
        return result is not False

    def delete_poi(self, poi_id: str) -> bool:
        safe_id = urllib.parse.quote(poi_id, safe="")
        result = self._request_json("DELETE", f"/api/core/artifact/v1/pois/{safe_id}", allow_empty=True)
        return result is not False

    def get_track_stations(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/core/artifact/v1/stations")
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def create_track_station(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request_json("POST", "/api/core/artifact/v1/stations", payload)
        if not isinstance(data, dict):
            raise DemoApiError(
                "Station create response missing station_id",
                method="POST",
                url=self.base_url + "/api/core/artifact/v1/stations",
                body=short_json(data),
            )
        return data

    def update_track_station(self, station_id: str, payload: dict[str, Any]) -> Any:
        safe_id = urllib.parse.quote(station_id, safe="")
        return self._request_json(
            "PUT",
            f"/api/core/artifact/v1/stations/{safe_id}",
            payload,
            allow_empty=True,
        )

    def delete_track_station(self, station_id: str) -> bool:
        safe_id = urllib.parse.quote(station_id, safe="")
        result = self._request_json(
            "DELETE",
            f"/api/core/artifact/v1/stations/{safe_id}",
            allow_empty=True,
        )
        return result is not False

    def get_tracks(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/core/artifact/v1/lines/tracks")
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def create_tracks(self, payload: list[dict[str, Any]]) -> bool:
        result = self._request_json("POST", "/api/core/artifact/v1/lines/tracks", payload)
        return result is not False

    def update_tracks(self, payload: list[dict[str, Any]]) -> bool:
        result = self._request_json("PUT", "/api/core/artifact/v1/lines/tracks", payload)
        return result is not False

    def delete_track(self, track_id: int) -> bool:
        result = self._request_json(
            "DELETE",
            f"/api/core/artifact/v1/lines/tracks/{int(track_id)}",
            allow_empty=True,
        )
        return result is not False

    def get_virtual_walls(self) -> list[dict[str, Any]]:
        data = self._request_json("GET", "/api/core/artifact/v1/lines/walls")
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def create_virtual_walls(self, payload: list[dict[str, Any]]) -> bool:
        result = self._request_json("POST", "/api/core/artifact/v1/lines/walls", payload)
        return result is not False

    def update_virtual_walls(self, payload: list[dict[str, Any]]) -> bool:
        result = self._request_json("PUT", "/api/core/artifact/v1/lines/walls", payload)
        return result is not False

    def delete_virtual_wall(self, wall_id: int) -> bool:
        result = self._request_json(
            "DELETE",
            f"/api/core/artifact/v1/lines/walls/{int(wall_id)}",
            allow_empty=True,
        )
        return result is not False

    def clear_virtual_walls(self) -> bool:
        result = self._request_json(
            "DELETE",
            "/api/core/artifact/v1/lines/walls",
            allow_empty=True,
        )
        return result is not False

    def get_system_parameter(self, key: str) -> str:
        last_error: DemoApiError | None = None
        for query_name in ("param", "key"):
            query = urllib.parse.urlencode({query_name: key})
            try:
                return self._request_text("GET", f"/api/core/system/v1/parameter?{query}").strip()
            except DemoApiError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise DemoApiError("Missing system parameter key")

    def get_slam_mode(self) -> str:
        data = self._request_json("GET", "/api/core/slam/v1/mode")
        if isinstance(data, dict):
            return str(data.get("mode", "")).strip().lower()
        return str(data or "").strip().lower()

    def set_slam_mode(self, mode: str, *, reload_map: bool = False) -> bool:
        payload: dict[str, Any] = {"mode": mode}
        if reload_map:
            payload["reload_map"] = True
        result = self._request_json("PUT", "/api/core/slam/v1/mode", payload, allow_empty=True)
        return result is not False

    def wait_for_slam_mode(self, mode: str, timeout_sec: float = 5.0, interval_sec: float = 0.2) -> bool:
        expected = mode.strip().lower()
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            if self.get_slam_mode() == expected:
                return True
            time.sleep(interval_sec)
        return self.get_slam_mode() == expected

    def save_map(self) -> bool:
        result = self._request_json(
            "POST",
            "/api/multi-floor/map/v1/stcm/:sync",
            empty_body=True,
            allow_empty=True,
        )
        return result is not False

    def start_move_to(
        self,
        poi: DemoPoi,
        mode: int,
        speed_ratio: float = DEFAULT_SPEED_RATIO,
        control_mode: int = 0,
        track_option: MoveTrackOption | None = None,
    ) -> dict[str, Any]:
        payload = build_move_to_payload(
            poi,
            mode=mode,
            control_mode=control_mode,
            speed_ratio=speed_ratio,
            track_option=track_option,
        )
        return self._request_json("POST", "/api/core/motion/v1/actions", payload)

    def go_home(self, mode: int = 0, speed_ratio: float = DEFAULT_SPEED_RATIO) -> dict[str, Any]:
        return self._request_json("POST", "/api/core/motion/v1/actions", build_go_home_payload(mode, speed_ratio))

    def start_short_range_move(self, target_pose: Pose2D) -> dict[str, Any]:
        return self._request_json("POST", "/api/core/motion/v1/actions", build_short_range_move_payload(target_pose))

    def recover_localization(self, area: RelocalizationArea | None = None) -> dict[str, Any]:
        return self._request_json("POST", "/api/core/motion/v1/actions", build_recover_localization_payload(area))

    def get_current_action(self) -> dict[str, Any] | None:
        try:
            return self._request_json("GET", "/api/core/motion/v1/actions/:current")
        except DemoApiError as exc:
            if exc.status == 404:
                return None
            raise

    def get_action(self, action_id: int) -> dict[str, Any] | None:
        try:
            return self._request_json("GET", f"/api/core/motion/v1/actions/{action_id}")
        except DemoApiError as exc:
            if exc.status == 404:
                return None
            raise

    def stop_current_action(self) -> None:
        self._request_json("DELETE", "/api/core/motion/v1/actions/:current", allow_empty=True)

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        allow_empty: bool = False,
        empty_body: bool = False,
    ) -> Any:
        url = self.base_url + path
        data = None
        body_for_log: str | None = None
        headers = {"accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body_for_log = json.dumps(payload, indent=2, ensure_ascii=False)
            data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        elif empty_body:
            body_for_log = ""
            data = b""
        self._log_api_request(method, url, headers, body_for_log)
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_sec) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise DemoApiError(
                f"HTTP {exc.code} {exc.reason}",
                method=method,
                url=url,
                status=exc.code,
                body=body,
            ) from exc
        except Exception as exc:
            raise DemoApiError(str(exc), method=method, url=url) from exc

        if allow_empty and raw.strip() == "":
            return None
        if raw.strip() == "":
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DemoApiError("Invalid JSON response", method=method, url=url, body=raw) from exc

    def _request_text(self, method: str, path: str) -> str:
        url = self.base_url + path
        headers = {"accept": "text/plain"}
        self._log_api_request(method, url, headers, None)
        request = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_sec) as response:
                return response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise DemoApiError(
                f"HTTP {exc.code} {exc.reason}",
                method=method,
                url=url,
                status=exc.code,
                body=body,
            ) from exc
        except Exception as exc:
            raise DemoApiError(str(exc), method=method, url=url) from exc

    def _log_api_request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: str | None,
    ) -> None:
        if self.request_logger is None or method.upper() == "GET":
            return
        self.request_logger("[DemoMode][API] " + format_curl_request(method, url, headers, body))


class PatrolController:
    def __init__(
        self,
        client_factory: Callable[[], RobotDemoApiClient],
        emit: Callable[[PatrolSnapshot], None],
        log: Callable[[str], None],
    ) -> None:
        self.client_factory = client_factory
        self.emit = emit
        self.log = log
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_requested = False
        self._continue_event = threading.Event()
        self._snapshot = PatrolSnapshot()

    def start(self, plan: PatrolPlan) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_requested = False
            self._continue_event.clear()
            self._thread = threading.Thread(target=self._run, args=(plan,), daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        with self._lock:
            self._stop_requested = True
            self._continue_event.set()
        self._set_snapshot(PatrolState.STOPPING, "正在停止巡逻", running=True)
        try:
            self.client_factory().stop_current_action()
        except DemoApiError as exc:
            self.log(format_api_error("[DemoMode] stop current action failed", exc))

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> PatrolSnapshot:
        return self._snapshot

    def continue_next(self) -> bool:
        if self._snapshot.state != PatrolState.WAITING_NEXT:
            return False
        self._continue_event.set()
        return True

    def wait_action_done(
        self,
        client: RobotDemoApiClient,
        action_id: int | None,
        target: DemoPoi | str,
        *,
        respect_stop: bool = True,
    ) -> bool:
        return self._wait_action_done(client, action_id, target, respect_stop=respect_stop)

    def _run(self, plan: PatrolPlan) -> None:
        client = self.client_factory()
        self._set_snapshot(
            PatrolState.PREPARING,
            "正在准备巡逻",
            total_rounds=plan.rounds,
            total_pois=len(plan.waypoints),
            running=True,
        )
        try:
            health = client.get_health()
            if health.get("hasFatal") or health.get("hasError"):
                self._set_snapshot(PatrolState.ROBOT_ERROR, "机器人异常，请检查机器人状态", running=False)
                return

            for round_index in range(plan.rounds):
                for poi_index, waypoint in enumerate(plan.waypoints):
                    poi = waypoint.poi
                    if self._is_stop_requested():
                        self._set_snapshot(PatrolState.STOPPED, "用户已停止巡逻", running=False)
                        return

                    self._set_snapshot(
                        PatrolState.NAVIGATING,
                        f"正在前往「{poi.name}」",
                        current_target=poi.name,
                        round_index=round_index + 1,
                        total_rounds=plan.rounds,
                        poi_index=poi_index + 1,
                        total_pois=len(plan.waypoints),
                        running=True,
                    )
                    self.log(
                        f"[DemoMode] 巡逻前往 {poi.name} round={round_index + 1}/{plan.rounds} "
                        f"point={poi_index + 1}/{len(plan.waypoints)} "
                        f"mode={waypoint.mode} control_mode={waypoint.control_mode}"
                        + (
                            f" track_id={waypoint.track_option.track_id} "
                            f"yaw_mode={waypoint.track_option.profile_override.yaw_mode}"
                            if waypoint.track_option is not None
                            else " track=auto"
                        )
                    )
                    action = client.start_move_to(
                        poi,
                        mode=waypoint.mode,
                        control_mode=waypoint.control_mode,
                        speed_ratio=plan.speed_ratio,
                        track_option=waypoint.track_option,
                    )
                    action_id = get_action_id(action)
                    if not self._wait_action_done(client, action_id, poi):
                        return

                    if plan.precise_alignment:
                        if self._is_stop_requested():
                            self._set_snapshot(PatrolState.STOPPED, "用户已停止巡逻", running=False)
                            return
                        self._set_snapshot(
                            PatrolState.NAVIGATING,
                            f"正在对「{poi.name}」执行精确对位",
                            current_target=poi.name,
                            round_index=round_index + 1,
                            total_rounds=plan.rounds,
                            poi_index=poi_index + 1,
                            total_pois=len(plan.waypoints),
                            running=True,
                        )
                        self.log(f"[DemoMode] MoveToAction 到达 {poi.name} 成功，开始执行 ShortRangeMoveAction 精确对位")
                        precise_action = client.start_short_range_move(poi.pose)
                        precise_action_id = get_action_id(precise_action)
                        precise_target = DemoPoi(
                            id=poi.id,
                            name=f"{poi.name} 精确对位",
                            pose=poi.pose,
                            poi_type=poi.poi_type,
                        )
                        if not self._wait_action_done(client, precise_action_id, precise_target):
                            return
                        self.log(f"[DemoMode] ShortRangeMoveAction 精确对位完成：{poi.name}")

                    self._set_snapshot(
                        PatrolState.ARRIVED,
                        f"已到达「{poi.name}」",
                        current_target=poi.name,
                        round_index=round_index + 1,
                        total_rounds=plan.rounds,
                        poi_index=poi_index + 1,
                        total_pois=len(plan.waypoints),
                        running=True,
                    )
                    if plan.wait_after_arrival and self._has_next_waypoint(plan, round_index, poi_index):
                        if not self._wait_for_continue_next(plan, poi, round_index, poi_index):
                            return
                    time.sleep(0.4)

                self._set_snapshot(
                    PatrolState.NEXT_ROUND,
                    f"第 {round_index + 1} 轮完成",
                    round_index=round_index + 1,
                    total_rounds=plan.rounds,
                    poi_index=len(plan.waypoints),
                    total_pois=len(plan.waypoints),
                    running=True,
                )

            if plan.end_action == PatrolEndAction.GO_HOME and not self._is_stop_requested():
                self._set_snapshot(PatrolState.NAVIGATING, "巡逻完成，正在回充电桩", current_target="充电桩", running=True)
                self.log("[DemoMode] 巡逻结束动作：回充电桩")
                action = client.go_home(speed_ratio=plan.speed_ratio)
                action_id = get_action_id(action)
                if not self._wait_action_done(client, action_id, "充电桩"):
                    return
                self._set_snapshot(PatrolState.COMPLETED, "巡逻完成，已回充电桩", current_target="充电桩", running=False)
                return

            self._set_snapshot(PatrolState.COMPLETED, "巡逻完成，停留在原点", running=False)
        except DemoApiError as exc:
            self.log(format_api_error("[DemoMode] 巡逻 API 调用失败", exc))
            self._set_snapshot(PatrolState.API_FAILED, "API调用失败，请重试", running=False)
        except Exception as exc:
            self.log(f"[DemoMode] 巡逻失败：{exc}")
            self._set_snapshot(PatrolState.FAILED, "巡逻失败", running=False)

    def _has_next_waypoint(self, plan: PatrolPlan, round_index: int, poi_index: int) -> bool:
        return poi_index + 1 < len(plan.waypoints) or round_index + 1 < plan.rounds

    def _wait_for_continue_next(
        self,
        plan: PatrolPlan,
        poi: DemoPoi,
        round_index: int,
        poi_index: int,
    ) -> bool:
        self._continue_event.clear()
        self._set_snapshot(
            PatrolState.WAITING_NEXT,
            f"已到达「{poi.name}」，等待继续下一点",
            current_target=poi.name,
            round_index=round_index + 1,
            total_rounds=plan.rounds,
            poi_index=poi_index + 1,
            total_pois=len(plan.waypoints),
            running=True,
        )
        self.log(f"[DemoMode] 已到达 {poi.name}，等待点击“继续下一点”")
        while not self._continue_event.wait(0.1):
            if self._is_stop_requested():
                self._set_snapshot(PatrolState.STOPPED, "用户已停止巡逻", running=False)
                return False
        if self._is_stop_requested():
            self._set_snapshot(PatrolState.STOPPED, "用户已停止巡逻", running=False)
            return False
        self.log("[DemoMode] 收到继续指令，准备前往下一个点")
        return True

    def _wait_action_done(
        self,
        client: RobotDemoApiClient,
        action_id: int | None,
        target: DemoPoi | str,
        *,
        respect_stop: bool = True,
    ) -> bool:
        target_name = target.name if isinstance(target, DemoPoi) else str(target)
        target_pose = target.pose if isinstance(target, DemoPoi) else None
        if action_id is None:
            self._log_action_failure(client, action_id, target_name, "下发任务后未返回 action_id", None, target_pose)
            self._set_snapshot(PatrolState.FAILED, f"前往「{target_name}」失败，详见演示日志", running=False)
            return False

        missing_since: float | None = None
        missing_logged = False
        query_error_since: float | None = None
        query_error_logged = False
        while True:
            if respect_stop and self._is_stop_requested():
                self._set_snapshot(PatrolState.STOPPED, "用户已停止巡逻", running=False)
                return False

            try:
                action = client.get_action(action_id)
            except DemoApiError as exc:
                if is_transient_query_error(exc):
                    now = time.monotonic()
                    if query_error_since is None:
                        query_error_since = now
                    if not query_error_logged:
                        self.log(
                            format_api_error(
                                f"[DemoMode] 查询动作状态异常，将继续重试 target={target_name} action_id={action_id}",
                                exc,
                            )
                        )
                        query_error_logged = True
                    if self._target_pose_reached(client, target_name, target_pose, "动作状态查询超时"):
                        return True
                    if now - query_error_since < ACTION_QUERY_ERROR_GRACE_SEC:
                        time.sleep(ACTION_POLL_INTERVAL_SEC)
                        continue
                    self._log_action_failure(
                        client,
                        action_id,
                        target_name,
                        f"连续 {ACTION_QUERY_ERROR_GRACE_SEC:.1f}s 查询动作状态异常",
                        None,
                        target_pose,
                    )
                    self._set_snapshot(PatrolState.FAILED, f"前往「{target_name}」失败，详见演示日志", running=False)
                    return False
                self.log(
                    format_api_error(
                        f"[DemoMode] 查询动作状态失败 target={target_name} action_id={action_id}",
                        exc,
                    )
                )
                raise
            query_error_since = None
            query_error_logged = False
            if action is None:
                now = time.monotonic()
                if missing_since is None:
                    missing_since = now
                if not missing_logged:
                    self.log(f"[DemoMode] 暂未查到动作状态，继续等待 action_id={action_id} 目标={target_name}")
                    missing_logged = True
                if now - missing_since < ACTION_QUERY_GRACE_SEC:
                    time.sleep(ACTION_POLL_INTERVAL_SEC)
                    continue
                if self._target_pose_reached(client, target_name, target_pose, "动作状态查询不到"):
                    return True
                self._log_action_failure(
                    client,
                    action_id,
                    target_name,
                    f"连续 {ACTION_QUERY_GRACE_SEC:.1f}s 查询不到动作状态",
                    None,
                    target_pose,
                )
                self._set_snapshot(PatrolState.FAILED, f"前往「{target_name}」失败，详见演示日志", running=False)
                return False

            missing_since = None
            missing_logged = False

            if is_action_success(action):
                return True

            if is_action_failed(action):
                result = get_action_result(action)
                if result == -2 and respect_stop and self._is_stop_requested():
                    self._set_snapshot(PatrolState.STOPPED, "用户已停止巡逻", running=False)
                    return False
                if self._target_pose_reached(client, target_name, target_pose, "动作返回失败"):
                    return True
                self._log_action_failure(client, action_id, target_name, "动作返回失败", action, target_pose)
                self._set_snapshot(PatrolState.FAILED, f"前往「{target_name}」失败，详见演示日志", running=False)
                return False

            status = get_action_status(action)
            if status == 4:
                if self._target_pose_reached(client, target_name, target_pose, "动作已结束但结果未知"):
                    return True
                self._log_action_failure(client, action_id, target_name, "动作已结束但结果未知", action, target_pose)
                self._set_snapshot(PatrolState.FAILED, f"前往「{target_name}」失败，详见演示日志", running=False)
                return False

            time.sleep(ACTION_POLL_INTERVAL_SEC)

    def _target_pose_reached(
        self,
        client: RobotDemoApiClient,
        target_name: str,
        target_pose: Pose2D | None,
        reason: str,
    ) -> bool:
        if target_pose is None:
            return False
        detail = self._pose_distance_detail(client, target_pose)
        if detail is None:
            return False
        pose, distance = detail
        if distance > ARRIVAL_DISTANCE_TOLERANCE_M:
            return False
        self.log(
            f"[DemoMode] {reason}，但当前位置已接近目标，继续执行后续点位 | "
            f"目标={target_name} 当前x={pose.x:.3f} y={pose.y:.3f} yaw={pose.yaw:.3f} "
            f"目标x={target_pose.x:.3f} y={target_pose.y:.3f} yaw={target_pose.yaw:.3f} "
            f"距离={distance:.3f}m 容差={ARRIVAL_DISTANCE_TOLERANCE_M:.3f}m"
        )
        return True

    def _log_action_failure(
        self,
        client: RobotDemoApiClient,
        action_id: int | None,
        target_name: str,
        reason: str,
        action: dict[str, Any] | None,
        target_pose: Pose2D | None,
    ) -> None:
        parts = [
            f"[DemoMode] 任务失败：目标={target_name}",
            f"action_id={action_id if action_id is not None else '-'}",
            f"原因={reason}",
        ]
        if action is not None:
            parts.append(describe_action(action))
        if target_pose is not None:
            detail = self._pose_distance_detail(client, target_pose)
            if detail is None:
                parts.append("当前位置=读取失败")
            else:
                pose, distance = detail
                parts.append(
                    f"当前位置=x={pose.x:.3f},y={pose.y:.3f},yaw={pose.yaw:.3f} "
                    f"目标=x={target_pose.x:.3f},y={target_pose.y:.3f},yaw={target_pose.yaw:.3f} "
                    f"距离={distance:.3f}m"
                )
        self.log(" | ".join(parts))

    def _pose_distance_detail(self, client: RobotDemoApiClient, target_pose: Pose2D) -> tuple[Pose2D, float] | None:
        try:
            pose = client.get_pose()
        except DemoApiError as exc:
            self.log(format_api_error("[DemoMode] 读取当前位置失败", exc))
            return None
        return pose, pose_distance(pose, target_pose)

    def _is_stop_requested(self) -> bool:
        with self._lock:
            return self._stop_requested

    def _set_snapshot(
        self,
        state: PatrolState,
        message: str,
        *,
        current_target: str | None = None,
        round_index: int | None = None,
        total_rounds: int | None = None,
        poi_index: int | None = None,
        total_pois: int | None = None,
        running: bool | None = None,
    ) -> None:
        previous = self._snapshot
        snapshot = PatrolSnapshot(
            state=state,
            message=message,
            current_target=previous.current_target if current_target is None else current_target,
            round_index=previous.round_index if round_index is None else round_index,
            total_rounds=previous.total_rounds if total_rounds is None else total_rounds,
            poi_index=previous.poi_index if poi_index is None else poi_index,
            total_pois=previous.total_pois if total_pois is None else total_pois,
            running=previous.running if running is None else running,
        )
        self._snapshot = snapshot
        self.emit(snapshot)


def build_move_to_payload(
    poi: DemoPoi,
    *,
    mode: int,
    control_mode: int = 0,
    speed_ratio: float = DEFAULT_SPEED_RATIO,
    track_option: MoveTrackOption | None = None,
) -> dict[str, Any]:
    if track_option is not None:
        track_option.validate(mode, control_mode)
    payload: dict[str, Any] = {
        "action_name": "slamtec.agent.actions.MoveToAction",
        "options": {
            "target": {
                "x": poi.pose.x,
                "y": poi.pose.y,
            },
            "move_options": {
                "mode": mode,
                "control_mode": control_mode,
                "yaw": poi.pose.yaw,
                "speed_ratio": speed_ratio,
                "flags": PRECISE_FLAGS,
            },
        },
    }
    if track_option is not None:
        payload["options"]["track_option"] = track_option.to_dict()
    return payload




def build_go_home_payload(mode: int = 0, speed_ratio: float = DEFAULT_SPEED_RATIO) -> dict[str, Any]:
    return {
        "action_name": "slamtec.agent.actions.GoHomeAction",
        "options": {
            "gohome_options": {
                "move_options": {
                    "mode": mode,
                    "speed_ratio": speed_ratio,
                }
            }
        },
    }


def build_short_range_move_payload(target_pose: Pose2D) -> dict[str, Any]:
    options: dict[str, Any] = {
        **SHORT_RANGE_MOVE_OPTIONS,
        "target_pose": {"x": target_pose.x, "y": target_pose.y, "yaw": target_pose.yaw},
    }
    return {
        "action_name": "slamtec.agent.actions.ShortRangeMoveAction",
        "options": options,
    }


def build_recover_localization_payload(area: RelocalizationArea | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "action_name": "slamtec.agent.actions.RecoverLocalizationAction",
        "options": {},
    }
    if area is not None:
        payload["options"]["area"] = {
            "x": area.x,
            "y": area.y,
            "width": area.width,
            "height": area.height,
        }
    return payload


def is_transient_query_error(exc: DemoApiError) -> bool:
    if exc.status is None:
        return True
    return exc.status in (408, 429, 500, 502, 503, 504)


def get_action_id(action: dict[str, Any] | None) -> int | None:
    if not isinstance(action, dict):
        return None
    for key in ("action_id", "actionId", "id"):
        value = action.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float, str)):
            try:
                return int(value)
            except ValueError:
                continue
    return None


def parse_poi(data: Any) -> DemoPoi | None:
    if not isinstance(data, dict):
        return None
    pose_data = data.get("pose")
    if not isinstance(pose_data, dict):
        return None
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    poi_id = str(data.get("id") or "")
    name = str(metadata.get("display_name") or data.get("poi_name") or poi_id or "未命名POI")
    poi_type = str(metadata.get("type") or data.get("type") or "")
    try:
        pose = Pose2D(x=float(pose_data["x"]), y=float(pose_data["y"]), yaw=float(pose_data["yaw"]))
    except (KeyError, TypeError, ValueError):
        return None
    return DemoPoi(id=poi_id, name=name, pose=pose, poi_type=poi_type)


def is_action_success(action: dict[str, Any] | None) -> bool:
    return get_action_status(action) == 4 and get_action_result(action) == 0


def is_action_failed(action: dict[str, Any] | None) -> bool:
    status = get_action_status(action)
    result = get_action_result(action)
    return status == 4 and result in (-1, -2)


def get_action_status(action: dict[str, Any] | None) -> int | None:
    if not isinstance(action, dict):
        return None
    state = action.get("state")
    if not isinstance(state, dict):
        return None
    return parse_action_state_value(state.get("status"), _ACTION_STATUS_NAMES)


def get_action_result(action: dict[str, Any] | None) -> int | None:
    if not isinstance(action, dict):
        return None
    state = action.get("state")
    if not isinstance(state, dict):
        return None
    return parse_action_state_value(state.get("result"), _ACTION_RESULT_NAMES)


def parse_action_state_value(value: Any, names: dict[str, int]) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            return int(stripped)
        except ValueError:
            return names.get(stripped.lower())
    return None


def describe_action(action: dict[str, Any]) -> str:
    status = get_action_status(action)
    result = get_action_result(action)
    state = action.get("state") if isinstance(action.get("state"), dict) else {}
    reason = first_text_value(
        state,
        action,
        keys=("reason", "message", "error", "error_msg", "failure_reason", "result_msg"),
    )
    parts = [f"status={status if status is not None else '-'}", f"result={result if result is not None else '-'}"]
    raw_state = short_json(state)
    if raw_state:
        parts.append(f"state={raw_state}")
    if reason:
        parts.append(f"返回信息={reason}")
    return "动作状态：" + " ".join(parts)


def first_text_value(*sources: dict[str, Any], keys: tuple[str, ...]) -> str:
    for source in sources:
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:200]
    return ""


def short_json(value: Any, limit: int = 240) -> str:
    if not value:
        return ""
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "..."


def pose_distance(a: Pose2D, b: Pose2D) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def format_api_error(prefix: str, exc: DemoApiError) -> str:
    parts = [prefix]
    if exc.method or exc.url:
        parts.append(f"{exc.method} {exc.url}".strip())
    if exc.status is not None:
        parts.append(f"HTTP {exc.status}")
    if exc.body:
        parts.append(exc.body[:300])
    else:
        parts.append(str(exc))
    return " | ".join(parts)





