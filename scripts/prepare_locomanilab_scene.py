#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Assemble a single-room G1 demo from the optional LocoManiLab v1 pack."""

import argparse
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

# MuJoCo body pivots (metres, wxyz). Rotate the original table tasks about the
# robot's start pose. The robot faces +Y at (0, 1.5) for the laptop and -Y at
# (+0.9, -1.5) and (-0.9, -1.5) for food and book. Lift the basket props by
# 0.7-1.9 mm from the packed poses to clear initial tabletop penetrations.
STATIONS = {
    "ithor_kitchen_open_fridge_13": [
        ("refrigerator_", "2.30 0 .875629", "1 1 -1 -1"),
    ],
    "holodeck_open_drawer_117": [
        ("chestofdrawers_", "2.34 1.78 .490518", "1 1 -1 -1"),
    ],
    "holodeck_open_laptop_117": [
        ("laptop_", ".025388 1.980420 .774781", ".70710678 .70710678 0 0"),
    ],
    "ithor_bedroom_boxed_food_into_basket_329": [
        ("receptacle_main", "1.019352 -1.90 .62036", "1 0 0 0"),
        ("item_main", ".780648 -1.90 .65922", ".70710678 0 0 -.70710678"),
    ],
    "ithor_living_room_book_into_basket_209": [
        ("basket_main", "-.7977 -1.8662 .75158", "1 0 0 0"),
        ("book_main", "-1.0977 -1.9062 .85163", ".5 -.5 .5 -.5"),
    ],
}


def initial_positions(source, qpos):
    """Read the v1 pack's scene_init in MJCF joint order, after the included G1."""
    key = source.find("keyframe/key[@name='scene_init']")
    if key is None or not key.get("qpos"):
        raise ValueError("Missing LocoManiLab scene_init positions")
    values = key.get("qpos").split()
    offset = 7 + 29 + 14  # floating base, body and Dex3
    if not qpos:
        qpos.extend(values[:offset])
    positions = {}
    for joint in source.find("worldbody").iter("joint"):
        width = {"free": 7, "ball": 4}.get(joint.get("type"), 1)
        positions[joint] = values[offset:offset + width]
        offset += width
    if offset != len(values):
        raise ValueError("Unexpected LocoManiLab scene_init layout")
    return positions


def add_station(scene, source, placements, assets, qpos):
    """Keep local joints, collision meshes and self-contact exclusions of each selected subtree."""
    initial = initial_positions(source, qpos)
    bodies = source.findall("worldbody/frame/body")
    names = set()
    needed = set()
    for prefix, position, rotation in placements:
        matches = [node for node in bodies if node.get("name", "").startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f"Expected one {prefix} body, found {len(matches)}")
        body = matches[0]
        body.attrib.update(pos=position, quat=rotation)
        # Free objects use their room pose. Hinges and sliders retain the source
        # task's initial values, including the ajar fridge and closed laptop.
        for joint in body.iter("joint"):
            qpos.extend(position.split() + rotation.split() if joint.get("type") == "free" else initial[joint])
        names.update(node.get("name") for node in body.iter("body"))
        for geom in body.iter("geom"):
            if geom.get("group") == "1":
                geom.set("group", "2")  # Visible in both the RGB and depth passes.
            for key in ("mesh", "material"):
                if key in geom.attrib:
                    needed.add((key, geom.get(key)))
        scene.find("worldbody").append(body)

    for pair in source.findall("contact/exclude"):
        if pair.get("body1") in names and pair.get("body2") in names:
            pair.attrib.pop("name", None)
            scene.find("contact").append(pair)

    # Materials can refer to textures. Keep the original relative paths in resources/xml.
    for material in source.findall("asset/material"):
        if ("material", material.get("name")) in needed and "texture" in material.attrib:
            needed.add(("texture", material.get("texture")))
    for asset in source.find("asset"):
        key = (asset.tag, asset.get("name"))
        if key not in needed:
            continue
        needed.remove(key)
        if key in assets:
            if assets[key].attrib != asset.attrib:
                raise ValueError(f"Conflicting asset {key}")
            continue
        assets[key] = asset
        scene.find("asset").append(asset)
    if needed:
        raise ValueError(f"Missing asset definitions: {sorted(needed)}")


def add_goals(scene):
    """Live conditions for the nine demo presets. Each starts with the dwell time in seconds."""
    custom = ET.SubElement(scene, "custom")

    def goal(slot, condition):
        ET.SubElement(custom, "text", name=f"sim_goal_{slot}", data=condition)

    def joints(prefix, kind, count):
        names = [joint.get("name") for body in scene.findall("worldbody/body")
                 if body.get("name", "").startswith(prefix) for joint in body.iter("joint")
                 if joint.get("type", "hinge") == kind]
        if len(names) != count:
            raise ValueError(f"Expected {count} {kind} joints for {prefix}")
        return " ".join(names)

    doors = joints("refrigerator_", "hinge", 2)
    drawers = joints("chestofdrawers_", "slide", 4)
    lid = joints("laptop_", "hinge", 1)
    # Stand in front of the doors (front edge x ~1.88 m), leaving room to settle.
    goal(1, "0.04 box pelvis world 1.47 0 .8 .40 .58 .25")
    goal(2, f"0.15 max_ge .50 {doors}")
    goal(3, f"0.15 max_le .08 {doors}")
    goal(4, f"0.15 max_ge .50 {drawers}")
    goal(5, f"0.15 max_le .08 {drawers}")
    # The laptop is open at zero, closed at the upper limit.
    goal(6, f"0.15 max_le .30 {lid}")
    goal(7, f"0.15 max_ge .90 {lid}")
    # Local coordinates follow the baskets even when they move.
    goal(8, "0.4 box item_main receptacle_main 0 0 .065 .105 .080 .055")
    goal(9, "0.4 box book_main basket_main 0 0 .080 .123 .092 .076")


def prepare(xml_dir):
    """Write only a complete, changed MJCF. No model assets or benchmark resets are copied."""
    scene = ET.parse(xml_dir / "locomanilab_room.xml").getroot()
    assets = {}
    qpos = []
    for task, placements in STATIONS.items():
        source = ET.parse(xml_dir / f"scene_lml_{task}.xml")
        add_station(scene, source, placements, assets, qpos)
    ET.SubElement(ET.SubElement(scene, "keyframe"), "key", name="scene_init", qpos=" ".join(qpos))
    add_goals(scene)
    target = xml_dir / "scene_locomanilab.xml"
    content = ET.tostring(scene, encoding="utf-8")
    if target.is_file() and target.read_bytes() == content:
        return
    with tempfile.TemporaryDirectory(dir=xml_dir) as work:
        tmp = Path(work) / target.name
        tmp.write_bytes(content)
        tmp.replace(target)


def main():
    """Build the scene beside the source MJCFs for use by driver_runtime."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml_dir", type=Path)
    args = parser.parse_args()
    try:
        prepare(args.xml_dir)
    except (ET.ParseError, OSError, ValueError) as error:
        parser.exit(1, f"无法装配 LocoManiLab 移动操作场景。{error}\n"
                       "请检查机型目录并运行 download_scenes_g1.sh locomanilab。\n")


if __name__ == "__main__":
    main()
