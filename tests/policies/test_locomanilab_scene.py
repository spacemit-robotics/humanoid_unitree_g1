#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check the separate G1 scenes and object contacts offline with the optional scene pack and MuJoCo 3.4."""

import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np
import yaml


def load(path):
    """Load the default pose without a viewer."""
    model = mj.MjModel.from_xml_path(str(path))
    data = mj.MjData(model)
    mj.mj_forward(model, data)
    return model, data


def check_scenes(xml, model):
    """The two-floor office remains independent of the task pack and Dex3."""
    plain, _ = load(xml / "scene_office.xml")
    assert plain.nu == 29 and model.nu == 43
    for name in ("head_camera", "rgbd_camera", "instinct_camera"):
        assert model.camera(name).id >= 0
    stairs = [plain.geom(i).name for i in range(plain.ngeom)
              if plain.geom(i).name.startswith(("tread_", "landing_", "upper_"))]
    assert len(stairs) == 28 + 2 + 4
    assert all(model.geom(i).name not in stairs for i in range(model.ngeom))
    assert model.opt.timestep == .001
    assert model.geom("floor").group[0] == 2


def check_drawer(xml, model, data, presets):
    """The two buttons must operate the same joint from one uninterrupted initial scene."""
    scene = ET.parse(xml / "scene_locomanilab.xml")
    furniture = scene.findall("worldbody/frame/body")
    assert len(furniture) == 1 and furniture[0].get("name").startswith("chestofdrawers_")
    goals = {e.get("name"): e.get("data") for e in scene.findall("custom/text")}
    assert set(goals) == {"sim_goal_1", "sim_goal_2"}
    assert not scene.findall("custom/numeric")
    assert [p["key"] for p in presets] == ["open_drawer", "close_drawer"]
    mj.mj_resetDataKeyframe(model, data, model.key("scene_init").id)
    mj.mj_forward(model, data)
    target = None
    for preset in presets:
        op = "max_ge" if preset["key"] == "open_drawer" else "max_le"
        path = xml / f"scene_lml_holodeck_{preset['key']}_117.xml"
        task = ET.parse(path).find("custom")
        assert preset["instruction"] == task.find("text[@name='scene_task']").get("data")
        name = task.find("text[@name='scene_task_joint']").get("data")
        assert target is None or name == target
        target = name
        lo, hi, threshold, hold = task.find("numeric[@name='scene_task_success']").get("data").split()
        assert goals[f"sim_goal_{preset['sim_goal']}"] == f"{hold} {op} {threshold} {name}"
        joint = model.joint(name)
        assert joint.type[0] == mj.mjtJoint.mjJNT_SLIDE
        np.testing.assert_allclose(joint.range, [float(lo), float(hi)])
        source, start = load(path)
        mj.mj_resetDataKeyframe(source, start, source.key("scene_init").id)
        mj.mj_forward(source, start)
        # The original close task starts open. Never import that keyframe into the continuous demo.
        address = joint.qposadr[0]
        assert data.qpos[address] == 0
        assert np.isclose(start.qpos[source.joint(name).qposadr[0]], float(lo if op == "max_ge" else hi))
        if op == "max_ge":
            # Compare by name because the deleted desk and props occupied qpos slots.
            assert model.nq == 7 + 29 + 14 + 8  # Floating base, body, Dex3, dresser.
            np.testing.assert_allclose(data.qpos[:50], start.qpos[:50])
            for i in range(model.njnt):
                name = model.joint(i).name
                if name.startswith("chestofdrawers_"):
                    np.testing.assert_allclose(data.joint(name).qpos, start.joint(name).qpos)
                    np.testing.assert_allclose(data.joint(name).xanchor, start.joint(name).xanchor)
                    np.testing.assert_allclose(data.joint(name).xaxis, start.joint(name).xaxis)
        np.testing.assert_allclose(data.camera("head_camera").xpos, start.camera("head_camera").xpos)
        np.testing.assert_allclose(data.camera("head_camera").xmat, start.camera("head_camera").xmat)
        del source, start

    # Check spawn clearance, then test the furniture alone. Frozen, outstretched hands in the
    # scene_init keyframe would block the slide, just as they do in the benchmark asset.
    body = model.jnt_bodyid[joint.id]
    assert all(c.dist > -.001 for c in data.contact if body in model.geom_bodyid[c.geom])
    data.qpos[0] -= .6
    neighbours = [model.jnt_qposadr[i] for i in range(model.njnt) if i != joint.id and
                  model.jnt_type[i] == mj.mjtJoint.mjJNT_SLIDE and model.joint(i).name.startswith("chestofdrawers_")]
    assert len(neighbours) == 3
    for _ in range(2):
        for fraction in np.abs(np.linspace(-1, 1, 41)):
            data.qpos[address] = (1 - fraction) * joint.range[1]
            mj.mj_forward(model, data)
            assert not np.any(data.qpos[neighbours])
            for contact in data.contact:
                if body in model.geom_bodyid[contact.geom]:
                    assert contact.dist > -.001, (target, contact.dist)


def main():
    """Build and verify the same MJCF used by the simulation launcher."""
    machine = Path(__file__).resolve().parents[2]
    xml = machine / "resources/xml"
    manifest = json.loads((machine / "resources/scenes/locomanilab/manifest.json").read_text())
    prompts = {t["xml"]: t["prompt"] for t in manifest["tasks"]}
    config = yaml.safe_load((machine / "config/g1.yaml").read_text())
    for preset in config["motion_planners"]["gr00t"]["command"]["presets"]:
        key = preset["key"]
        assert preset["instruction"] == prompts[f"scene_lml_holodeck_{key}_117.xml"]
    subprocess.run([sys.executable, str(machine / "scripts/prepare_locomanilab_scene.py"), str(xml)], check=True)
    model, data = load(xml / "scene_locomanilab.xml")
    check_scenes(xml, model)
    check_drawer(xml, model, data, config["motion_planners"]["gr00t"]["command"]["presets"])
    print("PASS independent office, matching Holodeck 117 poses, two live goals and full travel of the target drawer")


if __name__ == "__main__":
    main()
