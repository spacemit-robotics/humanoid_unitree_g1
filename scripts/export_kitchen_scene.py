#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Export a LocoManiLab kitchen task as a MuJoCo scene for the G1 with Dex3 hands.

The task is instantiated from a LocoManiLab checkout. Its MJCF is taken over with the
benchmark's robot replaced by the SDK robot model, and two things are written into
this package:

    resources/xml/scene_<name>.xml   the scene, with the robot at the origin facing +X,
                                     the initial state of the scene (keyframe scene_init)
                                     and the task's success condition (custom fields scene_task*)
    resources/scenes/<name>/         meshes and textures of the scene

Run it with a Python environment in which the LocoManiLab simulation works (mujoco,
robosuite and robocasa of the checkout):

    python export_kitchen_scene.py --locomanilab /path/to/LocoManiLab
"""

import argparse
import os
from pathlib import Path
import shutil
import sys
import xml.etree.ElementTree as ET

import numpy as np

PACKAGE = Path(__file__).resolve().parents[1]
ROBOT_PREFIXES = ("robot0_", "gripper0_", "mobilebase0_")
ROBOT_HELPER_BODIES = ("left_eef_target", "right_eef_target")
# Collision geoms of the scene move from group 0 to this group, which viewers hide by default.
COLLISION_GROUP = "3"
ASSET_ROOT = "external/humanoid_benchmark/robocasa/models/assets"


def load_task(checkout, env_name, scene_id):
    """Instantiate the LocoManiLab task without loading a tracking policy."""
    for relative in ("external/humanoid_benchmark/robosuite_src", "external/humanoid_benchmark",
                     "external/g1_backend", "src"):
        sys.path.insert(0, str(checkout / relative))
    os.environ.setdefault("MUJOCO_GL", "egl")
    os.environ.setdefault("PYOPENGL_PLATFORM", "egl")
    from g1_bridge.config import config_path
    from locomanilab.runtime import sim_client
    from robocasa.g1_host.bridge import G1BridgeComposite
    from robosuite.controllers.composite.composite_controller import register_composite_controller
    from robosuite.controllers.composite.composite_controller_factory import load_composite_controller_config

    @register_composite_controller
    class SceneOnly(G1BridgeComposite):
        """The benchmark robot without its tracking policy: only the scene is exported."""

        name = "G1_SCENE_ONLY"

        def load_controller_config(self, part_controller_config, composite_controller_specific_config=None):
            self._init_robosuite_state(part_controller_config)
            self._build_mappings()

        def reset(self):
            pass

        def run_controller(self, enabled_parts):
            return {}

    arguments = sim_client.parse_args(["--env", env_name, "--scene-id", str(scene_id), "--fixed-scene"])
    controller = load_composite_controller_config(controller=str(config_path("sonic")))
    controller["type"] = SceneOnly.name
    environment = sim_client.make_env(arguments, controller)
    environment.reset()
    return environment


def is_robot(name):
    return bool(name) and (name.startswith(ROBOT_PREFIXES) or name in ROBOT_HELPER_BODIES)


def numbers(values):
    return " ".join(f"{value:.9g}" for value in values)


def inverse_placement(mujoco, environment):
    """Pose of the task world in the frame the benchmark robot stands in after the task's reset.

    The frame sits on the floor below the robot's floating base and follows its heading.
    """
    model = environment.sim.model._model
    data = environment.sim.data._data
    bases = [joint for joint in range(model.njnt) if model.jnt_type[joint] == mujoco.mjtJoint.mjJNT_FREE and
             is_robot(mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, joint))]
    if len(bases) != 1:
        raise RuntimeError("expected exactly one floating base on the benchmark robot")
    pose = data.qpos[model.jnt_qposadr[bases[0]]:model.jnt_qposadr[bases[0]] + 7]
    w, x, y, z = pose[3:]
    if max(abs(x), abs(y)) > 1e-3:
        raise RuntimeError("the benchmark robot is expected to stand upright after reset")
    yaw = np.arctan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
    inverse_quaternion = np.array([np.cos(yaw / 2.0), 0.0, 0.0, -np.sin(yaw / 2.0)])
    inverse_position = np.zeros(3)
    mujoco.mju_rotVecQuat(inverse_position, np.array([-pose[0], -pose[1], 0.0]), inverse_quaternion)
    return inverse_position, inverse_quaternion


def copy_assets(source_assets, checkout, scene_dir, scene_name):
    """Copy the scene's mesh and texture files and return the asset element of the new scene."""
    asset_root = (checkout / ASSET_ROOT).resolve()
    assets = ET.Element("asset")
    copied = {}
    total_bytes = 0
    for element in source_assets:
        if is_robot(element.get("name")):
            continue
        entry = ET.SubElement(assets, element.tag, dict(element.attrib))
        source = element.get("file")
        if source is None:
            continue
        source = Path(os.path.normpath(source))
        try:
            relative = source.resolve().relative_to(asset_root)
        except ValueError:
            relative = Path("other") / source.name
        relative = Path(str(relative).replace(" ", "_"))
        if copied.setdefault(relative, source) != source:
            raise RuntimeError(f"two asset files map to {relative}")
        target = scene_dir / relative
        if not target.is_file() or target.stat().st_size != source.stat().st_size:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        total_bytes += source.stat().st_size
        # Mesh and texture files are both given relative to resources/xml (the compiler's
        # meshdir of the robot model is ../meshes, one level below resources as well).
        entry.set("file", f"../scenes/{scene_name}/{relative.as_posix()}")
    return assets, len(copied), total_bytes


