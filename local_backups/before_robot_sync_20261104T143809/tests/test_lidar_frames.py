import struct
import unittest

from car_base.lidar_frames import pointcloud_frame_id


def fixture(frame, endian="<"):
    encoded = frame.encode()+b"\0"
    prefix = (b"\x00\x01\x00\x00" if endian == "<" else b"\x00\x00\x00\x00")
    stamp = struct.pack(endian+"iI", 123, 456)
    field = struct.pack(endian+"I", len(encoded))+encoded
    return prefix+stamp+field+bytes(-(16+len(encoded)) % 4)+bytes(range(256))


class FrameRelayTest(unittest.TestCase):
    def test_both_endians_and_every_string_alignment(self):
        for endian in ("<", ">"):
            for before in ("", "x", "xy", "xyz", "livox_frame"):
                for after in ("a", "ab", "abc", "abcd", "lidar_front_left_scan", "雷达"):
                    with self.subTest(endian=endian, before=before, after=after):
                        self.assertEqual(pointcloud_frame_id(fixture(before, endian), after), fixture(after, endian))

    def test_unchanged_frame_returns_original_buffer(self):
        data = fixture("lidar_rear_right_scan")
        self.assertIs(pointcloud_frame_id(data, "lidar_rear_right_scan"), data)

    def test_rejects_truncated_or_unsupported_messages(self):
        valid = fixture("livox_frame")
        for malformed in (b"", valid[:19], b"\x00\x03"+valid[2:],
                          valid[:12]+struct.pack("<I", 999999)+valid[16:],
                          valid[:27]+b"X"+valid[28:]):
            with self.subTest(malformed=malformed[:20]):
                with self.assertRaises(ValueError):
                    pointcloud_frame_id(malformed, "lidar_front_left_scan")

    def test_rejects_invalid_frame_names(self):
        for frame in ("", None, "x\0y"):
            with self.assertRaises(ValueError):
                pointcloud_frame_id(fixture("livox_frame"), frame)


if __name__ == "__main__":
    unittest.main()
