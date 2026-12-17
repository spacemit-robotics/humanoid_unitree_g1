#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Prepare pelvis-rooted 50 Hz reference clips for both SDK trackers."""
import argparse
from io import BytesIO, StringIO
import json
from pathlib import Path
import tarfile

import numpy as np
from scipy.spatial.transform import Rotation, Slerp
import yaml


def pack(pose, pelvis, position):
    """Store local forward/lateral/yaw velocity over a step beside the original pose."""
    heading = np.unwrap(pelvis.as_euler("ZYX")[:, 0])
    future = np.minimum(np.arange(len(pose)) + 50, len(pose) - 1)
    velocity = Rotation.from_euler("z", -heading).apply((position[future] - position))
    features = np.column_stack([velocity[:, :2], heading[future] - heading])
    return np.ascontiguousarray(np.column_stack([
        features, position, pelvis.as_quat()[:, [3, 0, 1, 2]], pose]), dtype=np.float32)


def load_bones_g1(path, joints):
    """Read a 120 Hz BONES G1 CSV and return SDK-ordered 50 Hz frames."""
    raw = path.read_text()
    if raw.lstrip().startswith("{"):
        raw = json.loads(raw)["csv"]
    samples = np.genfromtxt(StringIO(raw), delimiter=",", names=True)
    times = np.arange(len(samples)) / 120
    target = np.arange(0, times[-1], 1 / 50)
    axes = "XYZ"
    def resample(columns):
        return np.column_stack([np.interp(target, times, samples[key]) for key in columns])
    position = resample(["root_translate" + a for a in axes]) / 100
    angles = np.column_stack([samples["root_rotate" + a] for a in axes])
    pelvis = Slerp(times, Rotation.from_euler("xyz", angles, degrees=True))(target)
    pose = np.deg2rad(resample([name + "_dof" for name in joints]))
    return pose, pelvis, position


def main():
    """Convert training motions using the G1 torso-to-pelvis kinematics."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--csv", nargs="*", default=[], type=Path, help="BONES G1 CSV or viewer JSON at 120 Hz")
    args = parser.parse_args()
    config = Path(__file__).resolve().parents[1] / "config/g1.yaml"
    joints = yaml.safe_load(config.read_text())["robot_base"]["joint_names"]
    waist = [joints.index(f"waist_{axis}_joint") for axis in ("yaw", "roll", "pitch")]
    clips = {}
    with tarfile.open(args.archive) as archive:
        for item in archive.getmembers():
            if not item.name.startswith("g1_loco_mix_v1/flat_walk/") or not item.name.endswith("-retargeted.npz"):
                continue
            with np.load(BytesIO(archive.extractfile(item).read())) as data:
                if data["framerate"].item() != 50:
                    raise ValueError(f"expected 50 Hz: {item.name}")
                indices = [data["joint_names"].tolist().index(joint) for joint in joints]
                pose = data["joint_pos"][:, indices].copy()
                pose[:, waist] *= -1  # Reversed waist chain in the torso-rooted training model.
                upper = Rotation.from_quat(data["base_quat_w"][:, [1, 2, 3, 0]])
                pelvis = upper * Rotation.from_euler("ZXY", pose[:, waist]).inv()
                yaw_joint = Rotation.from_euler("z", pose[:, waist[0]])
                position = data["base_pos_w"] - (pelvis * yaw_joint).apply([-0.0039635, 0, 0.044])
                name = Path(item.name).name.removesuffix("-retargeted.npz")
                clips[name] = pack(pose, pelvis, position)
    for path in args.csv:
        pose, pelvis, position = load_bones_g1(path, joints)
        clips[path.stem] = pack(pose, pelvis, position)
        # Reflect the sagittal plane, swapping left and right joint channels.
        sides = [joints.index(n.replace("left_", "right_") if n.startswith("left_") else
                               n.replace("right_", "left_")) for n in joints]
        signs = [-1 if "roll" in n or "yaw" in n else 1 for n in joints]
        reflected = Rotation.from_quat(pelvis.as_quat() * [-1, 1, -1, 1])
        clips[path.stem + "_mirror"] = pack(pose[:, sides] * signs, reflected, position * [1, -1, 1])
    if not clips:
        raise ValueError("no flat walking clips found")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.output, **clips)
    print(f"{len(clips)} reference clips -> {args.output}")


if __name__ == "__main__":
    main()
