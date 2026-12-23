#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Record completed G1 actions in closed-loop MuJoCo and render web and Android previews."""
import argparse
import csv
import json
from pathlib import Path
import re
import runpy
import subprocess
from tempfile import TemporaryDirectory

import mujoco as mj
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial.transform import Rotation
import yaml

FPS = 20
TAIL_SECONDS = 0.75
SIZE = 720
GROUPS = {"bfm_zero": "bfm_zero_actions", "sonic": "sonic_actions", "supermimic_mode": "supermimic_actions"}


def trajectory(trace, step, model, policy):
    """Sample one active interaction and at most a short settling interval in simulation time."""
    rows = [r for r in trace if int(r["step"]) in (step, step + 1)]
    if not rows or int(rows[0]["step"]) != step or int(rows[-1]["step"]) != step + 1:
        raise ValueError("Expected a completed action followed by finished")
    if any(r["mode"] != policy for r in rows):
        raise ValueError("Policy changed during playback")
    if "interaction_phase" not in rows[0]:
        raise ValueError("Trace lacks interaction_phase; re-record without --reuse")
    # The finished step waits for completion. Short actions may finish before it even starts.
    # Ignore the previous action's FINISHED status until this action actually starts.
    start = next((i for i, r in enumerate(rows)
                  if r["interaction_phase"] in ("BLEND_IN", "PLAYING", "HOLDING")), None)
    if start is None:
        raise ValueError("No active interaction in the action trace")
    rows = rows[start:]
    finish = next((i for i, r in enumerate(rows) if r["interaction_phase"] == "FINISHED"), None)
    if finish is None:
        raise ValueError("Missing FINISHED after the active interaction")
    times = np.array([float(r["device_time_s"]) for r in rows])
    times -= times[0]
    wall = np.array([float(r["wall_time_s"]) for r in rows])
    if (not np.isfinite([times, wall]).all() or np.min(np.diff(wall)) < 0 or times[finish] <= 0
            or np.max(np.diff(times)) > 0.15 or np.min(np.diff(times)) < 0):
        raise ValueError("Incomplete or discontinuous simulation trace")
    joints = [model.joint(i).name for i in range(1, model.njnt)]
    fields = ["x", "y", "z", "roll", "pitch", "yaw", *joints]
    samples = np.array([[float(r[k]) for k in fields] for r in rows])
    if model.nq != 36 or not np.isfinite(samples).all():
        raise ValueError("Expected finite G1 29-DOF measurements")
    samples[:, 3:6] = np.unwrap(samples[:, 3:6], axis=0)
    target = np.arange(0, min(times[finish] + TAIL_SECONDS, times[-1]), 1 / FPS)
    poses = np.column_stack([np.interp(target, times, column) for column in samples.T])
    rotation = Rotation.from_euler("xyz", poses[:, 3:6]).as_quat()
    return np.column_stack([poses[:, :3], rotation[:, [3, 0, 1, 2]], poses[:, 6:]])


