#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Prepare one continuous drawer scene from the two Holodeck 117 benchmark tasks."""

import argparse
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def keep_dresser(scene):
    """Keep the original frame and lighting, and only load assets used by the floor and dresser."""
    frame = scene.find("worldbody/frame")
    cabinets = [b for b in frame.findall("body") if b.get("name", "").startswith("chestofdrawers_")]
    if len(cabinets) != 1:
        raise ValueError("Expected one Holodeck 117 dresser")
    dresser = cabinets[0]
    frame[:] = [e for e in frame if e is dresser or e.tag in ("geom", "light")]
    floor = frame.find("geom[@name='floor']")
    floor.set("group", "2")  # Visible to the SDK's ego_view and depth passes.
    for geom in dresser.iter("geom"):
        if geom.get("group") == "1":
            geom.set("group", "2")
    floor.set("material", "DarkWoodFloors")
    names = {b.get("name") for b in dresser.iter("body")}
    contact = scene.find("contact")
    contact[:] = [p for p in contact if p.get("body1") in names and p.get("body2") in names]

    assets = scene.find("asset")
    assets.find("material[@name='DarkWoodFloors']").set("rgba", ".61 .59 .56 1")
    needed = {(key, geom.get(key)) for geom in frame.iter("geom") for key in ("material", "mesh")}
    needed.update(("texture", mat.get("texture")) for mat in assets.findall("material")
                  if ("material", mat.get("name")) in needed)
    assets[:] = [a for a in assets if (a.tag, a.get("name")) in needed]
    ET.SubElement(assets, "texture", type="skybox", builtin="gradient", rgb1=".50 .60 .69",
                  rgb2=".90 .92 .94", width="256", height="256")
    # The retained robot and dresser start at qpos0. The packed key also contains removed props.
    scene.find("keyframe/key[@name='scene_init']").attrib.pop("qpos")
    scene.find("statistic").attrib.update(center=".4 .2 .8", extent="4")


def prepare(xml_dir):
    """Keep the original opening pose and use both task criteria without resetting the drawer."""
    scene = ET.parse(xml_dir / "scene_lml_holodeck_open_drawer_117.xml").getroot()
    closing = ET.parse(xml_dir / "scene_lml_holodeck_close_drawer_117.xml")
    scene.set("model", "G1 LocoManiLab Drawer")
    scene.find("option").set("timestep", ".001")  # Match the normal G1 scene for hot switching.

    keep_dresser(scene)

    # Replace the single, latched benchmark score with two live conditions on the same slide.
    custom = scene.find("custom")
    goals = ET.Element("custom")
    joint = custom.find("text[@name='scene_task_joint']").get("data")
    tasks = [(custom, "at_least", "max_ge"), (closing.find("custom"), "at_most", "max_le")]
    for slot, (task, condition, op) in enumerate(tasks, start=1):
        if task.find("text[@name='scene_task_joint']").get("data") != joint or (
                task.find("text[@name='scene_task_condition']").get("data") != condition):
            raise ValueError("Mismatched Holodeck 117 drawer tasks")
        closed, opened, fraction, hold = task.find("numeric[@name='scene_task_success']").get("data").split()
        if float(closed) != 0 or float(opened) <= 0:
            raise ValueError("Invalid drawer travel")
        ET.SubElement(goals, "text", name=f"sim_goal_{slot}", data=f"{hold} {op} {fraction} {joint}")
    scene.remove(custom)
    scene.append(goals)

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
