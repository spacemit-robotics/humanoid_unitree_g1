#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Build continuous 50 Hz G1 gait cycles from SDK simulation and motion capture."""
import argparse
from pathlib import Path

import mujoco
import numpy as np
from scipy.signal import find_peaks
from scipy.spatial.transform import Rotation
import yaml

from prepare_bfm_gaits import pack


def ankle_metrics(model, names, xyz, rot, pose):
    """Signed ankle spacing in pelvis coordinates and the left-right swing phase."""
    data = mujoco.MjData(model)
    indices = [model.joint(name).qposadr[0] for name in names]
    feet = [model.body(side + "_ankle_roll_link").id for side in ("left", "right")]
    differences = []
    for p, q, angles in zip(xyz, rot.as_quat(), pose):
        data.qpos[:3] = p
        data.qpos[3:7] = q[[3, 0, 1, 2]]
        data.qpos[indices] = angles
        mujoco.mj_kinematics(model, data)
        differences.append(data.xpos[feet[0]] - data.xpos[feet[1]])
    differences = np.asarray(differences)
    yaw = rot.as_euler("ZYX")[:, 0]
    width = differences[:, 1] * np.cos(yaw) - differences[:, 0] * np.sin(yaw)
    return width, differences[:, 2]


def make_cycle(key, model, names, xyz, rot, pose, frames=None):
    """Select homologous strides and join at the same support phase."""
    width, swing = ankle_metrics(model, names, xyz, rot, pose)
    if frames is not None:
        a, b = frames
        if not 0 <= a < b < len(pose) - 7 or (key.startswith("side") and width[a:b].min() < .065):
            raise ValueError(f"{key}: invalid or crossed stride")
    else:
        peaks = find_peaks(swing, distance=18, prominence=.012)[0]
        dq = np.gradient(pose, axis=0)
        pairs = [(a, b) for i, a in enumerate(peaks) for b in peaks[i+1:i+4]
                 if 18 <= b - a <= 170 and b + 8 < len(pose)
                 and (not key.startswith("side") or width[a:b].min() >= .065)]
        if not pairs:
            raise ValueError(f"{key}: no complete compatible stride, peaks={peaks}, width={width.min():.3f}")
        a, b = min(pairs, key=lambda ab: np.linalg.norm(pose[ab[0]] - pose[ab[1]])
                   + 3 * np.linalg.norm(dq[ab[0]] - dq[ab[1]]))
    n = b - a
    # Make joints and their first differences continuous where the cycle wraps.
    index = np.arange(n + 110)
    phase = index % n
    weight = np.maximum(1 - phase / 7, 0) ** 2
    angles = pose[a + phase] + weight[:, None] * (pose[b + np.minimum(phase, 7)] - pose[a + np.minimum(phase, 7)])
    euler = rot.as_euler("ZYX")
    euler[:, 0] = np.unwrap(euler[:, 0])
    yaw_a, yaw_b = euler[[a, b], 0]
    stride = Rotation.from_euler("z", -yaw_a).apply(xyz[b] - xyz[a])
    heading_delta = yaw_b - yaw_a
    if key.startswith("turn"):
        stride[:2] = 0
    else:
        heading_delta = 0
        stride[0 if key.startswith("side") else 1] = 0
    stride[2] = 0
    t = phase[:, None] / n
    # Remove the measured off-axis drift while keeping within-step pelvis oscillations.
    local = Rotation.from_euler("z", -yaw_a).apply(xyz[a + phase] - xyz[a])
    local -= t * (Rotation.from_euler("z", -yaw_a).apply(xyz[b] - xyz[a]) - stride)
    groups = index // n
    position = np.zeros_like(local)
    origin = np.array([0., 0., xyz[a, 2]])
    for group in range(groups.max() + 1):
        selected = groups == group
        heading = Rotation.from_euler("z", group * heading_delta)
        position[selected] = origin + heading.apply(local[selected])
        origin = origin + heading.apply(stride)
    orientation = euler[a + phase].copy()
    orientation[:, 0] += -yaw_a + groups * heading_delta - t[:, 0] * (yaw_b - yaw_a - heading_delta)
    orientation[:, 1:] -= t * (euler[b, 1:] - euler[a, 1:])
    result = pack(angles, Rotation.from_euler("ZYX", orientation), position)[:n + 60]
    print(f"{key:22s} period={n:3d} width={width[a:b].min():.3f}m "
          f"step_speed={stride[:2] * 50/n} yaw_rate={heading_delta*50/n:.2f}")
    _, ankle_difference = ankle_metrics(model, names, result[:, 3:6],
                                        Rotation.from_quat(result[:, [7, 8, 9, 6]]), result[:, 10:])
    return np.ascontiguousarray(np.column_stack((result, abs(ankle_difference))), dtype=np.float32)


