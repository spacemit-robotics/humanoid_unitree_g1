#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check action preview boundaries without running the policy or encoding video."""
from pathlib import Path
import runpy
import unittest

import mujoco as mj
import numpy as np

G1 = Path(__file__).resolve().parents[2]
PREVIEW = runpy.run_path(str(G1 / "scripts/render_g1_preview.py"))


class PreviewTrajectory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = mj.MjModel.from_xml_path(str(G1 / "resources/xml/g1_29dof_rev_1_0.xml"))

    def trace(self, finish, wall_scale=1):
        """Encode simulation time in x. The client starts waiting two seconds after playback."""
        joints = {self.model.joint(i).name: 0 for i in range(1, self.model.njnt)}
        rows = []
        for tick in range(-2, 141):
            t = tick / 20
            phase = "PLAYING" if 0 <= t < finish else "FINISHED"
            rows.append(dict(joints, step=1 if t < 2 else 2, mode="bfm_zero", interaction_phase=phase,
                             device_time_s=10 + t, wall_time_s=100 + t * wall_scale,
                             x=t, y=0, z=0, roll=0, pitch=0, yaw=0))
        return rows

    def test_completion_before_or_during_wait(self):
        for finish in (0.5, 3.0):
            for scale in (0.5, 1, 2):
                with self.subTest(finish=finish, wall_scale=scale):
                    poses = PREVIEW["trajectory"](self.trace(finish, scale), 1, self.model, "bfm_zero")
                    np.testing.assert_allclose(poses[:, 0], np.arange(0, finish + 0.75, 0.05))

    def test_keep_blends_without_extending_a_short_recording(self):
        rows = self.trace(3)
        for row in rows:
            if row["interaction_phase"] == "PLAYING":
                row["interaction_phase"] = "BLEND_IN" if row["x"] < 0.25 else "HOLDING"
                if row["x"] >= 2.5:
                    row["interaction_phase"] = "BLEND_OUT"
        poses = PREVIEW["trajectory"]([r for r in rows if r["x"] <= 3.25], 1, self.model, "bfm_zero")
        np.testing.assert_allclose(poses[:, 0], np.arange(0, 3.25, 0.05))

    def test_previous_finished_is_not_completion(self):
        with self.assertRaisesRegex(ValueError, "Missing FINISHED"):
            PREVIEW["trajectory"](self.trace(8), 1, self.model, "bfm_zero")

    def test_legacy_trace_needs_new_recording(self):
        rows = self.trace(3)
        for row in rows:
            del row["interaction_phase"]
        with self.assertRaisesRegex(ValueError, "re-record"):
            PREVIEW["trajectory"](rows, 1, self.model, "bfm_zero")


if __name__ == "__main__":
    unittest.main()
