import os
import sys
import tempfile
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from virtual_track import (
    Point2D,
    RouteTrackRef,
    StoredTrackRoute,
    TrackCatalog,
    TrackDraft,
    TrackLocalStore,
    TrackStation,
    TrackYawProfile,
    VirtualTrack,
    VirtualTrackService,
    build_track_payload,
    parse_virtual_track,
    validate_route_topology,
)


def raw_station(station_id, x, y, yaw=0.0):
    return {"station_id": station_id, "position": {"x": x, "y": y}, "yaw": yaw}


def raw_track(track_id, start_id, end_id, start=(0.0, 0.0), end=(1.0, 0.0), direction=0):
    profile = {"yaw_mode": 0, "hold_yaw": 0.0, "target_yaw": 0.0, "use_station_yaw": True}
    return {
        "id": track_id,
        "start": {"x": start[0], "y": start[1]},
        "end": {"x": end[0], "y": end[1]},
        "direction": direction,
        "curve_type": 0,
        "station_start_id": start_id,
        "station_end_id": end_id,
        "forward_profile": dict(profile),
        "reverse_profile": dict(profile),
    }


class FakeTrackClient:
    def __init__(self):
        self.stations = []
        self.tracks = []
        self.next_station = 1
        self.next_track = 7
        self.deleted_stations = []

    def get_tracks(self):
        return [dict(item) for item in self.tracks]

    def get_track_stations(self):
        return [dict(item) for item in self.stations]

    def create_track_station(self, payload):
        station = {
            "station_id": f"s{self.next_station}",
            "position": dict(payload["position"]),
            "yaw": payload["yaw"],
        }
        self.next_station += 1
        self.stations.append(station)
        return dict(station)

    def update_track_station(self, station_id, payload):
        for station in self.stations:
            if station["station_id"] == station_id:
                station.update(payload)
                return True
        return False

    def delete_track_station(self, station_id):
        self.deleted_stations.append(station_id)
        self.stations = [item for item in self.stations if item["station_id"] != station_id]
        return True

    def create_tracks(self, payload):
        for item in payload:
            created = dict(item)
            created["id"] = self.next_track
            self.next_track += 1
            self.tracks.append(created)
        return True

    def update_tracks(self, payload):
        for item in payload:
            self.tracks = [track for track in self.tracks if track["id"] != item["id"]]
            self.tracks.append(dict(item))
        return True

    def delete_track(self, track_id):
        self.tracks = [item for item in self.tracks if item["id"] != track_id]
        return True


class VirtualTrackTests(unittest.TestCase):
    def test_parse_and_build_advanced_track_fields(self):
        parsed = parse_virtual_track(raw_track(7, "a", "b"))
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.track_id, 7)
        self.assertEqual(parsed.station_start_id, "a")
        self.assertEqual(parsed.forward_profile, TrackYawProfile())

        draft = TrackDraft(alias="A-B", start=Point2D(0, 0), end=Point2D(1, 0))
        payload = build_track_payload(draft, "a", "b")
        self.assertNotIn("id", payload)
        self.assertEqual(payload["station_start_id"], "a")
        self.assertEqual(payload["forward_profile"]["use_station_yaw"], True)

    def test_create_track_uses_remote_generated_id(self):
        client = FakeTrackClient()
        service = VirtualTrackService(client)
        draft = TrackDraft(alias="A-B", start=Point2D(0, 0), end=Point2D(1, 0))

        track, catalog = service.create_track(draft)

        self.assertEqual(track.track_id, 7)
        self.assertEqual(len(catalog.tracks), 1)
        self.assertEqual({item.station_id for item in catalog.stations}, {"s1", "s2"})

    def test_create_track_reuses_station_within_tolerance(self):
        client = FakeTrackClient()
        client.stations.append(raw_station("junction", 0.0, 0.0))
        service = VirtualTrackService(client)

        track, _ = service.create_track(
            TrackDraft(alias="A-B", start=Point2D(0.005, 0.0), end=Point2D(1.0, 0.0))
        )

        self.assertEqual(track.station_start_id, "junction")
        self.assertEqual(len(client.stations), 2)

    def test_update_does_not_move_station_shared_by_other_track(self):
        client = FakeTrackClient()
        client.stations = [raw_station("a", 0, 0), raw_station("shared", 1, 0), raw_station("c", 2, 0)]
        client.tracks = [
            raw_track(1, "a", "shared", start=(0, 0), end=(1, 0)),
            raw_track(2, "shared", "c", start=(1, 0), end=(2, 0)),
        ]
        client.next_station = 4
        service = VirtualTrackService(client)
        existing = parse_virtual_track(client.tracks[0])
        assert existing is not None

        updated, _ = service.update_track(
            existing,
            TrackDraft(alias="moved", start=Point2D(0, 0), end=Point2D(1.5, 0)),
        )

        self.assertNotEqual(updated.station_end_id, "shared")
        shared = next(item for item in client.stations if item["station_id"] == "shared")
        self.assertEqual(shared["position"], {"x": 1, "y": 0})

    def test_route_validation_uses_station_ids_and_direction(self):
        tracks = (
            VirtualTrack(1, Point2D(0, 0), Point2D(1, 0), station_start_id="a", station_end_id="b"),
            VirtualTrack(2, Point2D(1, 0), Point2D(2, 0), station_start_id="b", station_end_id="c"),
        )
        catalog = TrackCatalog(tracks=tracks, stations=())
        route = StoredTrackRoute("ok", [RouteTrackRef(1), RouteTrackRef(2)])
        self.assertEqual(validate_route_topology(route, catalog), [])

        broken = StoredTrackRoute("broken", [RouteTrackRef(1, reverse=True), RouteTrackRef(2)])
        issues = validate_route_topology(broken, catalog)
        self.assertTrue(any("不一致" in issue for issue in issues))

    def test_local_store_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "routes.json")
            store = TrackLocalStore(path)
            store.set_alias("robot", 7, "入库轨道")
            store.save_route("robot", StoredTrackRoute("入库", [RouteTrackRef(7, alias="入库轨道")]))

            loaded = TrackLocalStore(path)
            self.assertEqual(loaded.aliases("robot"), {7: "入库轨道"})
            self.assertEqual(loaded.routes("robot")[0].tracks[0].track_id, 7)


if __name__ == "__main__":
    unittest.main()
