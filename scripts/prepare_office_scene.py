#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Compose the continuous G1 office from the SDK map and the optional LocoManiLab v1 pack."""

import argparse
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

# Body origins are the asset pivots, in office world coordinates (metres, wxyz).
# The original desks are 0.755 m high. Floor 2 starts at 4.62 m.
STATIONS = {
    "ithor_kitchen_open_fridge_13": [
        ("refrigerator_", "0 2.33 .875629", "1 1 0 0"),
    ],
    "holodeck_open_drawer_117": [
        ("chestofdrawers_", "-2.48 2.40 .490518", "1 1 0 0"),
    ],
    "ithor_bedroom_boxed_food_into_basket_329": [
        ("receptacle_main", "-.68 -4.68 .759", "1 0 0 0"),
        ("item_main", "-.34 -4.64 .798", "1 0 0 -1"),
    ],
    "ithor_kitchen_cup_to_sink_13": [
        ("cup_main", "-3 -4.64 .814", "1 0 0 0"),
    ],
    "ithor_bathroom_open_lower_drawer_415": [
        ("chestofdrawers_", "-.5 2.53 5.1958", "1 1 0 0"),
    ],
    "holodeck_open_laptop_117": [
        ("laptop_", "-.5 -4.73 5.451", "0 0 1 1"),
    ],
    "ithor_living_room_book_into_basket_209": [
        ("basket_main", "-3.2 -4.71 5.378", "1 0 0 0"),
        ("book_main", "-2.82 -4.66 5.478", "1 -1 0 0"),
    ],
}


def add_station(scene, source, placements, assets):
    """Keep local joints, collision meshes and self-contact exclusions of each selected subtree."""
    bodies = source.findall("worldbody/frame/body")
    names = set()
    needed = set()
    for prefix, position, rotation in placements:
        matches = [node for node in bodies if node.get("name", "").startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f"Expected one {prefix} body, found {len(matches)}")
        body = matches[0]
        body.attrib.update(pos=position, quat=rotation)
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


def prepare(xml_dir):
    """Write only a complete, changed MJCF. No model assets or benchmark resets are copied."""
    scene = ET.parse(xml_dir / "scene_office.xml").getroot()
    scene.set("model", "G1 office mobile manipulation")
    scene.find("include").set("file", "g1_29dof_dex3_rev_1_0.xml")
    scene.find("worldbody/light").set("castshadow", "false")  # Fill the lower floor under the slab.
    scene.find("compiler").set("inertiagrouprange", "3 3")
    scene.find("default/default[@class='office_static']/geom").set("group", "2")
    ET.SubElement(scene, "option", cone="elliptic", impratio="20")
    ET.SubElement(scene, "include", file="office_interior.xml")
    ET.SubElement(scene, "contact")
    assets = {}
    for task, placements in STATIONS.items():
        source = ET.parse(xml_dir / f"scene_lml_{task}.xml")
        add_station(scene, source, placements, assets)
    target = xml_dir / "scene_office_manipulation.xml"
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
        parser.exit(1, f"无法装配两层移动操作办公室。{error}\n"
                       "请检查机型目录并运行 download_scenes_g1.sh locomanilab。\n")


if __name__ == "__main__":
    main()
