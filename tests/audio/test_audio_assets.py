#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check audio event routing and bundled PCM assets without playback."""

import array
import json
from pathlib import Path
import sys
import unittest
import wave

import yaml

PACKAGE = Path(__file__).resolve().parents[2]
AUDIO = PACKAGE / "resources/audio"


class AudioAssetsTest(unittest.TestCase):
    """Match event routing and the audio resource format."""

    def test_assets(self):
        prompts = json.loads((AUDIO / "prompts.json").read_text())
        self.assertEqual(prompts["hiking_mode.wav"], "感知运控")
        self.assertEqual(prompts["gamepad_connected.wav"], "手柄已连接")
        self.assertEqual(prompts["gamepad_disconnected.wav"], "手柄已断开")
        self.assertEqual(prompts["control_acquired.wav"], "已接管控制权")
        self.assertEqual(prompts["control_released.wav"], "控制权已释放")
        for filename in prompts:
            path = AUDIO / filename
            with self.subTest(filename=filename):
                with wave.open(str(path), "rb") as wav:
                    self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()),
                                     (48000, 2, 2))
                    seconds = wav.getnframes() / wav.getframerate()
                    samples = array.array("h", wav.readframes(wav.getnframes()))
                if sys.byteorder != "little":
                    samples.byteswap()
                self.assertGreater(seconds, 0.2)
                self.assertLess(seconds, 5)
                self.assertGreater(max(abs(value) for value in samples), 100)
                self.assertLess(max(abs(value) for value in samples), 30000)

    def test_event_catalog(self):
        machine = yaml.safe_load((PACKAGE / "config/g1.yaml").read_text())
        config = machine["audio_prompts"]
        clips = config["clips"]
        for silent in ("state.HOME", "state.ZERO", "state.RL", "state.SAFETY"):
            self.assertNotIn(silent, clips)
        catalog = machine["rl_policy"]["onnx_infer"]
        # Every mode and planner available on the robot has a prompt. One that only runs in
        # simulation may go without: the simulation launcher is silent.
        def on_robot(entry):
            return "real" in entry.get("enabled_in", ["sim", "real"])

        def check(prefix, entries):
            announced = {key.removeprefix(prefix) for key in clips if key.startswith(prefix)}
            self.assertLessEqual(announced, set(entries))
            self.assertLessEqual({name for name, entry in entries.items() if on_robot(entry)}, announced)
        check("policy.", {name: catalog["policies"][name] for name in catalog["policy_names"]})
        self.assertEqual(clips["policy.hiking"], "hiking_mode.wav")
        self.assertEqual(clips["policy.bfm_zero"], "bfm_zero_mode.wav")
        rgbd = yaml.safe_load((PACKAGE / "config/g1_rgbd.yaml").read_text())
        expected = {"action.sm_clap": "greeting_clap.wav"}
        for action in ("handshake", "wave_high", "wave_chest", "blow_kiss", "clap_short"):
            filename = f"greeting_{'clap' if action == 'clap_short' else action}.wav"
            for prefix, group in (("", "sonic_actions"), ("sm_", "supermimic_actions")):
                self.assertIn(prefix + action, machine[group]["action_names"])
                expected["action." + prefix + action] = filename
        self.assertIn("sm_clap", machine["supermimic_actions"]["action_names"])
        self.assertEqual({key: val for key, val in clips.items() if key.startswith("action.")}, expected)
        self.assertFalse(any(key.startswith("action.") for key in rgbd["audio_prompts"]["clips"]))
        self.assertNotIn("policy.protomotions", clips)
        self.assertEqual(clips["policy.stand"], "locomotion_mode.wav")
        check("planner.", machine["motion_planners"])
        self.assertEqual(clips["planner.sonic_planner"], "sonic_planner_mode.wav")
        self.assertEqual(clips["fault"], "fault.wav")
        self.assertEqual(config["fault_repeat_interval_s"], 15.0)
        self.assertEqual(clips["gamepad.connected"], "gamepad_connected.wav")
        self.assertEqual(clips["gamepad.disconnected"], "gamepad_disconnected.wav")
        self.assertEqual(clips["control.acquired"], "control_acquired.wav")
        self.assertEqual(clips["control.released"], "control_released.wav")
        referenced = {value["file"] if isinstance(value, dict) else value for value in clips.values()}
        referenced.update(value["prefix"] for value in clips.values()
                          if isinstance(value, dict) and "prefix" in value)
        prompts = json.loads((AUDIO / "prompts.json").read_text())
        self.assertEqual(referenced, set(prompts))


if __name__ == "__main__":
    unittest.main()