def build_scene(mujoco, environment, checkout, name, robot_model):
    """Write the scene without its initial keyframe and return what the keyframe needs."""
    source = ET.fromstring(environment.model.get_xml())
    world = source.find("worldbody")
    frame_position, frame_quaternion = inverse_placement(mujoco, environment)

    scene_dir = PACKAGE / "resources/scenes" / name
    scene_dir.mkdir(parents=True, exist_ok=True)
    assets, file_count, total_bytes = copy_assets(source.find("asset"), checkout, scene_dir, name)

    frame = ET.Element("frame", {"pos": numbers(frame_position), "quat": numbers(frame_quaternion)})
    for child in world:
        if child.tag == "body" and is_robot(child.get("name")):
            continue
        frame.append(child)
    for geom in frame.iter("geom"):
        if geom.get("group", "0") == "0":
            geom.set("group", COLLISION_GROUP)

    compiled = environment.sim.model._model
    center = np.zeros(3)
    mujoco.mju_rotVecQuat(center, compiled.stat.center, frame_quaternion)
    center += frame_position

    scene = ET.Element("mujoco", {"model": f"g1 {name} scene"})
    compiler = dict(source.find("compiler").attrib)
    compiler.update(meshdir="../meshes", inertiagrouprange=f"{COLLISION_GROUP} {COLLISION_GROUP}")
    ET.SubElement(scene, "compiler", compiler)
    ET.SubElement(scene, "include", {"file": robot_model})
    # The time step comes from simulation.mujoco.sim_dt and the integrator from the robot model.
    option = {key: value for key, value in source.find("option").attrib.items() if key != "timestep"}
    ET.SubElement(scene, "option", option)
    if source.find("size") is not None:
        scene.append(source.find("size"))
    # Rendering distances and shadows scale with these; the robot model carries its own values.
    ET.SubElement(scene, "statistic", {"extent": f"{compiled.stat.extent:.6g}", "center": numbers(center),
                                       "meansize": f"{compiled.stat.meansize:.6g}"})
    if source.find("visual") is not None:
        scene.append(source.find("visual"))
    scene.append(assets)
    ET.SubElement(scene, "worldbody").append(frame)
    contact = ET.SubElement(scene, "contact")
    for pair in source.find("contact") if source.find("contact") is not None else ():
        if not any(is_robot(pair.get(key)) for key in ("body1", "body2", "geom1", "geom2")):
            contact.append(pair)
    equality = source.find("equality")
    if equality is not None and len(equality):
        # Fixed-base tasks enable body-to-world welds only after reset. Express the
        # new robot-relative world frame in the welded body's local coordinates.
        world_pos = np.zeros(3)
        world_quat = np.zeros(4)
        mujoco.mju_negPose(world_pos, world_quat, frame_position, frame_quaternion)
        for weld in equality:
            if weld.tag != "weld" or weld.get("body2") or not weld.get("body1"):
                raise RuntimeError("only body-to-world weld constraints can be exported")
            index = compiled.equality(weld.get("name")).id
            rel = compiled.eq_data[index]
            pose = np.zeros(7)
            mujoco.mju_mulPose(pose[:3], pose[3:], rel[3:6], rel[6:10], world_pos, world_quat)
            weld.set("relpose", numbers(pose))
            weld.set("active", "true" if environment.sim.data.eq_active[index] else "false")
        scene.append(equality)
    if source.find("tendon") is not None and len(source.find("tendon")):
        raise RuntimeError("the task has tendon constraints, which this export does not carry over")
    return scene, frame_position, frame_quaternion, file_count, total_bytes


def write_scene(scene, path, header):
    ET.indent(scene, space="  ")
    path.write_text(f"<!--\n{header}\n-->\n" + ET.tostring(scene, encoding="unicode") + "\n")


