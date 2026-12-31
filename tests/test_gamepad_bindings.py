#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Verify the machine's policy catalog and GameSir button table offline."""

from pathlib import Path
import unittest

import yaml


class GamepadBindingsTest(unittest.TestCase):
    """Keep the machine's mapping distinct from the generic input implementation."""

    def setUp(self):
        package = Path(__file__).resolve().parents[1]
        self.config = yaml.safe_load((package / "config/g1.yaml").read_text())
        self.bindings = self.config["operator_gamepad"]["bindings"]

    def test_full_mapping(self):
        expected = {
            ("CAPTURE", ""): ("control", "", 0, "tap"),
            ("BACK", ""): ("state", "POWER_OFF", 1000, "press"),
            ("START", ""): ("state", "DAMP", 1000, "press"),
            ("LB", ""): ("state", "HOME", 1000, "press"),
            ("RB", ""): ("state", "ZERO", 1000, "press"),
            ("LB+RB", ""): ("state", "RL", 1000, "press"),
            ("R3", ""): ("ack", "", 0, "tap"),
            ("LT+A", ""): ("policy", "stand", 1000, "press"),
            ("LT+R3", ""): ("policy", "hiking", 1000, "press"),
            ("LT+B", ""): ("policy", "walk_mjlab", 1000, "press"),
            ("LT+X", ""): ("policy", "dance_mode", 1000, "press"),
            ("LT+Y", ""): ("policy", "sonic", 1000, "press"),
            ("LEFT", "sonic"): ("planner_preset", "previous", 0, "tap"),
            ("RIGHT", "sonic"): ("planner_preset", "next", 0, "tap"),
            ("UP", "sonic"): ("planner_preset", "higher", 0, "tap"),
            ("DOWN", "sonic"): ("planner_preset", "lower", 0, "tap"),
            ("LT+L3", "sonic"): ("planner", "bfm_stick", 1000, "press"),
            ("LT+L3", "supermimic_mode"): ("planner", "bfm_stick", 1000, "press"),
            ("LT+L3", "bfm_zero"): ("planner", "bfm_stick", 1000, "press"),
            ("LT+UP", "sonic"): ("planner", "sonic_planner", 1000, "press"),
            ("LT+DOWN", ""): ("policy", "walk_rlgym", 1000, "press"),
            ("LT+LEFT", ""): ("policy", "supermimic_mode", 1000, "press"),
            ("RT+A", "dance_mode"): ("action", "dance", 1000, "press"),
            ("RT+B", "dance_mode"): ("action", "kungfu", 1000, "press"),
            ("RT+X", "dance_mode"): ("action", "dance1", 1000, "press"),
            ("RT+Y", "dance_mode"): ("action", "packed", 1000, "press"),
            ("RT+UP", "dance_mode"): ("action", "jumps1", 1000, "press"),
            ("RT+A", "supermimic_mode"): ("action", "sm_walk", 1000, "press"),
            ("RT+B", "supermimic_mode"): ("action", "sm_clap", 1000, "press"),
            ("RT+X", "supermimic_mode"): ("action", "sm_point", 1000, "press"),
            ("RT+Y", "supermimic_mode"): ("action", "sm_dance", 1000, "press"),
            ("Y", "walk_mjlab"): ("preset", "toggle", 0, "tap"),
            ("Y", "walk_rlgym"): ("preset", "toggle", 0, "tap"),
            ("Y", "supermimic_mode"): ("preset", "toggle", 0, "tap"),
            ("Y", "parkour"): ("preset", "toggle", 0, "tap"),
            ("Y", "sonic"): ("preset", "toggle", 0, "tap"),
            ("RT+A", "sonic"): ("action", "standing", 1000, "press"),
            ("RT+B", "sonic"): ("action", "walk", 1000, "press"),
            ("RT+X", "sonic"): ("action", "macarena", 1000, "press"),
            ("RT+UP", "sonic"): ("action", "slow_walk", 1000, "press"),
            ("RT", ""): ("cancel", "", 1000, "press"),
        }
        expected[("LT+RIGHT", "")] = ("policy", "parkour", 1000, "press")
        expected[("LT+UP", "parkour")] = ("planner", "bfm_stick", 1000, "press")
        for button, action in (("Y", "run_00"), ("A", "run_06"), ("B", "run_07"), ("X", "run_08")):
            expected[(f"RT+{button}", "parkour")] = ("action", action, 1000, "press")
        actual = {
            ("+".join(b["buttons"]), b.get("policy", "")):
                (b["operation"], b.get("value", ""), b.get("hold_ms", 0), b.get("trigger", "press"))
            for b in self.bindings
        }
        self.assertEqual(len(actual), len(self.bindings))
        self.assertEqual(actual, expected)

    def test_catalog(self):
        catalog = self.config["rl_policy"]["onnx_infer"]
        mapped = {binding["value"] for binding in self.bindings if binding["operation"] == "policy"}
        self.assertEqual(set(catalog["policy_names"]) - mapped, {"watch_your_step", "bfm_zero", "sonic_v1_1"})
        self.assertEqual(catalog["policies"]["watch_your_step"]["enabled_in"], ["sim"])
        self.assertTrue(mapped.issubset(catalog["policy_names"]))
        self.assertEqual(set(catalog["policies"]["hiking"].get("enabled_in", ["sim", "real"])), {"sim", "real"})
        self.assertEqual(len(mapped), 8)
        self.assertEqual(catalog["policies"]["parkour"]["enabled_in"], ["sim"])
        self.assertEqual(catalog["policies"]["instinct_tracker"]["enabled_in"], ["sim"])
        self.assertNotIn("protomotions", catalog["policy_names"])
        self.assertEqual(catalog["default_policy"], "stand")
        for name, policy in catalog["policies"].items():
            if "policy_actions" not in policy:
                self.assertTrue(policy["model_path"].endswith(".onnx"))
            self.assertEqual(policy["switch_group"], "full_body")
            if name in ("parkour", "instinct_walk"):
                self.assertEqual(policy["command"], self.config["motion_planners"]["bfm_stick"]["command"])
            elif name not in ("stand", "walk_mjlab", "walk_rlgym", "hiking", "watch_your_step"):
                self.assertEqual(policy["command"]["limits"], {"max_vx": 0, "max_vy": 0, "max_wz": 0})
        self.assertEqual(self.config["sonic_actions"]["action_names"],
                         ["standing", "pico_teleop", "slow_walk", "walk", "macarena",
                          "handshake", "wave_high", "wave_chest", "blow_kiss", "clap_short", "greeting_sequence",
                          "rhythm_1", "rhythm_2", "rhythm_3", "rhythm_4",
                          "twist", "warm_up", "street", "charleston_2",
                          "tai_chi", "gangnam_style", "sakura_sway",
                          "disco_finger_hips", "retro_twist_step"])

    def test_rgbd_planner(self):
        package = Path(__file__).resolve().parents[1]
        config = yaml.safe_load((package / "config/g1_rgbd.yaml").read_text())
        self.assertEqual(config["simulation"]["mujoco"]["scene_xml"], "scene_rgbd.xml")
        catalog = config["rl_policy"]["onnx_infer"]
        self.assertNotIn("sonic_planner", catalog["policy_names"])
        self.assertNotIn("sonic_planner", catalog["policies"])
        sonic = catalog["policies"]["sonic"]
        normal = self.config["rl_policy"]["onnx_infer"]["policies"]["sonic"]
        # RGBD simulation uses the portable decoder. The K3 decoder needs SpacemiT CPU ops.
        self.assertEqual(normal["model_path"], "policy/sonic/model_decoder_fp16.onnx")
        self.assertEqual(normal["policy_adapter"]["encoder"]["model_path"], "policy/sonic/model_encoder_routed.onnx")
        self.assertEqual(normal["policy_adapter"]["planners"], ["sonic_planner", "bfm_stick", "pico_teleop"])
        # Only the regular G1 profile authorizes voice-triggered catalog actions.
        self.assertEqual(normal["voice_action_policies"], ["supermimic_mode", "bfm_zero"])
        self.assertTrue(normal["voice_actions"])
        self.assertTrue(set(normal["voice_actions"]).issubset(self.config["sonic_actions"]["action_names"]))
        self.assertEqual(sonic, {
            **{key: value for key, value in normal.items() if key not in ("voice_actions", "voice_action_policies")},
            "model_path": "policy/sonic/model_decoder.onnx",
            "policy_adapter": {**normal["policy_adapter"], "planners": ["sonic_planner"]},
        })
        for cfg in (self.config, config):
            actions = cfg["sonic_actions"]["actions"]
            for name in cfg["sonic_actions"]["action_names"]:
                if "planner" not in actions[name]:
                    self.assertEqual(actions[name]["file"], f"policy/sonic/references/{name}")
            adapter = cfg["rl_policy"]["onnx_infer"]["policies"]["sonic"]["policy_adapter"]
            self.assertEqual(adapter["reference_file"], actions["standing"]["file"])
            self.assertEqual(cfg["motion_planners"]["sonic_planner"]["model_path"],
                             "policy/sonic/planner/planner.onnx")
        planners = [cfg["motion_planners"] for cfg in (self.config, config)]
        for group, speeds in zip(planners, [(0.6, 0.8), (0.3, 0.5)]):
            teleop = group["sonic_planner"]["command"].pop("teleop")
            self.assertEqual(teleop, {"slow_limits": [speeds[0], 0.3, 2.0], "fast_limits": [speeds[1], 0.3, 2.0]})
            self.assertEqual(group["sonic_planner"]["command"]["limits"]["max_wz"], 2.0)
        self.assertEqual(planners[0]["sonic_planner"], planners[1]["sonic_planner"])
        self.assertEqual(catalog["policies"]["dance_mode"]["enabled_in"], ["sim"])

    def test_parkour_is_simulation_only(self):
        parkour = self.config["rl_policy"]["onnx_infer"]["policies"]["parkour"]
        for action in parkour["policy_actions"]["actions"].values():
            self.assertEqual(action["enabled_in"], ["sim"])
        sources = self.config["operator_service"]["camera_preview"]["sources"]
        preview = {source["policy"]: source for source in sources}
        self.assertNotIn("real_rtsp", preview["parkour"])
        self.assertIn("real_rtsp", preview["hiking"])

    def test_parkour_uses_one_locoft_actor_and_shared_planner(self):
        policies = self.config["rl_policy"]["onnx_infer"]["policies"]
        self.assertIn("scene_parkour.xml", self.config["simulation"]["mujoco"]["scene_files"])
        for name in ("instinct_walk", "instinct_tracker"):
            policy = policies[name]
            self.assertEqual(policy["enabled_in"], ["sim"])
            self.assertEqual(policy["model_path"], "policy/instinctmj/sdk_actor_14750.onnx")
            self.assertEqual(policy["action_joint_index"][:3], [14, 13, 12])
            self.assertEqual(policy["policy_adapter"]["joint_signs"], [-1] * 3 + [1] * 26)
        walk = policies["instinct_walk"]["policy_adapter"]
        self.assertEqual(walk["auto_planner"], "bfm_stick")
        self.assertEqual(walk["waist_yaw_roll_pitch"], [12, 13, 14])
        self.assertEqual(walk["waist_offset"], [-0.0039635, 0, 0.044])
        self.assertEqual(policies["parkour"]["policy_actions"]["idle_policy"], "instinct_walk")

    def test_motion_planners(self):
        catalog = self.config["rl_policy"]["onnx_infer"]
        planners = self.config["motion_planners"]
        self.assertEqual(set(planners), {"bfm_stick", "sonic_planner", "gr00t", "pico_teleop"})
        for entry in (planners["bfm_stick"], catalog["policies"]["sonic"],
                      catalog["policies"]["supermimic_mode"], catalog["policies"]["bfm_zero"]):
            self.assertCountEqual(entry.get("enabled_in", ["sim", "real"]), ["sim", "real"])
        policy = catalog["policies"]["bfm_zero"]
        self.assertEqual(policy["model_path"], "policy/bfm_zero/k3/actor_int8.onnx")
        self.assertEqual(policy["runtime"], {"provider": "cpu", "threads": 1, "ort_spinning": False})
        self.assertEqual(planners["sonic_planner"]["type"], "sonic_planner")
        self.assertEqual(planners["sonic_planner"]["category"], "realtime")
        self.assertIn("规划", planners["sonic_planner"]["display_name"])
        listed = {name: policy["policy_adapter"].get("planners", [])
                  for name, policy in catalog["policies"].items() if "policy_adapter" in policy}
        self.assertEqual({name: names for name, names in listed.items() if names}, {
            "sonic_v1_1": ["sonic_planner", "bfm_stick", "gr00t"],
            "sonic": ["sonic_planner", "bfm_stick", "pico_teleop"], "supermimic_mode": ["bfm_stick"],
            "bfm_zero": ["bfm_stick"], "parkour": ["bfm_stick"], "instinct_walk": ["bfm_stick"]})
        # Mobile manipulation is exposed separately from joystick planners.
        self.assertEqual(self.config["brain_runtime"]["source"], "vla")
        self.assertEqual(self.config["brain_runtime"]["planner"], "gr00t")
        latent = self.config["vla_runtime"]["action"]["latent"]
        encoder = catalog["policies"]["sonic_v1_1"]["policy_adapter"]["encoder"]
        self.assertEqual(latent["space"], encoder["latent_space"])
        self.assertEqual(latent["dim"], encoder["latent_dim"])
        self.assertEqual(planners["gr00t"]["type"], "brain")
        self.assertEqual(planners["gr00t"]["reference_type"], "latent/v1")
        self.assertEqual(self.config["vla_runtime"]["reference_type"], planners["gr00t"]["reference_type"])
        self.assertEqual(planners["gr00t"]["category"], "realtime")
        self.assertEqual(planners["gr00t"]["enabled_in"], ["sim"])
        self.assertEqual(catalog["policies"]["sonic_v1_1"]["enabled_in"], ["sim"])
        for name, policy in catalog["policies"].items():
            # A planner is registered once under motion_planners, not inside a policy.
            self.assertNotIn("planner", policy.get("policy_adapter", {}), name)
            auto = policy.get("policy_adapter", {}).get("auto_planner")
            self.assertEqual(auto, "bfm_stick" if name == "instinct_walk" else None, name)
        self.assertNotIn("sonic_planner", catalog["policies"])
        bound = [(b["value"], b.get("policy", "")) for b in self.bindings if b["operation"] == "planner"]
        self.assertCountEqual(bound, [("bfm_stick", "sonic"), ("bfm_stick", "supermimic_mode"),
                                      ("bfm_stick", "bfm_zero"), ("sonic_planner", "sonic"), ("bfm_stick", "parkour")])

    def test_mobile_manipulation(self):
        policy = self.config["rl_policy"]["onnx_infer"]["policies"]["sonic_v1_1"]
        self.assertEqual(policy["policy_adapter"]["catalog"], "sonic_actions")
        planner = self.config["motion_planners"]["gr00t"]
        self.assertTrue(planner["requires_auxiliary"])
        self.assertTrue(planner["command"]["instruction_mode"])
        presets = planner["command"]["presets"]
        self.assertEqual([(p["key"], p["sim_goal"]) for p in presets], [("open_drawer", 1), ("close_drawer", 2)])
        self.assertEqual([p["display_name"] for p in presets], ["拉开抽屉", "关抽屉"])
        self.assertEqual({p["group"] for p in presets}, {"抽屉柜"})
        self.assertIn("打开抽屉", presets[0]["aliases"])
        self.assertIn("关上抽屉", presets[1]["aliases"])
        self.assertTrue(all(p["instruction"].isascii() for p in presets))
        # The simulation harness assigns temporary ports. Check the shipped configuration too.
        sim = self.config["simulation"]["mujoco"]
        perception = self.config["perception"]
        brain = self.config["vla_runtime"]
        camera = next(c for c in sim["cameras"] if c["name"] == brain["camera"]["model_input"])
        self.assertIn("scene_office.xml", sim["scene_files"])
        self.assertIn("scene_locomanilab.xml", sim["scene_files"])
        preview = next(s for s in self.config["operator_service"]["camera_preview"]["sources"]
                       if s.get("planner") == "gr00t")
        self.assertEqual(preview["policy"], "sonic_v1_1")
        self.assertEqual(preview["sim_camera"], camera["name"])
        ports = set()
        for source, target in [(camera["endpoint"], brain["camera"]["endpoint"]),
                               (planner["state_endpoint"], brain["state_endpoint"]),
                               (brain["action_endpoint"], planner["action_endpoint"])]:
            self.assertEqual(source.replace("*", "127.0.0.1"), target)
            ports.add(target)
        self.assertEqual(len(ports), 3)
        for key in ["foothold_grid", "pelvis_velocity"]:
            self.assertNotIn(perception[key]["sim_endpoint"], ports)
        for stream in sim["additional_depth_streams"]:
            self.assertNotIn(stream["preview_endpoint"], ports)

    def test_pico_teleop(self):
        planner = self.config["motion_planners"]["pico_teleop"]
        brain = self.config["pico_runtime"]
        self.assertEqual((planner["type"], planner["category"]), ("brain", "realtime"))
        self.assertEqual(planner["enabled_in"], ["sim", "real"])
        self.assertTrue(planner["instruction"])
        self.assertEqual(planner["reference_type"], "smpl_window/v1")
        self.assertEqual(brain["reference_type"], planner["reference_type"])
        # Both processes run on one machine, so the robot state and the operator's poses stay on it.
        for key in ("state_endpoint", "action_endpoint"):
            self.assertEqual(planner[key], brain[key])
            self.assertTrue(planner[key].startswith("tcp://127.0.0.1:"))
        # Both ends name the port, and no other stream uses it.
        settings = yaml.safe_dump(self.config)
        for endpoint in (planner["state_endpoint"], planner["action_endpoint"]):
            self.assertEqual(settings.count(endpoint[endpoint.rindex(":"):]), 2)
        # The operator starts it from the actions of SONIC, right after the standing action.
        catalog = self.config["sonic_actions"]
        self.assertEqual(catalog["action_names"][:2], ["standing", "pico_teleop"])
        self.assertEqual(catalog["actions"]["pico_teleop"],
                         {"display_name": "遥操", "planner": "pico_teleop", "enabled_in": ["sim", "real"]})
        sonic = self.config["rl_policy"]["onnx_infer"]["policies"]["sonic"]["policy_adapter"]
        self.assertEqual(sonic["catalog"], "sonic_actions")
        self.assertIn("pico_teleop", sonic["planners"])

    def test_locomode_commands_and_motion_actions(self):
        policies = self.config["rl_policy"]["onnx_infer"]["policies"]
        self.assertEqual(policies["stand"]["command"]["scale"], [1.0, 1.0, 1.0])
        self.assertEqual(policies["stand"]["command"]["limits"],
                         {"min_vx": -0.4, "max_vx": 0.7, "max_vy": 0.4, "max_wz": 1.57})
        for name in ("dance", "kungfu"):
            self.assertEqual(policies[name]["action_blend_ratio"], 1.0)

    def test_modes_wait_for_explicit_actions(self):
        catalog = self.config["rl_policy"]["onnx_infer"]
        policies = catalog["policies"]
        for mode in catalog["policy_names"]:
            self.assertIn("运控", policies[mode]["display_name"])
        dance = policies["dance_mode"]["policy_actions"]
        self.assertEqual(dance["idle_policy"], "stand")
        self.assertEqual(dance["action_names"], ["dance", "kungfu", "dance1", "packed", "jumps1"])
        parkour = policies["parkour"]["policy_actions"]
        self.assertEqual(parkour["action_names"], ["run_00", "run_06", "run_07", "run_08"])
        self.assertEqual(set(parkour["actions"]), set(parkour["action_names"]))
        self.assertEqual([parkour["actions"][key]["display_name"] for key in parkour["action_names"]],
                         ["前滚", "跪撑上台", "跳坐", "翻越"])
        for mode in ("dance_mode", "parkour"):
            actions = policies[mode]["policy_actions"]
            for key in actions["action_names"]:
                target = actions["actions"][key]["policy"]
                self.assertNotIn(target, catalog["policy_names"])
                self.assertNotIn("prerequisite", policies[target])
                self.assertNotIn("return_policy", policies[target])
            bound = {b["value"] for b in self.bindings
                     if b["operation"] == "action" and b.get("policy") == mode}
            self.assertEqual(bound, set(actions["action_names"]))

    def test_supermimic_catalog(self):
        policy = self.config["rl_policy"]["onnx_infer"]["policies"]["supermimic_mode"]
        self.assertNotIn("policy_actions", policy)
        self.assertEqual(policy["policy_adapter"], {"type": "supermimic", "catalog": "supermimic_actions",
                                                    "planners": ["bfm_stick"], "anchor_body_index": 0})
        home = self.config["behavior_manager"]["home"]
        self.assertEqual(policy["target_position_lower"], home["target_position_lower"])
        self.assertEqual(policy["target_position_upper"], home["target_position_upper"])
        self.assertNotIn("zero_target_pos", policy)
        catalog = self.config["supermimic_actions"]
        self.assertEqual(catalog["default_action"], "sm_standby")
        self.assertEqual(catalog["action_names"],
                         ["sm_standby", "sm_walk", "sm_clap", "sm_point", "sm_dance", "sm_langzi_tiqiu",
                          "sm_handshake", "sm_wave_high", "sm_wave_chest", "sm_blow_kiss", "sm_clap_short",
                          "sm_greeting_sequence",
                          "sm_rhythm_1", "sm_rhythm_2", "sm_rhythm_3", "sm_rhythm_4",
                          "sm_twist", "sm_warm_up", "sm_street", "sm_charleston_2",
                          "sm_tai_chi", "sm_gangnam_style", "sm_sakura_sway",
                          "sm_disco_finger_hips", "sm_retro_twist_step"])
        self.assertEqual(list(catalog["actions"]), catalog["action_names"])
        for name, action in catalog["actions"].items():
            self.assertEqual(action["file"], f"policy/supermimic/references/{name.removeprefix('sm_')}.npz")
        bound = {b["value"] for b in self.bindings
                 if b["operation"] == "action" and b.get("policy") == "supermimic_mode"}
        self.assertEqual(bound, {"sm_walk", "sm_clap", "sm_point", "sm_dance"})

    def test_unique_yaml_keys(self):
        package = Path(__file__).resolve().parents[1]

        def visit(node):
            if isinstance(node, yaml.MappingNode):
                keys = [key.value for key, _value in node.value]
                self.assertEqual(len(keys), len(set(keys)), str(node.start_mark))
                for _key, value in node.value:
                    visit(value)
            elif isinstance(node, yaml.SequenceNode):
                for value in node.value:
                    visit(value)

        visit(yaml.compose((package / "config/g1.yaml").read_text()))

    def test_physical_keys(self):
        self.assertEqual(self.config["operator_gamepad"]["button_codes"], {"CAPTURE": 317})
        self.assertFalse(any("M" in b["buttons"] for b in self.bindings))
        self.assertFalse(any(b["buttons"] == ["BACK", "START"] for b in self.bindings))

    def test_speed_presets_only_increase_forward_speed(self):
        teleop = self.config["operator_service"]["teleop"]
        self.assertEqual(teleop["slow_limits"], [0.6, 0.3, 0.5])
        self.assertEqual(teleop["fast_limits"], [1.0, 0.3, 0.5])
        self.assertEqual(teleop["acceleration"], [1.0, 1.0, 2.0])
        self.assertEqual(teleop["deceleration"], [2.5, 0.5, 2.5])
        # Velocity commands go to a walking policy or, while it runs, to a registered planner.
        receivers = dict(self.config["rl_policy"]["onnx_infer"]["policies"])
        receivers.update(self.config["motion_planners"])
        forward_limits = {"stand": 0.7, "walk_mjlab": 1.0, "walk_rlgym": 0.8, "sonic_planner": 0.8}
        reverse_limits = {"stand": 0.4, "walk_mjlab": 0.5, "walk_rlgym": 0.6, "sonic_planner": 0.3}
        for name, forward in forward_limits.items():
            with self.subTest(receiver=name):
                limits = receivers[name]["command"]["limits"]
                presets = receivers[name]["command"].get("teleop", teleop)
                self.assertEqual(limits["min_vx"], -reverse_limits[name])
                self.assertEqual(limits["max_vx"], forward)
                self.assertEqual(min(presets["slow_limits"][0], limits["max_vx"]),
                                 0.7 if name == "stand" else 0.6)
                self.assertEqual(min(presets["fast_limits"][0], limits["max_vx"]), forward)
                for preset in ("slow_limits", "fast_limits"):
                    self.assertEqual(max(-presets[preset][0], limits["min_vx"]), -reverse_limits[name])
                self.assertGreaterEqual(limits["max_vy"], 0.3)
                self.assertGreaterEqual(limits["max_wz"], 0.5)


if __name__ == "__main__":
    unittest.main()
