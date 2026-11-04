import os
import sys
import tempfile
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from virtual_wall import (
    VirtualWallLocalStore,
    VirtualWallService,
    WallConflictError,
    WallDraft,
    WallLocalRecord,
    WallPoint,
    build_wall_payload,
    endpoint_from_angle,
    parse_virtual_wall,
    wall_store_key,
)


def raw_wall(wall_id, start=(0.0, 0.0), end=(1.0, 0.0)):
    return {
        "id": wall_id,
        "start": {"x": start[0], "y": start[1]},
        "end": {"x": end[0], "y": end[1]},
    }


class FakeWallClient:
    def __init__(self):
        self.walls = []
        self.next_id = 1
        self.raise_after_create = False

    def get_virtual_walls(self):
        return [
            {"id": item["id"], "start": dict(item["start"]), "end": dict(item["end"])}
            for item in self.walls
        ]

    def create_virtual_walls(self, payload):
        for item in payload:
            wall = {"id": self.next_id, "start": dict(item["start"]), "end": dict(item["end"])}
            self.next_id += 1
            self.walls.append(wall)
        if self.raise_after_create:
            raise TimeoutError("response timed out")
        return True

    def update_virtual_walls(self, payload):
        for item in payload:
            self.walls = [wall for wall in self.walls if wall["id"] != item["id"]]
            self.walls.append(
                {"id": item["id"], "start": dict(item["start"]), "end": dict(item["end"])}
            )
        return True

    def delete_virtual_wall(self, wall_id):
        self.walls = [wall for wall in self.walls if wall["id"] != wall_id]
        return True

    def clear_virtual_walls(self):
        self.walls = []
        return True


class VirtualWallTests(unittest.TestCase):
    def test_parse_build_and_polar_endpoint(self):
        wall = parse_virtual_wall(raw_wall(7, start=(1.0, 2.0), end=(1.0, 3.0)))
        self.assertIsNotNone(wall)
        assert wall is not None
        self.assertEqual(wall.wall_id, 7)
        self.assertAlmostEqual(wall.length, 1.0)

        draft = WallDraft("展区边界", WallPoint(1.0, 2.0), WallPoint(1.0, 3.0))
        self.assertEqual(
            build_wall_payload(draft),
            {"start": {"x": 1.0, "y": 2.0}, "end": {"x": 1.0, "y": 3.0}},
        )
        endpoint = endpoint_from_angle(WallPoint(1.0, 2.0), 90.0, 2.0)
        self.assertAlmostEqual(endpoint.x, 1.0)
        self.assertAlmostEqual(endpoint.y, 4.0)

    def test_create_associates_backend_generated_id(self):
        client = FakeWallClient()
        wall, catalog = VirtualWallService(client).create_wall(
            WallDraft("墙1", WallPoint(0.0, 0.0), WallPoint(2.0, 0.0))
        )

        self.assertEqual(wall.wall_id, 1)
        self.assertEqual(catalog.walls, (wall,))

    def test_create_reconciles_timeout_after_backend_commit(self):
        client = FakeWallClient()
        client.raise_after_create = True

        wall, catalog = VirtualWallService(client).create_wall(
            WallDraft("墙1", WallPoint(0.0, 0.0), WallPoint(2.0, 0.0))
        )

        self.assertEqual(wall.wall_id, 1)
        self.assertEqual(len(catalog.walls), 1)

    def test_update_rejects_external_change(self):
        client = FakeWallClient()
        client.walls = [raw_wall(3)]
        service = VirtualWallService(client)
        baseline = service.refresh().wall_by_id(3)
        assert baseline is not None
        client.walls = [raw_wall(3, end=(4.0, 0.0))]

        with self.assertRaisesRegex(WallConflictError, "外部修改"):
            service.update_wall(
                baseline,
                WallDraft("修改", WallPoint(0.0, 0.0), WallPoint(2.0, 0.0)),
            )

    def test_update_delete_and_clear_are_verified_by_readback(self):
        client = FakeWallClient()
        client.walls = [raw_wall(1), raw_wall(2, start=(0.0, 1.0), end=(1.0, 1.0))]
        service = VirtualWallService(client)
        first = service.refresh().wall_by_id(1)
        assert first is not None

        updated, catalog = service.update_wall(
            first,
            WallDraft("修改", WallPoint(0.0, 0.0), WallPoint(3.0, 0.0)),
        )
        self.assertAlmostEqual(updated.end.x, 3.0)
        catalog = service.delete_wall(updated)
        self.assertIsNone(catalog.wall_by_id(1))
        self.assertEqual(service.clear_walls().walls, ())

    def test_local_records_are_isolated_by_robot_endpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "virtual_walls.json")
            store = VirtualWallLocalStore(path)
            first_key = wall_store_key("192.168.11.7", "1448")
            second_key = wall_store_key("10.160.128.181", "1448")
            store.set_record(first_key, 1, WallLocalRecord("入口", "poi-a", "poi-b"))
            store.set_record(second_key, 1, WallLocalRecord("出口"))

            loaded = VirtualWallLocalStore(path)
            self.assertEqual(loaded.records(first_key)[1].start_poi_id, "poi-a")
            self.assertEqual(loaded.records(second_key)[1].alias, "出口")


if __name__ == "__main__":
    unittest.main()
