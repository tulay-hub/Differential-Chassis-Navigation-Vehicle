#!/usr/bin/env python3
"""Add a ground-centered base_footprint without editing the original CAD URDF."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def prepare(root=ROOT):
    cfg = json.loads((root/"config/base_controller.json").read_text())
    model = root/"models/h7_10"
    source = next((model/"urdf").glob("*.urdf"))
    robot = ET.parse(source).getroot()
    anchor = cfg["geometry"]["original_base_to_axle_midpoint_xyz_m"]
    z_ground = anchor[2]-cfg["geometry"]["left_diameter_m"]/2
    ET.SubElement(robot, "link", name="base_footprint")
    joint = ET.SubElement(robot, "joint", name="base_footprint_to_cad_base", type="fixed")
    ET.SubElement(joint, "parent", link="base_footprint")
    ET.SubElement(joint, "child", link="base_link")
    ET.SubElement(joint, "origin", xyz=f"{-anchor[0]} {-anchor[1]} {-z_ground}", rpy="0 0 0")
    # v3 LiDAR fixed frames; retain the original CAD base_link origin.
    lidar_cfg = model/"navigation/lidar_v3_joints.json"
    if lidar_cfg.exists():
        sensor_specs = json.loads(lidar_cfg.read_text())["joints"]
        ultrasonic_cfg = model/"navigation/ultrasonic_v3_joints.json"
        if ultrasonic_cfg.exists():
            sensor_specs += json.loads(ultrasonic_cfg.read_text())["joints"]
        for spec in sensor_specs:
            if robot.find("link[@name='" + spec["child"] + "']") is None:
                ET.SubElement(robot, "link", name=spec["child"])
            if robot.find("joint[@name='" + spec["name"] + "']") is not None:
                raise ValueError("Duplicate lidar joint: " + spec["name"])
            j = ET.SubElement(robot, "joint", name=spec["name"], type="fixed")
            ET.SubElement(j, "parent", link=spec["parent"])
            ET.SubElement(j, "child", link=spec["child"])
            ET.SubElement(j, "origin", xyz=spec["xyz"], rpy=spec["rpy"])
    for mesh in robot.iter("mesh"):
        mesh.set("filename", (model/"meshes"/mesh.get("filename").split("/")[-1]).resolve().as_uri())
    out = model/"navigation/h7_10_navigation.urdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(robot)
    ET.ElementTree(robot).write(out, encoding="utf-8", xml_declaration=True)
    params = out.parent/"robot_description.yaml"
    params.write_text("/**:\n  ros__parameters:\n    robot_description: |\n"+
                      "\n".join("      "+line for line in out.read_text().splitlines())+"\n")
    print(out)
    print(params)
    return out


if __name__ == "__main__":
    prepare()
