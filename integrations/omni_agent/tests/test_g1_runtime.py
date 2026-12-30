# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Run against the actual SDK fast path and the G1 runtime. No audio device or robot required."""

import asyncio
from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import g1_agent
import g1_site
from g1_runtime.body import Body, Refusal
from g1_runtime.catalog import ACTIONS, PROFILE, descriptor, exclusions
from g1_runtime.interlock import StopRecord
from g1_runtime.operator import MotionNotReady, Rejected
from g1_runtime.server import Server, local_command, local_control, operator_stop
from test_voice_actions import SimulatedHmi


@unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
class Phrases(unittest.TestCase):
    def setUp(self):
        from g1_core import build_core
        from robot_brain.catalog import from_body

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        args = SimpleNamespace(text=False, voice_socket=root / "voice.sock", planner=None, stop_source=None)
        (root / "robot.toml").write_text(g1_agent.configuration(args))
        self.core = build_core(root)
        for name in ACTIONS:
            cap = from_body(descriptor(name))
            self.core.catalog.items[cap.id] = cap

    def test_routing(self):
        brain = self.core.fast
        for phrase, name in [
            ("握手", "handshake"), ("胸前挥手", "wave_chest"), ("挥手鼓掌飞吻", "greeting"),
            ("长鼓掌", "clap_long"), ("慢走", "slow_walk"), ("走路", "walk"), ("待命", "standby"),
            ("打个招呼", "wave"), ("给大家挥挥手", "wave"), ("鼓掌。", "clap"),
            ("跟大家挥个手", "wave"), ("挥挥手", "wave"), ("帮我鼓个掌", "clap"), ("来个飞吻", "kiss")
        ]:
            decision = brain.decide(phrase)
            self.assertEqual(decision.kind, "act", phrase)
            self.assertEqual([m.cap.id for m in decision.matches], ["body:" + name])
        for phrase in ("U掌.", "来个飞闻。", "来个飞。", "."):
            self.assertEqual(brain.decide(phrase).kind, "slow", phrase)
        for online in (False, True):
            brain.judge = SimpleNamespace(ready=online)
            self.assertEqual(brain.decide("跳个舞").kind, "slow")
            self.assertFalse(brain.dismisses("待命"))
            self.assertTrue(brain.dismisses("退下"))
            for phrase in ("律动二", "律动3", "律动四", "扭扭舞", "樱花胜利摇摆", "樱花摇摆"):
                self.assertEqual(brain.decide(phrase).kind, "slow", phrase)
            for phrase in ("停下", "别动", "别跳了", "亭下"):
                self.assertEqual(brain.decide(phrase).kind, "stop", phrase)
            for phrase in ("鼓掌再挥手", "拍手再挥手", "跳个舞再挥挥手", "握个手再挥手",
                           "去厨房挥手", "去会议室跟大家挥手", "拿个杯子挥挥手", "不要挥手",
                           "不挥手", "我不想让你挥手", "我没叫你挥手", "我在教你挥手", "我说挥手你就挥手",
                           "她教你招招手", "谢谢你", "唱首歌", "不需要打招呼",
                           "你会挥手吗", "先挥手再鼓掌", "向前走一米", "左转九十度", "街舞", "行走转身", "低姿前进",
                           "查尔斯顿 2", "迪斯科摇摆", "玛卡莲娜舞", "复古扭步"):
                self.assertEqual(brain.decide(phrase).kind, "slow", phrase)

    def test_entire_site_inventory(self):
        fast = tomllib.loads(PROFILE.with_name("robot.toml").read_text())["core"]["fast"]
        direct = {f"body:{k}" for k, v in ACTIONS.items() if "confirm" not in v}
        elevated = {f"body:{k}" for k, v in ACTIONS.items() if "confirm" in v}
        self.assertEqual((len(direct), len(elevated)), (25, 5))
        self.assertEqual(set(fast["judge_labels"]), direct | {"stop", "none"})
        brain = self.core.fast
        self.assertEqual(len(brain.phrases), 150)
        self.assertEqual(set(brain.phrases.values()), direct | {"stop"})
        for phrase, target in brain.phrases.items():
            with self.subTest(phrase=phrase):
                self.assertFalse(brain.dismisses(phrase))
                decision = brain.decide(phrase + "。")
                if target == "stop":
                    self.assertEqual(decision.kind, "stop")
                else:
                    self.assertEqual(decision.kind, "act")
                    self.assertEqual([m.cap.id for m in decision.matches], [target])
        for cap_id in elevated:
            cap = self.core.catalog.get(cap_id)
            self.assertEqual(self.core.authority.check("fast", cap).verdict, "deny")
            self.assertEqual(self.core.authority.check("planner", cap).verdict, "confirm")

    def test_judge_failure_cannot_enable_partial_matches(self):
        brain = self.core.fast
        for phrase in ("想看一下胸前挥手", "挥手鼓掌飞吻一下"):
            self.assertEqual(brain.decide(phrase).kind, "slow")
            brain.judge = SimpleNamespace(ready=True)
            decision = brain.decide(phrase)
            self.assertEqual(decision.kind, "ask")
            self.assertEqual(brain.fallback(decision, "timeout").kind, "slow")
            brain.judge = None

    def test_invalid_site_overrides(self):
        from g1_core import vocabulary

        for phrases, misheard in [({"热舞": "body:twist"}, {}), ({"演示": "body:unknown"}, {}),
                                  ({"握手": "body:wave", "握手。": "body:kiss"}, {}),
                                  ({}, {"挥手": "停下"})]:
            with self.assertRaises(ValueError):
                vocabulary(SimpleNamespace(phrases=phrases, misheard=misheard))

    @unittest.skipUnless(find_spec("yaml"), "requires PyYAML")
    def test_hmi_and_body_have_the_same_allowlist(self):
        import yaml

        cfg = yaml.safe_load((PROFILE.parents[2] / "config/g1.yaml").read_text())
        policies = cfg["rl_policy"]["onnx_infer"]["policies"]
        catalog = []
        for name, policy in policies.items():
            if "voice_action_policies" not in policy:
                continue
            keys = {v[name] for v in ACTIONS.values() if name in v}
            self.assertEqual(keys, set(policy.get("voice_actions", [])))
            if keys:
                group = cfg[policy["policy_adapter"]["catalog"]]
                for key in keys:
                    self.assertIn(key, group["action_names"])
                    self.assertIn("real", group["actions"][key].get("enabled_in", ["real"]))
            catalog.append(dict(policy, name=name, actions=[{"key": k} for k in keys]))
        self.assertEqual(len(catalog), 5)
        for origin in catalog:
            hmi = SimulatedHmi(origin["name"])
            hmi.catalog["policies"] = catalog
            body = Body(hmi)
            self.assertEqual(len(body.caps), 30)
            self.assertTrue(all(c["available"] for c in body.caps))
            self.assertEqual(body.action_policy("clap_long"), "supermimic_mode")
            self.assertEqual(body.action_policy("raise_arm"), "bfm_zero")
            self.assertEqual(body.action_policy("slow_walk"), "sonic")
            self.assertEqual(body.key("walk"), "sm_walk")


