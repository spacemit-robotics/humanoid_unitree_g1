#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Build joystick gait cycles from G1 human motion references."""
import argparse
import hashlib
from pathlib import Path

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation, Slerp
import yaml

from prepare_bfm_cycles import make_cycle
from prepare_bfm_gaits import load_bones_g1, pack


def load_sonic_walk(directory, order):
    """Read the SDK action in the encoder's joint order and use the recorded pelvis."""
    def read(name):
        return np.loadtxt(directory / (name + ".csv"), delimiter=",", skiprows=1)
    return pack(read("joint_pos")[:, np.argsort(order)],
                Rotation.from_quat(read("body_quat")[:, [1, 2, 3, 0]]), read("body_pos")[:, :3])


def extract(key, model, names, rows, start, end, rate=1.):
    """Retime one whole stride with its original arm, torso and two-foot coordination."""
    period = round((end - start) / rate)
    t = start + np.arange(period + 10) * (end - start) / period
    source_time = np.arange(len(rows))
    if t[-1] > source_time[-1]:
        raise ValueError(f"{key}: source ends before the splice")
    xyz = np.column_stack([np.interp(t, source_time, c) for c in rows[:, 3:6].T])
    angles = np.column_stack([np.interp(t, source_time, c) for c in rows[:, 10:].T])
    rotation = Slerp(source_time, Rotation.from_quat(rows[:, [7, 8, 9, 6]]))(t)
    return make_cycle(key, model, names, xyz, rotation, angles, frames=(0, period))


def reflect(rows, names):
    """Mirror a finished cycle, including the pelvis trajectory and left/right joints."""
    out = rows.copy()
    out[:, [1, 2, 4, 7, 9]] *= -1
    other = [names.index(n.replace("left_", "right_") if n.startswith("left_") else n.replace("right_", "left_"))
             for n in names]
    signs = [-1 if "yaw" in n or "roll" in n else 1 for n in names]
    out[:, 10:10 + len(names)] = rows[:, 10 + np.array(other)] * signs
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path, help="Directory with the four BONES G1 CSV files named below")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    robot = Path(__file__).resolve().parents[1]
    cfg = yaml.safe_load((robot / "config/g1.yaml").read_text())
    names = cfg["robot_base"]["joint_names"]
    model = mujoco.MjModel.from_xml_path(str(robot / "resources/xml/g1_29dof_rev_1_0.xml"))
    walk = cfg["sonic_actions"]["actions"]["walk"]
    # The frame windows below depend on A428. Verify the source data even when
    # a different clip is installed under the same action ID.
    directory = robot / walk["file"]
    digest = hashlib.sha256()
    for name in ("joint_pos.csv", "body_quat.csv", "body_pos.csv"):
        digest.update((directory / name).read_bytes())
    a428 = "53daed62f4c60a13e43bdcbdbb02cda561c6ede4baf68f54d646ce93fbf8e581"
    if walk["motion_fps"] != 50 or digest.hexdigest() != a428:
        raise ValueError("The selected stride belongs to the 50 Hz GEAR-SONIC A428 walking reference")
    order = cfg["rl_policy"]["onnx_infer"]["policies"]["sonic"]["action_joint_index"]
    sonic = load_sonic_walk(directory, order)
    result = {
        "forward_slow": extract("forward_slow", model, names, sonic, 332, 390, .72),
        "forward_medium": extract("forward_medium", model, names, sonic, 278, 332),
    }
    with np.load(robot / "policy/bfm_stick/gaits.npz") as source:
        for key, clip in (("forward_fast", "bones_walk_ff_loop_180_R_normal_pace_001__A443"),
                          ("backward", "bones_walk_backward_loop_001__A021")):
            rows = source[clip]
            result[key] = make_cycle(key, model, names, rows[:, 3:6],
                                     Rotation.from_quat(rows[:, [7, 8, 9, 6]]), rows[:, 10:])
    for family, sign, tier, stem, start, end, rate in (
            ("side", "positive", "slow", "walk_sideway_left_loop_001__A028", 63, 118, 1.),
            ("side", "negative", "fast", "walk_ff_loop_270_002__A072", 103, 155, .85),
            ("turn", "negative", "slow", "idle_turn_360_001__A067", 176, 251, .90),
            ("turn", "negative", "fast", "idle_turn_360_001__A148", 139, 225, 1.)):
        motion = pack(*load_bones_g1(args.source_dir / (stem + ".csv"), names))
        key = f"{family}_{sign}_{tier}"
        result[key] = extract(key, model, names, motion, start, end, rate)
        opposite = "negative" if sign == "positive" else "positive"
        result[f"{family}_{opposite}_{tier}"] = reflect(result[key], names)
    np.savez(args.output, **result)


if __name__ == "__main__":
    main()
