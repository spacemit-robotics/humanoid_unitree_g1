#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Build joystick references from the LoCoFT training set, using the SDK course converter."""
import argparse
from io import BytesIO
from pathlib import Path
import runpy
import tarfile

import numpy as np
import yaml


CLIPS = {
    "forward_loop": "walk_ff_loop_180_R_slow_001__A443",
    "backward": "walk_backward_loop_001__A021",
    "left": "walk_ff_loop_270_R_normal_pace_001__A443_M",
    "right": "walk_ff_loop_270_R_normal_pace_001__A443",
    "turn_left": "walk_arc_cw_loop_R_001__A214_M",
    "turn_right": "walk_arc_cw_loop_R_001__A214",
    "neutral": "walk_ff_stop_180_R_001__A046",
}


def main():
    """Read only the selected training clips and write new SDK reference files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("converter", type=Path, help="g1_ws/simulation/instinct_parkour/prepare_assets.py")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    convert = runpy.run_path(str(args.converter))["prepare_reference"]
    config = yaml.safe_load((Path(__file__).resolve().parents[1] / "config/g1.yaml").read_text())
    names = config["robot_base"]["joint_names"]
    order = config["rl_policy"]["onnx_infer"]["policies"]["instinct_tracker"]["action_joint_index"]
    args.output.mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.archive) as archive:
        for label, source in CLIPS.items():
            member = f"g1_loco_mix_v1/flat_walk/bones_{source}-retargeted.npz"
            clip = convert(BytesIO(archive.extractfile(member).read()), names, order)
            if label == "neutral":
                clip = np.tile(clip[-1:], (60, 1))
                clip[:, 29:58] = 0
            path = args.output / f"walk_{label}.npz"
            if path.exists():
                with np.load(path) as old:
                    np.testing.assert_array_equal(old["reference"], clip)
            else:
                with path.open("xb") as out:
                    np.savez(out, reference=clip)


if __name__ == "__main__":
    main()