class Session(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.op = SimulatedHmi()
        self.body = Body(self.op, authorized=False)
        self.peer = object()

    async def submit(self):
        lease = await self.body.command(self.peer, "lease.acquire", {})
        args = dict(action_key="wave-1", epoch=lease["epoch"], args={}, capability_id="wave")
        await self.body.command(self.peer, "action.submit", args)

    def walk(self):
        self.op.catalog["policies"][0]["switch_group"] = "body"
        self.op.catalog["policies"].append(
            dict(name="stand", switch_group="body", voice_action_policies=["sonic"], actions=[])
        )
        self.op.status["policy"] = "stand"
        self.body = Body(self.op)

    async def switched(self, name):
        self.assertEqual(self.op.calls[-1], ("policy", {"policy": name}))
        self.op.status["request"]["phase"] = "completed"
        self.op.status["policy"] = name
        await self.body.poll()
        self.assertTrue(self.body.authorized)
        self.assertEqual(self.op.calls[-1][0], "policy")
        self.body.switched_at -= 1
        await self.body.poll()

    async def test_acquire_rechecks_voice_grant_before_any_dispatch(self):
        for grant, held, switching in ((0, True, False), (9, True, True), (0, False, False)):
            with self.subTest(grant=grant, held=held, switching=switching):
                self.op = SimulatedHmi()
                self.body = Body(self.op, authorized=False)
                if switching:
                    self.walk()
                auth = dict(source="voice", grant=8, returning=False)
                self.op.registered = True
                self.op.status.update(automation=auth)
                await self.body.poll()
                await self.submit()
                request = self.op.request

                async def race(op, **args):
                    reply = await request(op, **args)
                    if op == "acquire":
                        auth["grant"] = grant
                        if not held:
                            self.op.status.update(owner="web", owns_control=False)
                    return reply

                self.op.request = race
                await self.body.poll()
                self.assertEqual([c[0] for c in self.op.calls], ["acquire", "release"] if held else ["acquire"])
                self.assertFalse(self.body.authorized)
                self.assertIsNone(self.body.holder)
                self.assertIsNone(self.body.active)
                self.assertEqual(self.body.actions["wave-1"]["code"], "ownership_lost")

    def quiet_frame(self, sequence):
        self.op.observe(dict(stream_id=1, sequence=sequence, available=True, fresh=True,
                             joint_positions=[0]*29, joint_velocities=[0]*29,
                             orientation=[1, 0, 0, 0], angular_velocity=[0]*3))

    async def test_takeover_requires_quiet_frames_after_return(self):
        self.op.monitoring = self.op.registered = True
        auth = dict(source="voice", grant=8, returning=False)
        self.op.status.update(automation=auth)
        self.quiet_frame(1)
        self.op.quiet_since -= 0.25
        self.quiet_frame(2)
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        self.op.ack("PLAYING")
        await self.body.poll()
        auth.update(source="manual", grant=0, returning=True)
        self.op.status.update(owner="web", owns_control=False)
        self.op.ack("BLEND_OUT")
        await self.body.poll()
        self.op.status["interaction"]["phase"] = "FINISHED"
        self.quiet_frame(3)
        await self.body.poll()
        auth["returning"] = False
        await self.body.poll()
        self.quiet_frame(3)
        await self.body.poll()
        self.assertFalse(self.body.idle.is_set())
        self.assertFalse(self.body.state()["stopped"])
        self.assertIsNone(self.op.quiet_since)
        self.quiet_frame(4)
        await self.body.poll()
        self.assertIsNotNone(self.body.active)
        self.op.quiet_since -= 0.25
        self.quiet_frame(5)
        await self.body.poll()
        self.assertTrue(self.body.state()["stopped"])
        self.assertTrue(self.body.actions["wave-1"]["halted"])
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "interaction"])

    async def test_cancel_during_policy_blend_waits_without_replay(self):
        self.walk()
        await self.submit()
        await self.body.poll()
        self.op.status.update(policy="sonic")
        self.op.status["request"]["phase"] = "completed"
        await self.body.poll()
        await self.body.command(self.peer, "action.cancel", {"action_key": "wave-1"})
        self.body.switched_at -= 0.25
        await self.body.poll()
        await self.body.poll()
        self.assertFalse(self.body.state()["motion_ready"])
        args = dict(action_key="wave-2", epoch=self.body.epoch, args={}, capability_id="wave")
        with self.assertRaisesRegex(Refusal, "busy|blocked"):
            await self.body.command(self.peer, "action.submit", args)
        self.body.switched_at -= 0.3
        await self.body.poll()
        self.assertTrue(self.body.state()["motion_ready"])
        self.assertEqual(self.body.actions["wave-1"]["state"], "canceled")
        self.assertTrue(self.body.actions["wave-1"]["halted"])
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "policy", "release"])
        await self.body.command(self.peer, "action.submit", args)
        await self.body.poll()
        self.assertEqual(self.op.calls[-1][0], "interaction")

    async def test_cancel_withdraws_pending_switch_and_waits_for_actual_policy(self):
        self.walk()
        await self.submit()
        await self.body.poll()
        self.body.cancel("brain_cancel")
        await self.body.poll()
        self.assertFalse(self.op.status["owns_control"])
        self.op.status["request"]["phase"] = "cancelled"
        await self.body.poll()
        self.assertFalse(self.body.state()["motion_ready"])
        await asyncio.sleep(0.51)
        await self.body.poll()
        self.assertTrue(self.body.state()["motion_ready"])
        self.assertEqual(self.body.actions["wave-1"]["state"], "canceled")
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "policy", "release"])

    async def test_switch_cancel_timeout_revokes_grant(self):
        self.walk()
        self.op.registered = True
        auth = dict(source="voice", grant=8, returning=False)
        self.op.status.update(automation=auth)
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        self.op.status.update(policy="sonic")
        self.op.status["request"]["phase"] = "completed"
        await self.body.poll()
        self.body.cancel("brain_cancel")
        self.body.cancel_deadline = 0
        request = self.op.request

        async def disarm(op, **args):
            if op == "voice_disarm":
                auth["grant"] = 0
                self.op.status.update(owner="", owns_control=False)
            else:
                await request(op, **args)

        self.op.request = disarm
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertFalse(auth["grant"])
        self.assertFalse(self.body.actions["wave-1"]["halted"])
        self.assertFalse(self.body.state()["stopped"])
        self.assertFalse(self.body.can_start())

    async def test_history_eviction_never_replays_a_key(self):
        self.addCleanup(self.body.close)
        self.body.arm()
        lease = await self.body.command(self.peer, "lease.acquire", {})
        first = dict(action_key="0", epoch=lease["epoch"], args={}, capability_id="wave")
        for i in range(70):
            await self.body.command(self.peer, "action.submit", dict(first, action_key=str(i)))
            if i < 69:
                self.body.finish("succeeded", "completed")
        self.assertLessEqual(len(self.body.actions), 32)
        recent = await self.body.command(self.peer, "actions.list", {})
        self.assertEqual([a["action_key"] for a in recent["actions"]], [str(i) for i in range(38, 70)])
        self.assertIs(self.body.actions["69"], self.body.active)
        self.body.finish("succeeded", "completed")
        replay = await self.body.command(self.peer, "action.submit", first)
        self.assertEqual(replay, dict(action_key="0", state="succeeded"))
        self.assertIsNone(self.body.active)
        with self.assertRaisesRegex(Refusal, "action_key_reused"):
            await self.body.command(self.peer, "action.submit", dict(first, capability_id="handshake"))
        self.body.disarm()
        self.body.arm()
        lease = await self.body.command(self.peer, "lease.acquire", {})
        with self.assertRaisesRegex(Refusal, "action_key_reused"):
            await self.body.command(self.peer, "action.submit", dict(first, epoch=lease["epoch"]))
        self.assertFalse(self.op.calls)

    async def test_playback_refusal_after_switch_withdraws_without_replaying(self):
        self.walk()
        self.op.registered = True
        auth = dict(source="voice", grant=8, returning=False)
        self.op.status.update(automation=auth)
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        calls = []

        async def veto(op, **args):
            calls.append(op)
            if op == "interaction":
                raise MotionNotReady("interaction: not_ready")
            self.assertEqual(op, "voice_disarm")
            self.op.status.update(owns_control=False, owner="")
            auth.update(grant=0, returning=True, source="none")

        self.op.request = veto
        await self.switched("sonic")
        self.assertFalse(self.body.authorized)
        await self.body.poll()
        self.assertEqual(self.body.active["state"], "canceling")
        auth.update(returning=False)
        await self.body.poll()
        self.assertIsNone(self.body.active)
        self.assertEqual(self.body.actions["wave-1"]["state"], "canceled")
        self.assertTrue(self.body.halted)
        self.assertIsNone(self.body.latch)
        self.assertEqual(calls, ["interaction", "voice_disarm"])

    async def test_voice_prerequisite_holds_grant_without_dispatch(self):
        self.walk()
        self.op.registered = True
        auth = dict(source="voice", grant=3, returning=False)
        self.op.status.update(automation=auth)
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        self.op.status["policy"] = "warmup"
        auth["voice_prerequisite"] = "warmup"
        self.body.last_renew -= 1
        await self.body.poll()
        self.assertTrue(self.body.authorized)
        self.assertEqual(self.body.policy, "stand")
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "policy", "renew"])
        del auth["voice_prerequisite"]
        self.op.status["policy"] = "sonic"
        self.op.status["request"]["phase"] = "completed"
        await self.body.poll()
        self.body.switched_at -= 1
        await self.body.poll()
        self.assertEqual(self.op.calls[-1], ("interaction", {"action": "wave_high"}))

    async def test_takeover_can_confirm_stop_on_non_voice_prerequisite(self):
        self.walk()
        self.op.registered = True
        auth = dict(source="voice", grant=3, returning=False)
        self.op.status.update(automation=auth)
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        self.op.status.update(policy="warmup", owner="android", owns_control=False)
        self.op.status["request"]["phase"] = "cancelled"
        auth.update(source="manual", grant=0, returning=True)
        await self.body.poll()
        self.assertTrue(self.body.active)
        auth["returning"] = False
        self.op.status["velocity"]["vx"] = 0.1
        await self.body.poll()
        self.assertTrue(self.body.active)
        self.op.status["velocity"]["vx"] = 0
        await self.body.poll()
        self.assertIsNotNone(self.body.active)
        await asyncio.sleep(0.51)
        await self.body.poll()
        self.assertIsNone(self.body.active)
        self.assertEqual(self.body.actions["wave-1"]["state"], "canceled")
        self.assertTrue(self.body.state()["stopped"])
        self.assertFalse(self.body.authorized)
        self.op.status["owner"] = ""
        self.assertFalse(self.body.can_start())
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "policy"])

    async def test_prerequisite_cannot_cover_another_switch(self):
        self.walk()
        self.op.registered = True
        self.op.status.update(automation=dict(source="voice", grant=3, returning=False))
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        self.op.status["policy"] = "warmup"
        self.op.status["automation"]["voice_prerequisite"] = "warmup"
        self.op.status["request"]["sequence"] += 1

        async def withdraw(op, **args):
            self.assertEqual(op, "voice_disarm")
            self.op.status["automation"]["grant"] = 0

        self.op.request = withdraw
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertEqual(self.op.status["automation"]["grant"], 0)

    async def test_wave_stays_on_sonic_and_releases_control(self):
        self.walk()
        await self.submit()
        await self.body.poll()
        await self.switched("sonic")
        self.assertEqual(self.op.calls[-1], ("interaction", {"action": "wave_high"}))
        self.op.ack("FINISHED")
        await self.body.poll()
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "policy", "interaction", "release"])
        self.assertEqual(self.body.policy, "sonic")
        self.assertFalse(self.op.status["owns_control"])
        self.assertTrue(self.body.authorized)
        self.assertEqual(self.body.actions["wave-1"]["state"], "succeeded")

    async def test_followup_wave_uses_supermimic_after_long_clap(self):
        sonic = self.op.catalog["policies"][0]
        sonic.update(switch_group="body", voice_action_policies=["supermimic_mode"])
        keys = ["sm_clap", "sm_wave_high"]
        self.op.catalog["policies"].append(dict(
            name="supermimic_mode", switch_group="body", voice_action_policies=["sonic"],
            voice_actions=keys, actions=[{"key": key} for key in keys],
        ))
        self.body.arm()
        lease = await self.body.command(self.peer, "lease.acquire", {})
        for name, key in (("clap_long", "sm_clap"), ("wave", "sm_wave_high")):
            args = dict(action_key=name, epoch=lease["epoch"], capability_id=name, args={})
            await self.body.command(self.peer, "action.submit", args)
            await self.body.poll()
            if name == "clap_long":
                await self.switched("supermimic_mode")
            self.assertEqual(self.op.calls[-1], ("interaction", {"action": key}))
            self.op.ack("FINISHED")
            await self.body.poll()
            self.assertEqual(self.body.actions[name]["state"], "succeeded")
            self.assertTrue(self.body.state()["motion_ready"])
        self.assertEqual([op for op, _ in self.op.calls], [
            "acquire", "policy", "interaction", "release", "acquire", "interaction", "release",
        ])

    async def test_no_fallback_outside_group_or_missing_action(self):
        self.walk()
        self.op.catalog["policies"][0]["switch_group"] = "other"
        self.assertFalse(self.body.capabilities())
        self.op.catalog["policies"][0].update(switch_group="body", actions=[])
        with self.assertRaisesRegex(Refusal, "unavailable"):
            await self.submit()
        self.assertFalse(self.op.calls)

    async def test_takeover_during_switch_does_not_play_or_restore(self):
        self.walk()
        await self.submit()
        await self.body.poll()
        self.op.status.update(policy="sonic", owner="android#4", owns_control=False)
        self.op.status["request"]["phase"] = "completed"
        await self.body.poll()
        self.op.status["owner"] = ""
        await self.body.poll()
        self.assertFalse(self.body.state()["stopped"])
        await asyncio.sleep(0.51)
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertEqual(self.body.actions["wave-1"]["state"], "canceled")
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "policy"])

    async def test_no_action_on_replaced_policy_receipt(self):
        self.walk()
        await self.submit()
        await self.body.poll()
        self.op.status["request"]["sequence"] += 1
        with self.assertRaises(Rejected):
            await self.body.poll()
        self.assertEqual([op for op, _ in self.op.calls], ["acquire", "policy"])

    async def test_takeover_waits_for_confirmed_return_without_second_cancel(self):
        self.op.registered = True
        authority = dict(source="none", grant=3, returning=False)
        self.op.status.update(automation=authority)
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        self.op.ack("PLAYING")
        await self.body.poll()
        self.op.status.update(owner="web#2", owns_control=False)
        authority.update(source="manual", grant=0, returning=True)
        self.op.ack("BLEND_OUT")
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertIsNotNone(self.body.active)
        self.op.status["interaction"]["phase"] = "FINISHED"
        await self.body.poll()
        self.assertIsNotNone(self.body.active)
        authority["returning"] = False
        await self.body.poll()
        self.assertTrue(self.body.halted)
        self.assertEqual(self.body.actions["wave-1"]["code"], "ownership_lost")
        self.assertEqual([c[0] for c in self.op.calls], ["acquire", "interaction"])
        self.op.status.update(owner="")
        authority.update(source="none")
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        authority.update(grant=7)
        await self.body.poll()
        self.assertTrue(self.body.authorized)

    async def test_old_grant_cannot_rearm_after_withdrawal(self):
        self.op.registered = True
        self.op.status.update(automation=dict(source="none", grant=3))
        await self.body.poll()
        self.body.disarm()

        async def withdraw(op, **args):
            self.assertEqual(op, "voice_disarm")
            self.op.status["automation"]["grant"] = 0

        self.op.request = withdraw
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertEqual(self.op.status["automation"]["grant"], 0)

    async def test_cancel_races_natural_completion(self):
        self.body.arm()
        await self.submit()
        await self.body.poll()
        self.op.ack("PLAYING")
        await self.body.poll()
        request = self.op.request

        async def finish(op, **args):
            if op == "cancel":
                self.op.status["interaction"]["phase"] = "FINISHED"
                raise Rejected("not_ready")
            return await request(op, **args)

        self.op.request = finish
        self.body.cancel("brain_cancel")
        await self.body.poll()
        self.assertIsNotNone(self.body.active)
        await self.body.poll()
        self.assertTrue(self.body.halted)
        self.assertIsNone(self.body.active)

    async def test_latched_stop_waits_for_service_disarm(self):
        self.op.monitoring = self.op.registered = True
        self.quiet_frame(1)
        self.op.quiet_since -= 0.25
        self.quiet_frame(2)
        access = dict(source="none", grant=1)
        self.op.status.update(automation=access)
        await self.body.poll()
        await self.submit()
        await self.body.poll()
        self.op.ack("PLAYING")
        await self.body.poll()

        async def disarm(op, **args):
            self.assertEqual(op, "voice_disarm")
            access.update(grant=0, returning=True)
            self.op.status.update(owner="", owns_control=False)
            self.op.ack("BLEND_OUT")

        self.op.request = disarm
        receipt = asyncio.create_task(self.body.command(object(), "stop", {}))
        await asyncio.sleep(0)
        await self.body.poll()
        await self.body.poll()
        self.assertFalse(self.body.idle.is_set())
        access.update(returning=False)
        self.op.status["interaction"]["phase"] = "FINISHED"
        await self.body.poll()
        self.quiet_frame(2)
        await self.body.poll()
        self.assertFalse(self.body.idle.is_set())
        self.assertFalse(receipt.done())
        self.quiet_frame(3)
        self.op.quiet_since -= 0.25
        self.quiet_frame(4)
        await self.body.poll()
        self.assertTrue((await receipt)["stopped"])
        self.assertTrue(self.body.idle.is_set())
        self.assertTrue(self.body.state()["stopped"])
        self.assertTrue(self.body.latch)
        self.assertEqual(self.body.actions["wave-1"]["code"], "stop")

    async def test_navigation_blocks_motion_and_drops_pending_action(self):
        self.op.registered = True
        self.op.status.update(automation=dict(source="none", grant=1))
        await self.body.poll()
        await self.submit()
        self.op.status.update(automation=dict(source="navigation", grant=0), owner="g1_ros_cmd_vel#3")
        await self.body.poll()
        self.assertEqual(self.body.state()["ownership_reason"], "导航控制中")
        self.assertFalse(self.body.authorized)
        self.assertFalse(self.op.calls)
        self.assertIsNone(self.body.active)

    async def test_rearm_requires_explicit_grant_after_manual(self):
        self.op.status.update(state="POWER_OFF", owner="web#7")
        await self.body.poll()
        with self.assertRaises(Rejected):
            self.body.arm()
        self.op.status.update(state="RL", owner="")
        await self.body.poll()
        self.assertFalse(self.body.state()["owned"])
        self.body.arm()
        epoch = self.body.epoch
        await self.submit()
        self.op.status.update(owner="android#3")
        await self.body.poll()
        self.assertNotEqual(self.body.epoch, epoch)
        self.op.status.update(owner="")
        await self.body.poll()
        self.assertFalse(self.body.state()["owned"])
        self.assertFalse(self.op.calls)
        self.assertFalse(self.body.latch)

    async def test_switch_refreshes_catalog_without_grant(self):
        self.body.arm()
        self.op.status["policy"] = "supermimic_mode"
        self.op.catalog["policies"][0]["name"] = "supermimic_mode"
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.body.arm()
        await self.submit()
        await self.body.poll()
        self.assertEqual(self.op.calls[-1], ("interaction", {"action": "sm_wave_high"}))

    async def test_refuse_old_lease_after_rearm(self):
        self.body.arm()
        grant = await self.body.command(self.peer, "lease.acquire", {})
        self.body.disarm()
        self.body.arm()
        await self.body.command(self.peer, "lease.acquire", {})
        with self.assertRaisesRegex(Refusal, "stale_epoch"):
            await self.body.command(self.peer, "action.submit", grant)

    async def test_manual_wins_acquire_race(self):
        self.body.arm()
        await self.submit()

        async def lose(op):
            self.assertEqual(op, "acquire")
            raise Rejected("busy")

        self.op.request = lose
        await self.body.poll()
        self.assertFalse(self.body.active)
        self.assertFalse(self.body.authorized)

    async def test_disarm_is_a_single_controlled_cancel(self):
        self.body.arm()
        await self.submit()
        await self.body.poll()
        self.op.ack("PLAYING")
        self.body.disarm()
        self.body.disarm()
        await self.body.poll()
        self.op.ack("BLEND_OUT")
        await self.body.poll()
        self.assertTrue(self.op.status["owns_control"])
        with self.assertRaises(Rejected):
            self.body.arm()
        self.op.status["interaction"]["phase"] = "FINISHED"
        await self.body.poll()
        self.assertEqual([c[0] for c in self.op.calls], ["acquire", "interaction", "cancel", "release"])
        self.assertEqual(self.body.actions["wave-1"]["code"], "ownership_lost")

    async def test_disabled_is_enforced_at_execution(self):
        self.body = Body(self.op, disabled={"wave": "试验中"})
        self.assertEqual(self.body.caps[0]["unavailable_reason"], "试验中")
        with self.assertRaisesRegex(Refusal, "unavailable"):
            await self.submit()
        self.assertFalse(self.op.calls)

    async def test_status_and_unlock_separate_from_brain(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            sock = Path(tmp) / "local.sock"
            async with await local_control(sock, self.body, "sim"):
                with self.assertRaisesRegex(Refusal, "unsupported"):
                    await self.body.command(self.peer, "unlock", {})
                self.assertFalse((await local_command(sock, "status"))["state"]["owned"])
                await local_command(sock, "unlock")
                self.assertTrue(self.body.authorized)
                await local_command(sock, "disarm")
                self.assertFalse(self.body.authorized)
                self.body.latch_stop("stop")
                with self.assertRaises(Rejected):
                    await local_command(sock, "unlock")

    async def test_stop_reply_survives_supervisor_exit(self):
        transport = Server(self.body)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            sock = Path(tmp) / "stop.sock"
            async with await asyncio.start_unix_server(transport.serve, path=sock):
                request = asyncio.create_task(operator_stop(sock))
                async with asyncio.timeout(2):
                    while not self.body.latch:
                        await asyncio.sleep(0)
                    await transport.flush_stops()
                    transport.close()
                    self.assertTrue((await request)["stopped"])

    async def test_wait_for_new_quiet_frames_after_finished(self):
        self.op.monitoring = True
        frame = dict(stream_id=1, available=True, fresh=True, joint_positions=[0]*29,
                     joint_velocities=[0]*29, orientation=[1, 0, 0, 0], angular_velocity=[0, 0, 0])

        def sample(seq, **extra):
            self.op.observe(frame | dict(sequence=seq) | extra)

        sample(1)
        self.op.quiet_since -= 0.25
        sample(2)
        self.body.arm()
        await self.submit()
        await self.body.poll()
        self.op.ack("FINISHED")
        await self.body.poll()
        self.assertIsNone(self.op.quiet_since)
        sample(2)
        self.assertIsNone(self.op.quiet_since)
        sample(3)
        sample(4, joint_velocities=[0]*28 + [1.88])
        self.assertIsNone(self.op.quiet_since)
        sample(5)
        sample(6, angular_velocity=[0.15, 0.15, 0])
        await self.body.poll()
        self.assertTrue(self.op.status["owns_control"])
        self.assertFalse(self.body.state()["stopped"])
        self.assertIsNone(self.op.quiet_since)
        sample(7)
        self.op.quiet_since -= 0.25
        sample(8)
        await self.body.poll()
        self.assertFalse(self.op.status["owns_control"])
        self.assertTrue(self.body.state()["stopped"])
        effect = self.body.actions["wave-1"]["result"]["effects"][0]
        self.assertEqual(effect["verdict"], "unverified")
        self.assertEqual(effect["evidence"][-1]["measured"]["sequence"], 8)

    async def test_recorder_failure_does_not_block_cancel(self):
        self.body.arm()
        await self.submit()
        await self.body.poll()
        self.op.ack("PLAYING")
        with tempfile.TemporaryDirectory() as tmp:
            self.body.record = StopRecord(Path(tmp))
            with patch("threading.Thread.start", side_effect=RuntimeError):
                self.body.latch_stop("stop")
            await self.body.poll()
            self.assertEqual(self.op.calls[-1][0], "cancel")
            self.assertFalse(self.body.authorized)
            self.op.ack("FINISHED")
            await self.body.poll()
            reply = await self.body.command(self.peer, "stop", {})
            self.assertTrue(reply["stopped"])
            self.assertFalse(reply["persisted"])

    async def test_feedback_must_advance_and_be_finite(self):
        self.op.monitoring = True
        frame = dict(stream_id=1, sequence=1, available=True, fresh=True, joint_positions=[0]*29,
                     joint_velocities=[0]*29, orientation=[1, 0, 0, 0], angular_velocity=[0, 0, 0])
        self.assertFalse(self.op.idle)
        self.op.observe(frame)
        self.assertTrue(self.op.idle)
        self.op.feedback_at -= 1
        self.op.observe(frame)
        self.assertFalse(self.op.idle)
        for change in (dict(angular_velocity=None), dict(joint_positions=[float("nan")]*29),
                       dict(joint_velocities=[]), dict(orientation=[0]*4), dict(fresh=False)):
            self.op.observe(frame | dict(sequence=2) | change)
            self.assertFalse(self.op.idle)
            self.assertIsNone(self.op.measurements())


class Site(unittest.TestCase):
    def test_judge_models_are_simulation_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "robot.toml"
            args = SimpleNamespace(config=path, environment="real", stop_source="remote", text=True, planner=None)
            for name in ("laya-multilingual-v1", "laya-go2-pilot-q-v1"):
                path.write_text(f'[plugins.judge]\nprovider="intent"\nmodel_id="{name}"\n')
                args.environment = "sim"
                self.assertEqual(tomllib.loads(g1_agent.configuration(args))["plugins"]["judge"]["model_id"], name)
                args.environment = "real"
                with self.assertRaises(Rejected):
                    g1_agent.configuration(args)
            for raw in ('[core.fast]\njudge_socket="/tmp/judge"', '[plugins.judge]\nprovider="intent"'):
                path.write_text(raw)
                with self.assertRaises(Rejected):
                    g1_agent.configuration(args)

    def test_cannot_map_arbitrary_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "body.json"
            for raw in ({"disabled": {"unknown": "test"}}, {"disabled": {"wave": ""}},
                        {"actions": {"wave": {"sonic": "walk"}}, "disabled": {}}):
                path.write_text(json.dumps(raw))
                with self.assertRaises(ValueError):
                    exclusions(path)

    def test_install_preserves_config_and_previous_version_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            g1_site.init(site)
            voice = json.loads((site / "draft/voicekit.json").read_text())
            self.assertEqual(voice["audio"]["asr"], g1_site.QWEN)
            data = site / "draft/body.json"
            data.write_text('{"disabled":{"wave":"test"}}')
            g1_site.init(site)
            self.assertEqual(exclusions(data), {"wave": "test"})
            with patch.object(g1_site, "validate") as check:
                g1_site.install(site, "/usr/bin/voicekitd", "remote")
                unit = (site / "g1-agent.service").read_text()
                self.assertIn("--listen", unit)
                self.assertNotIn("--unlock", unit)
                first = (site / "current").resolve()
                check.side_effect = ValueError
                with self.assertRaises(ValueError):
                    g1_site.install(site, "/usr/bin/voicekitd", "remote")
                self.assertEqual(first, (site / "current").resolve())
                check.side_effect = None
                g1_site.install(site, "/usr/bin/voicekitd", "remote")
                self.assertEqual(first, (site / "previous").resolve())
                g1_site.activate(site, first)
                self.assertEqual(first, (site / "current").resolve())
