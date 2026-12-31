#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Render real-menu G1 references and previously recorded BFM poses, without executing policies."""
import argparse
import json
from pathlib import Path
import re

import mujoco as mj
import numpy as np
from scipy.spatial.transform import Rotation, Slerp
import yaml

from render_g1_preview import FPS, GROUPS, render


def sample(qpos, fps):
    """Face the camera at the start and preserve subsequent turns and translation."""
    if (qpos.ndim != 2 or qpos.shape[1] != 36 or len(qpos) < 2 or not np.isfinite(qpos).all()
            or not np.isfinite(fps) or fps <= 0):
        raise ValueError("Expected finite G1 free-base and 29 joint poses")
    rot = Rotation.from_quat(qpos[:, [4, 5, 6, 3]])
    forward = rot[0].as_matrix()[:, 0]
    align = Rotation.from_euler("z", -np.arctan2(forward[1], forward[0]))
    xyz = align.apply(qpos[:, :3] - np.r_[qpos[0, :2], 0])
    time = np.arange(len(qpos)) / fps
    target = np.minimum(np.arange(0, len(qpos) / fps, 1 / FPS), time[-1])
    quat = (align * Slerp(time, rot)(target)).as_quat()[:, [3, 0, 1, 2]]
    values = np.column_stack([np.interp(target, time, v) for v in np.c_[xyz, qpos[:, 7:]].T])
    result = np.c_[values[:, :3], quat, values[:, 3:]]
    # Standby references can be only two identical frames.
    if len(result) < FPS and np.allclose(result, result[0], atol=1e-5):
        return np.repeat(result[:1], 2 * FPS, axis=0)
    return result


def foot_support(model, angles):
    """Estimate missing SONIC root translation from the lowest sole contacts."""
    data = mj.MjData(model)
    # Measure soles relative to the pelvis, independent of the model's default standing height.
    data.qpos[:3] = 0
    feet = [model.body(f"{side}_ankle_roll_link").id for side in ("left", "right")]
    soles = np.flatnonzero(np.isin(model.geom_bodyid, feet) & (model.geom_type == mj.mjtGeom.mjGEOM_SPHERE))
    if not len(soles):
        raise ValueError("G1 sole markers unavailable")
    points = []
    for pose in angles:
        data.qpos[3:] = pose
        mj.mj_fwdPosition(model, data)
        points.append(data.geom_xpos[soles].copy())
    points = np.stack(points)
    z = points[:, :, 2] - model.geom_size[soles, 0]
    height = z.min(axis=1)
    gap = z - height[:, None]
    weights = np.exp(-(gap[:-1] + gap[1:]) / 0.012)
    delta = -np.sum(np.diff(points[:, :, :2], axis=0) * weights[:, :, None], axis=1)
    xy = np.cumsum(delta / weights.sum(axis=1, keepdims=True), axis=0)
    return np.c_[np.vstack(([0, 0], xy)), -height]


def sonic_root(examples, path, angles, model):
    """Use the original pelvis only when both SDK inputs match the source clip."""
    if examples:
        for folder in examples.iterdir():
            if not all((folder / f).is_file() for f in ("body_pos.csv", "joint_pos.csv", "body_quat.csv")):
                continue
            if all((folder / f).read_bytes() == (path / f).read_bytes() for f in ("joint_pos.csv", "body_quat.csv")):
                return np.loadtxt(folder / "body_pos.csv", delimiter=",", skiprows=1, usecols=(0, 1, 2))
    print("  Estimated root from sole support:", path.name, flush=True)
    return foot_support(model, angles)


def load_clip(policy, key, entry, args, model, order, shared):
    """A SONIC CSV uses policy order. SuperMimic and recorded poses use the G1 joint order."""
    path = args.robot / entry["file"]
    if policy == "bfm_zero":
        # The .f32 policy input is a latent vector, never a joint trajectory.
        with np.load(args.bfm_traces / f"{key}.npz", allow_pickle=False) as clip:
            if clip["key"].item() != key:
                raise ValueError(f"BFM trace key mismatch: {key}")
            return sample(clip["qpos"], clip["fps"].item()), None
    if policy == "supermimic_mode":
        with np.load(path, allow_pickle=False) as clip:
            qpos = np.c_[clip["body_pos_w"][:, 0], clip["body_quat_w"][:, 0], clip["joint_pos"]]
            fps = clip["fps"].item()
            shared[key] = (qpos, fps)
            return sample(qpos, fps), None
    raw = np.loadtxt(path / "joint_pos.csv", delimiter=",", skiprows=1)
    quat = np.loadtxt(path / "body_quat.csv", delimiter=",", skiprows=1, usecols=(0, 1, 2, 3))
    joints = np.empty_like(raw)
    joints[:, order] = raw
    angles = np.c_[quat, joints]
    fps = entry["motion_fps"]
    other = "sm_" + key
    if other in shared:
        qpos, rate = shared[other]
        if (rate == fps and angles.shape == qpos[:, 3:].shape
                and np.allclose(angles, qpos[:, 3:], rtol=0, atol=1e-6)):
            return None, "supermimic_mode." + other
    xyz = sonic_root(args.sonic_examples, path, angles, model)
    return sample(np.c_[xyz, angles], fps), None


def main():
    """Write a fresh asset set. Never mix a partial batch with the installed previews."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--robot", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--sonic-examples", type=Path, help="Original SONIC reference/example directory")
    parser.add_argument("--bfm-traces", type=Path, required=True, help="One reviewed key.npz per BFM action")
    parser.add_argument("--output", type=Path, required=True, help="New directory for G1 clips and metadata")
    args = parser.parse_args()
    cfg = yaml.safe_load((args.robot / "config/g1.yaml").read_text(encoding="utf-8"))
    model = mj.MjModel.from_xml_path(str(args.robot / "resources/xml/scene.xml"))
    order = cfg["rl_policy"]["onnx_infer"]["policies"]["sonic"]["action_joint_index"]
    if (sorted(order) != list(range(29)) or model.nq != 36
            or [model.joint(i).name for i in range(1, model.njnt)] != cfg["robot_base"]["joint_names"]):
        parser.error("Unexpected G1 joint layout")
    shared = {}
    args.output.mkdir(parents=True, exist_ok=False)
    for policy in ("supermimic_mode", "sonic", "bfm_zero"):
        group = cfg[GROUPS[policy]]
        for key in group["action_names"]:
            entry = group["actions"][key]
            if "planner" in entry or "real" not in entry.get("enabled_in", ["real"]):
                continue
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", key):
                parser.error("Invalid action key")
            clip_id = f"{policy}.{key}"
            poses, alias = load_clip(policy, key, entry, args, model, order, shared)
            info = {"title": entry["display_name"], "source": "trace" if policy == "bfm_zero" else "reference"}
            if alias:
                print(clip_id, "uses", alias, flush=True)
                info["clip"] = alias
            else:
                print(clip_id, len(poses), "frames", flush=True)
                render(model, poses, args.output / f"{clip_id}.mp4")
            (args.output / f"{clip_id}.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