def accentuate_step(model, names, xyz, rot, pose):
    """Increase the teacher swing and lateral excursion while retaining stance and ankle orientation."""
    xyz, pose = xyz.copy(), pose.copy()
    width, swing = ankle_metrics(model, names, xyz, rot, pose)
    data = mujoco.MjData(model)
    addr = np.array([model.joint(name).qposadr[0] for name in names])
    legs = []
    for side, sign in (("left", 1), ("right", -1)):
        channels = [j for j, name in enumerate(names) if name.startswith(side + "_")
                    and any(part in name for part in ("hip", "knee", "ankle"))]
        joints = [model.joint(names[j]) for j in channels]
        legs.append((model.body(side + "_ankle_roll_link").id, sign, channels,
                     [joint.dofadr[0] for joint in joints], model.jnt_range[[joint.id for joint in joints]]))
    neutral_width = .16
    for i, (angles, quaternion) in enumerate(zip(pose, rot.as_quat())):
        data.qpos[:3], data.qpos[3:7], data.qpos[addr] = xyz[i], quaternion[[3, 0, 1, 2]], angles
        mujoco.mj_fwdPosition(model, data)
        heading = rot[i].as_euler("ZYX")[0]
        lateral = np.array([-np.sin(heading), np.cos(heading), 0.])
        spread = .55 * (width[i] - neutral_width)
        for foot, sign, leg, cols, limits in legs:
            target = data.xpos[foot].copy() + .5 * sign * spread * lateral
            # Enlarge the teacher's swing height around the planted foot.
            target[2] += min(.11, max(0., sign * swing[i] - .006) * 2.1)
            initial = Rotation.from_matrix(data.xmat[foot].reshape(3, 3))
            for _ in range(14):
                jp, jr = np.zeros((3, model.nv)), np.zeros((3, model.nv))
                mujoco.mj_jacBody(model, data, jp, jr, foot)
                current = Rotation.from_matrix(data.xmat[foot].reshape(3, 3))
                error = np.r_[target - data.xpos[foot], .24 * (initial * current.inv()).as_rotvec()]
                if np.linalg.norm(error) < .0008:
                    break
                jac = np.vstack((jp[:, cols], .24 * jr[:, cols]))
                angles[leg] += np.clip(jac.T @ np.linalg.solve(jac @ jac.T + .0003 * np.eye(6), error), -.12, .12)
                angles[leg] = np.clip(angles[leg], limits[:, 0], limits[:, 1])
                data.qpos[addr[leg]] = angles[leg]
                mujoco.mj_fwdPosition(model, data)
    xyz[:, :2] = xyz[0, :2] + 1.55 * (xyz[:, :2] - xyz[0, :2])
    return xyz, rot, pose


def main():
    """Read two teacher traces with four commanded stages each and the original BONES gait library."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("side", "turn", "gaits", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    robot = Path(__file__).resolve().parents[1]
    names = yaml.safe_load((robot / "config/g1.yaml").read_text())["robot_base"]["joint_names"]
    model = mujoco.MjModel.from_xml_path(str(robot / "resources/xml/g1_29dof_rev_1_0.xml"))
    bank = {}
    for family in ("side", "turn"):
        data = np.genfromtxt(getattr(args, family), delimiter=",", names=True, dtype=None, encoding="utf8")
        for stage, suffix in enumerate(("positive_slow", "negative_slow", "positive_fast", "negative_fast"), 1):
            rows = data[data["step"] == stage]
            if not len(rows) or np.ptp(rows["device_time_s"]) < 7.5:
                raise ValueError(f"{family} stage {stage} needs at least 7.5 seconds of feedback")
            times = rows["device_time_s"] - rows["device_time_s"][0]
            target = np.arange(1.5, 7.5, .02)
            def sample(columns):
                return np.column_stack([np.interp(target, times, np.unwrap(rows[c]) if c == "yaw" else rows[c])
                                        for c in columns])
            key = f"{family}_{suffix}"
            xyz, pose = sample(("x", "y", "z")), sample(names)
            rot = Rotation.from_euler("xyz", sample(("roll", "pitch", "yaw")))
            if family == "side":
                xyz, rot, pose = accentuate_step(model, names, xyz, rot, pose)
                source = np.arange(len(pose))
                sample_time = np.arange(0, source[-1], .76)
                def stretch(values):
                    return np.column_stack([np.interp(sample_time, source, col) for col in values.T])
                xyz, pose = stretch(xyz), stretch(pose)
                rot = Rotation.from_euler("ZYX", stretch(np.unwrap(rot.as_euler("ZYX"), axis=0)))
            bank[key] = make_cycle(key, model, names, xyz, rot, pose)
    with np.load(args.gaits) as archive:
        for key, clip in (("forward_slow", "bones_walk_ff_loop_180_R_slow_001__A443"),
                          ("forward_medium", "bones_walk_ff_loop_180_R_001__A046"),
                          ("forward_fast", "bones_walk_ff_loop_180_R_normal_pace_001__A443"),
                          ("backward", "bones_walk_backward_loop_001__A021")):
            rows = archive[clip]
            bank[key] = make_cycle(key, model, names, rows[:, 3:6], Rotation.from_quat(rows[:, [7, 8, 9, 6]]),
                                   rows[:, 10:])
    np.savez(args.output, **bank)


if __name__ == "__main__":
    main()
