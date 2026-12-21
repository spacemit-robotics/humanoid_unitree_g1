#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check archive link handling offline, using the real model downloader."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/download_models_g1.sh"
WGET = r"""#!/bin/bash
set -eu
base=/spacemit-ai/model_zoo/rl/humanoid_unitree_g1
case "${!#}" in
  */humanoid_unitree_g1/) echo '<a href="./bfm_zero/">dir</a><a href="../">parent</a><a href="sonic/">sonic</a>' ;;
  */sonic/)
    echo '<a href="planner_explicit/">old</a><a href="standing/">old</a><a href="planner_sonic.onnx">old</a>'
    # Simulate a mirror whose parent index predates both new subdirectories.
    echo '<a href="model_encoder.onnx">old</a><a href="model_encoder_routed.onnx">encoder</a>' ;;
  */sonic/references/) echo '<a href="standing/">standing</a>' ;;
  */references/standing/) echo '<a href="joint_pos.csv">pose</a>' ;;
  */sonic/planner/) echo '<a href="planner.onnx">graph</a><a href="planner.data">weights</a>' ;;
  */bfm_zero/)
    echo "<a href=\"$base/bfm_zero/k3/\">k3</a>"
    echo '<a href="././reference.onnx">model</a><a href="links.npy">links</a>'
    echo '<a href="./../outside">bad</a><a href="/other/">bad</a><a href="./">self</a>' ;;
  */k3/) echo '<a href="./actor_int8.onnx">actor</a>' ;;
  */reference.onnx|*/links.npy|*/actor_int8.onnx|*/model_encoder_routed.onnx|*/joint_pos.csv|*/planner.onnx|*/planner.data)
    while [[ $1 != -O ]]; do shift; done
    echo "${!#}" > "$2" ;;
  *) exit 11 ;;
esac
"""


class DownloadTest(unittest.TestCase):
    """Only direct descendants of the requested archive directory are accepted."""

    def test_mixed_directory_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for command, source in (("wget", WGET), ("uname", "#!/bin/sh\necho x86_64\n")):
                (root / command).write_text(source)
                (root / command).chmod(0o755)
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"], SDK_ROOT=directory)
            subprocess.run(["bash", str(SCRIPT)], env=env, check=True, timeout=5)  # noqa: S603
            policy = root / "application/native/humanoid_unitree_g1/policy"
            files = {str(p.relative_to(policy)) for p in policy.rglob("*") if p.is_file()}
            self.assertEqual(files, {
                "bfm_zero/links.npy", "bfm_zero/reference.onnx", "bfm_zero/k3/actor_int8.onnx",
                "sonic/model_encoder_routed.onnx", "sonic/references/standing/joint_pos.csv",
                "sonic/planner/planner.onnx", "sonic/planner/planner.data",
            })


if __name__ == "__main__":
    unittest.main()
