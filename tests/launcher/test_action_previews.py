#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Verify the complete G1 action preview set without models, FFmpeg or network access."""

import hashlib
import json
from pathlib import Path
import runpy
import unittest

import yaml

G1 = Path(__file__).resolve().parents[2]
TOOL = runpy.run_path(str(G1 / "scripts/g1_action_previews.py"))


class ActionPreviews(unittest.TestCase):
    def setUp(self):
        config = yaml.safe_load((G1 / "config/g1.yaml").read_text(encoding="utf-8"))
        robot = G1 / "config" / config["robot_base"]["robot_dir"]
        self.root = (robot / config["operator_service"]["action_preview_root"]).resolve()
        self.assertEqual(self.root, G1 / "resources/action_previews")
        data = (self.root / "manifest.json").read_bytes()
        self.assertLessEqual(len(data), 256 * 1024)
        self.manifest = json.loads(data)
        self.assertEqual(self.manifest["robot"], config["robot_base"]["name"])
        self.config = config

    def test_real_menu(self):
        config = self.config
        policies = config["rl_policy"]["onnx_infer"]["policies"]
        expected = set()
        for name in ("sonic", "supermimic_mode", "bfm_zero"):
            group = config[policies[name]["policy_adapter"]["catalog"]]
            for key in group["action_names"]:
                entry = group["actions"][key]
                # An action that starts a planner has no fixed motion to show.
                if "planner" not in entry and "real" in entry.get("enabled_in", ["real"]):
                    expected.add(f"{name}.{key}")
        self.assertEqual(set(self.manifest["actions"]), expected)

    def test_videos(self):
        clips = TOOL["validate"](self.manifest)
        directory = self.root / "clips"
        self.assertEqual({p.name for p in directory.iterdir()}, {f"{h}.mp4" for h in clips})
        for digest, size in clips.items():
            with self.subTest(digest=digest):
                movie = TOOL["read_clip"](directory / f"{digest}.mp4")
                self.assertEqual(len(movie), size)
                self.assertEqual(hashlib.sha256(movie).hexdigest(), digest)


if __name__ == "__main__":
    unittest.main()
