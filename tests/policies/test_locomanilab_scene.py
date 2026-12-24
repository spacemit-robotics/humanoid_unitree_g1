#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check the separate G1 scenes and object contacts offline with the optional scene pack and MuJoCo 3.4."""

import json
from pathlib import Path
import subprocess
import sys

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


def check_furniture(model, data):
    """Sweep individual doors, drawers and lid, then let all tabletop props settle together."""
    root = model.body("pelvis").id
    free = []
    moving = []
    for joint in range(model.njnt):
        body = model.body_rootid[model.jnt_bodyid[joint]]
        if body == root:
            continue
        if model.jnt_type[joint] == mj.mjtJoint.mjJNT_FREE:
            free.append(body)
        else:
            moving.append(joint)
    assert len(free) == 5 and len(moving) == 14, (len(free), len(moving))
    for joint in moving:
        address = model.jnt_qposadr[joint]
        for position in np.linspace(*model.jnt_range[joint], 11):
            data.qpos[address] = position
            mj.mj_forward(model, data)
            assert all(c.dist > -0.001 for c in data.contact), model.joint(joint).name
        data.qpos[address] = model.qpos0[address]

    mj.mj_forward(model, data)
    start = data.xpos[free].copy()
    # Hold only the G1 at the spawn while gravity acts on the objects.
    robot = model.body_rootid[model.jnt_bodyid] == root
    qend = model.jnt_qposadr[~robot].min()
    vend = model.jnt_dofadr[~robot].min()
    for _ in range(round(3 / model.opt.timestep)):
        data.qpos[:qend] = model.qpos0[:qend]
        data.qvel[:vend] = 0
        mj.mj_step(model, data)
    np.testing.assert_allclose(data.xpos[free], start, atol=.005)
    assert np.max(np.abs(data.qvel[vend:])) < .01
    supported = {model.body_rootid[model.geom_bodyid[g]] for contact in data.contact for g in contact.geom}
    assert set(free) <= supported


def main():
    """Build and verify the same MJCF used by the simulation launcher."""
    machine = Path(__file__).resolve().parents[2]
    xml = machine / "resources/xml"
    manifest = json.loads((machine / "resources/scenes/locomanilab/manifest.json").read_text())
    prompts = {t["prompt"] for t in manifest["tasks"]}
    config = yaml.safe_load((machine / "config/g1.yaml").read_text())
    for preset in config["motion_planners"]["gr00t"]["command"]["presets"]:
        assert preset["instruction"] in prompts, preset["key"]
    subprocess.run([sys.executable, str(machine / "scripts/prepare_locomanilab_scene.py"), str(xml)], check=True)
    model, data = load(xml / "scene_locomanilab.xml")
    check_scenes(xml, model)
    check_furniture(model, data)
    print("PASS separate office, G1 cameras, furniture travel and five stable tabletop objects")


if __name__ == "__main__":
    main()
