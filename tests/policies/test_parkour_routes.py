#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check the ten local parkour fixtures against the four operator actions."""

from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

import numpy as np
import yaml

ROBOT = Path(__file__).resolve().parents[2]
SCENE = ROBOT / "resources/xml/scene_parkour.xml"
REGRESSION = Path(__file__).resolve().with_name("parkour_regression.xml")


class ParkourRoutesTest(unittest.TestCase):
    def test_default_scene_with_one_platform_and_guide(self):
        scene = ET.parse(SCENE)
        fixture = ET.parse(REGRESSION)
        self.assertEqual([node.get("file") for node in scene.findall("include")], ["scene.xml"])
        self.assertIsNone(scene.find("visual"))
        self.assertIsNone(scene.find("statistic"))
        self.assertFalse(scene.findall(".//site"))
        self.assertCountEqual([g.get("name") for g in scene.findall(".//geom")],
                              ["station_4_table", "platform_guide"])
        frame = scene.find("worldbody/frame")
        terrain = ET.parse(REGRESSION.with_name("parkour_terrain.xml"))
        platform = frame.find("geom[@name='station_4_table']")
        self.assertEqual(platform.attrib, terrain.find(".//geom[@name='station_4_table']").attrib)
        self.assertEqual(len(fixture.findall(".//site")), 20)
        guide = scene.find("worldbody/geom[@name='platform_guide']")
        self.assertEqual(guide.get("group"), "1")
        self.assertEqual((guide.get("contype"), guide.get("conaffinity")), ("0", "0"))

        def marker(route, kind):
            site = fixture.find(f".//site[@name='route_{route:02d}_{kind}']")
            return np.fromstring(site.attrib["pos"], sep=" ")[:2]

        yaw = float(frame.attrib["euler"].split()[2])
        rotation = np.array([[np.cos(yaw), -np.sin(yaw)], [np.sin(yaw), np.cos(yaw)]])
        offset = np.fromstring(frame.attrib["pos"], sep=" ")[:2]
        np.testing.assert_allclose(rotation @ marker(8, "start") + offset, 0, atol=1e-5)
        np.testing.assert_allclose(rotation @ marker(8, "heading") + offset, [.22, 0], atol=1e-5)
        np.testing.assert_allclose(np.fromstring(guide.attrib["pos"], sep=" ")[:2], 0)
        np.testing.assert_allclose(np.fromstring(guide.get("euler", "0 0 0"), sep=" "), 0)

    def test_platform_contacts_are_isolated(self):
        robot = ET.parse(SCENE.with_name("g1_29dof_rev_1_0.xml"))
        contact = robot.find("default/default[@class='parkour_contact']/geom")
        self.assertEqual((contact.get("contype"), contact.get("conaffinity")), ("0", "2"))
        self.assertEqual((contact.get("group"), contact.get("density")), ("3", "0"))
        self.assertEqual(contact.get("type"), "capsule")
        self.assertEqual(len(robot.findall(".//geom[@class='parkour_contact']")), 29)
        for side in ("left", "right"):
            palm = robot.find(f".//body[@name='{side}_wrist_yaw_link']/geom[@class='parkour_contact']")
            np.testing.assert_allclose(np.fromstring(palm.attrib["size"], sep=" "), [.05, .025])
            np.testing.assert_allclose(np.fromstring(palm.attrib["pos"], sep=" "), [.075, 0, 0])

        # Bit 2 must not activate the extra shapes on floors, stairs or the robot itself.
        for path in [*SCENE.parent.glob("*.xml"), REGRESSION, REGRESSION.with_name("parkour_terrain.xml")]:
            for geom in ET.parse(path).findall(".//geom"):
                if geom.get("name") in ("station_2_table", "station_4_table"):
                    self.assertEqual((geom.get("contype"), geom.get("conaffinity")), ("2", "0"))
                else:
                    self.assertFalse(int(geom.get("contype", "1")) & 2, (path, geom.attrib))

    def test_routes_match_operator_actions(self):
        cfg = yaml.safe_load((ROBOT / "config/g1.yaml").read_text())
        mode = cfg["rl_policy"]["onnx_infer"]["policies"]["parkour"]["policy_actions"]
        stations = {"run_00": (0, 1, 5, 9), "run_06": (6, 2), "run_07": (7, 3), "run_08": (8, 4)}
        self.assertEqual(set(mode["action_names"]), set(stations))
        scene = ET.parse(REGRESSION)
        for action, numbers in stations.items():
            with np.load(ROBOT / mode["actions"][action]["reference_file"]) as source:
                reference = source["reference"]
            for number in numbers:
                with self.subTest(action=action, station=number):
                    name = f"route_{number:02d}"
                    for marker in ("start", "heading"):
                        self.assertIsNotNone(scene.find(f".//site[@name='{name}_{marker}']"))
                    with np.load(ROBOT / "policy/instinctmj" / (name + ".npz")) as source:
                        motion = source["reference"]
                    # 29 joint positions, 29 velocities, torso XYZ, then the torso quaternion.
                    np.testing.assert_array_equal(motion[:, :58], reference[:, :58])
                    np.testing.assert_array_equal(motion[:, 60:], reference[:, 60:])
                    translation = motion[:, 58:60].astype(float) - reference[:, 58:60]
                    np.testing.assert_allclose(translation - translation[0], 0, atol=2e-6)


if __name__ == "__main__":
    unittest.main()