def render(model, poses, output):
    """Fit the entire robot at fixed zoom. Follow long travel without tracking every footstep."""
    data = mj.MjData(model)
    camera = mj.MjvCamera()
    camera.azimuth, camera.elevation = 151, -12
    angle = np.deg2rad(camera.azimuth)
    forward = np.array([np.cos(angle), np.sin(angle)])
    lateral = np.array([-forward[1], forward[0]])
    points = []
    visible = np.where(model.geom_group == 1)[0]
    bounds = model.geom_aabb[visible]
    signs = np.indices((2, 2, 2)).reshape(3, 8).T * 2 - 1
    corners = bounds[:, None, :3] + signs * bounds[:, None, 3:]
    follow = np.zeros_like(poses[:, :3])
    if np.ptp(poses[:, :2], axis=0).max() > 0.9:
        follow[:, :2] = gaussian_filter1d(poses[:, :2], FPS * 0.4, axis=0, mode="nearest")
    for pose, shift in zip(poses, follow):
        data.qpos[:] = pose
        data.qpos[:3] -= shift
        mj.mj_fwdPosition(model, data)
        rotation = data.geom_xmat[visible].reshape(-1, 3, 3)
        points.append(corners @ rotation.transpose(0, 2, 1) + data.geom_xpos[visible, None, :])
    points = np.vstack(points).reshape(-1, 3)
    center = (np.max(points, axis=0) + np.min(points, axis=0)) / 2
    camera.lookat[:] = center
    offset = points - center
    depth = offset[:, :2] @ forward
    tilt = np.deg2rad(-camera.elevation)
    vertical = offset[:, 2] * np.cos(tilt) + depth * np.sin(tilt)
    radius = np.maximum(np.abs(vertical), np.abs(offset[:, :2] @ lateral)) + 0.085
    camera.distance = float(np.max(radius / np.tan(np.deg2rad(model.vis.global_.fovy / 2))
                                    - depth * np.cos(tilt) + offset[:, 2] * np.sin(tilt)))
    options = mj.MjvOption()
    options.geomgroup[0] = 0
    model.geom("floor").group[0] = 2
    model.vis.global_.offwidth = model.vis.global_.offheight = SIZE
    model.vis.quality.shadowsize = 1024
    model.vis.quality.offsamples = 2
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-s", f"{SIZE}x{SIZE}",
           "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
           "-vf", "scale=360:360:flags=lanczos", "-threads", "2", "-preset", "slow",
           "-profile:v", "main", "-pix_fmt", "yuv420p", "-crf", "27",
           "-movflags", "+faststart", str(output)]
    with mj.Renderer(model, SIZE, SIZE) as renderer, subprocess.Popen(cmd, stdin=subprocess.PIPE) as enc:
        for pose, shift in zip(poses, follow):
            data.qpos[:] = pose
            mj.mj_fwdPosition(model, data)
            camera.lookat[:] = center + shift
            renderer.update_scene(data, camera=camera, scene_option=options)
            renderer.scene.flags[mj.mjtRndFlag.mjRND_REFLECTION] = 0
            enc.stdin.write(renderer.render().tobytes())
        enc.stdin.close()
        if enc.wait():
            raise RuntimeError("ffmpeg encoding failed")


def record(policy, keys):
    """Keep action selection, execution order and clip IDs tied to the same request."""
    runner = Path(__file__).resolve().parents[1] / "tests/policies/test_runtime.py"
    steps = ["idle"]
    for key in keys:
        steps.extend([f"action:{key}", "finished"])
    simulate = runpy.run_path(str(runner))["main"]
    run = simulate(["--no-lock-memory", "--initial", policy, "--policies", *steps])
    (run / "preview-actions.json").write_text(json.dumps(keys), encoding="utf-8")
    return run


def main():
    """Only package clips from a successful, isolated single-policy simulation run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", choices=GROUPS)
    parser.add_argument("actions", nargs="+")
    parser.add_argument("--reuse", type=Path, help="Re-render an earlier successful recording")
    parser.add_argument("--output", type=Path, required=True, help="Directory for rendered clips and metadata")
    args = parser.parse_args()
    if len(set(args.actions)) != len(args.actions) or any(not re.fullmatch(r"[A-Za-z0-9_-]+", k) for k in args.actions):
        parser.error("Expected distinct action keys")
    run = args.reuse or record(args.policy, args.actions)
    cfg = yaml.safe_load((run / "sim.yaml").read_text(encoding="utf-8"))
    if cfg["driver"]["backend"] != "mujoco" or cfg["robot_base"]["name"] != "g1":
        parser.error("Expected G1 MuJoCo simulation")
    policy = cfg["rl_policy"]["onnx_infer"]["default_policy"]
    if policy != args.policy or json.loads((run / "preview-actions.json").read_text(encoding="utf-8")) != args.actions:
        parser.error("Policy and ordered action keys must match the original recording")
    actions = cfg[GROUPS[policy]]["actions"]
    path = Path(cfg["robot_base"]["robot_dir"]) / "resources/xml" / cfg["simulation"]["mujoco"]["scene_xml"]
    model = mj.MjModel.from_xml_path(str(path))
    with (run / "simulation_state.csv").open(encoding="utf-8") as stream:
        trace = list(csv.DictReader(stream))
    if {int(r["step"]) for r in trace} != set(range(-1, 2 * len(args.actions) + 1)):
        parser.error("Run test_runtime with exactly: idle action:KEY finished ...")
    args.output.mkdir(parents=True, exist_ok=True)
    for i, key in enumerate(args.actions):
        if key not in actions:
            parser.error("Unknown action key")
        poses = trajectory(trace, 2 * i + 1, model, policy)
        stem = args.output / f"{policy}.{key}"
        title = actions[key]["display_name"]
        print(f"{policy} {key} {title}: {len(poses) / FPS:.2f}s", flush=True)
        with TemporaryDirectory(dir=args.output) as tmp:
            video = Path(tmp) / "preview.mp4"
            render(model, poses, video)
            video.replace(Path(f"{stem}.mp4"))
        Path(f"{stem}.json").write_text(json.dumps({"title": title}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