def initial_keyframe(mujoco, environment, scene_path, frame_position, frame_quaternion):
    """The scene joints as the task leaves them after reset, expressed in the exported scene."""
    source_model = environment.sim.model._model
    source_data = environment.sim.data._data
    model = mujoco.MjModel.from_xml_path(str(scene_path))
    qpos = model.qpos0.copy()
    widths = {mujoco.mjtJoint.mjJNT_FREE: 7, mujoco.mjtJoint.mjJNT_BALL: 4,
              mujoco.mjtJoint.mjJNT_SLIDE: 1, mujoco.mjtJoint.mjJNT_HINGE: 1}
    count = 0
    for joint in range(source_model.njnt):
        joint_name = mujoco.mj_id2name(source_model, mujoco.mjtObj.mjOBJ_JOINT, joint)
        if is_robot(joint_name):
            continue
        target = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, joint_name) if joint_name else -1
        if target < 0 or model.jnt_type[target] != source_model.jnt_type[joint]:
            raise RuntimeError(f"scene joint {joint_name} is missing from the exported scene")
        width = widths[mujoco.mjtJoint(source_model.jnt_type[joint])]
        value = source_data.qpos[source_model.jnt_qposadr[joint]:source_model.jnt_qposadr[joint] + width].copy()
        if width == 7:
            position = np.zeros(3)
            mujoco.mju_rotVecQuat(position, value[:3], frame_quaternion)
            quaternion = np.zeros(4)
            mujoco.mju_mulQuat(quaternion, frame_quaternion, value[3:])
            value = np.concatenate([position + frame_position, quaternion])
        qpos[model.jnt_qposadr[target]:model.jnt_qposadr[target] + width] = value
        count += 1
    return qpos, count, model


def task_fields(environment):
    """The custom fields that describe the task to the simulation; empty unless it is an articulation task."""
    custom = ET.Element("custom")
    joint = getattr(environment, "target_semantic_joint", None)
    if joint is None:
        return custom
    closing = environment.BEHAVIOR == "close"
    fraction = environment.SUCCESS_CLOSE_FRACTION if closing else environment.SUCCESS_OPEN_FRACTION
    hold_time = environment.HOLD_STEPS / environment.control_freq
    ET.SubElement(custom, "text", {"name": "scene_task", "data": environment.get_ep_meta().get("lang", joint.name)})
    ET.SubElement(custom, "text", {"name": "scene_task_joint", "data": joint.name})
    ET.SubElement(custom, "text", {"name": "scene_task_condition", "data": "at_most" if closing else "at_least"})
    # closed, open, fraction, hold_time: done once (position - closed) / (open - closed) has stayed
    # past the fraction for hold_time seconds.
    ET.SubElement(custom, "numeric", {"name": "scene_task_success", "data": numbers(
        [float(joint.closed_qpos), float(joint.open_qpos), float(fraction), hold_time])})
    return custom


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--locomanilab", type=Path, required=True, help="LocoManiLab checkout")
    parser.add_argument("--env", default="IThorKitchenOpenFridge", help="task environment")
    parser.add_argument("--scene-id", type=int, default=13, help="scene of the task")
    parser.add_argument("--name", default="kitchen", help="scene name: resources/xml/scene_<name>.xml")
    parser.add_argument("--robot-model", default="g1_29dof_dex3_rev_1_0.xml",
                        help="robot model in resources/xml that the scene includes")
    arguments = parser.parse_args()
    checkout = arguments.locomanilab.resolve()
    if not (checkout / ASSET_ROOT).is_dir():
        parser.error(f"{checkout} is not a LocoManiLab checkout with the benchmark assets")
    if not (PACKAGE / "resources/xml" / arguments.robot_model).is_file():
        parser.error(f"resources/xml/{arguments.robot_model} does not exist")

    environment = load_task(checkout, arguments.env, arguments.scene_id)
    import mujoco

    scene, frame_position, frame_quaternion, file_count, total_bytes = build_scene(
        mujoco, environment, checkout, arguments.name, arguments.robot_model)
    scene_path = PACKAGE / "resources/xml" / f"scene_{arguments.name}.xml"
    header = (f"  Generated by scripts/export_kitchen_scene.py from LocoManiLab {arguments.env}, "
              f"scene {arguments.scene_id}.\n"
              "  The scene is expressed in the frame of the robot's starting pose. scene_init holds the\n"
              "  initial positions of the scene's joints and objects; the robot part of it is replaced\n"
              "  when the simulation resets. The scene_task custom fields give the task's success condition.")
    write_scene(scene, scene_path, header)
    qpos, joint_count, model = initial_keyframe(mujoco, environment, scene_path, frame_position, frame_quaternion)
    ET.SubElement(ET.SubElement(scene, "keyframe"), "key", {"name": "scene_init", "qpos": numbers(qpos)})
    custom = task_fields(environment)
    if len(custom):
        scene.append(custom)
    write_scene(scene, scene_path, header)
    model = mujoco.MjModel.from_xml_path(str(scene_path))
    scene_dir = PACKAGE / "resources/scenes" / arguments.name
    print(f"{scene_path}: {model.nbody} bodies, {model.ngeom} geoms, {model.nu} actuators, "
          f"{joint_count} scene joints")
    for field in custom:
        print(f"  {field.get('name')}: {field.get('data')}")
    print(f"{scene_dir}: {file_count} asset files, {total_bytes / 1e6:.1f} MB")
    environment.close()


if __name__ == "__main__":
    main()
