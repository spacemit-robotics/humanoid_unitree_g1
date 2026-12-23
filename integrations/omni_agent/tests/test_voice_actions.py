# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Run from integrations/omni_agent with python -m unittest discover -s tests."""

from argparse import Namespace
import asyncio
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from g1_agent import configuration, take_permit
from g1_runtime.body import Body, Refusal
from g1_runtime.operator import Operator, Rejected
from g1_runtime.server import Server, operator_stop


@unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
class LaunchConfig(unittest.TestCase):
    def test_core_accepts_generated_configs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "robot.toml"
            for text in (True, False):
                with self.subTest(text=text):
                    args = Namespace(text=text, voice_socket="/run/voicekit/voice.sock", planner=None, stop_source=None)
                    path.write_text(configuration(args), encoding="utf-8")
                    check = subprocess.run(
                        [sys.executable, "-m", "omni_agent", "--root", directory, "check", "--config", str(path)],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    self.assertEqual(check.returncode, 0, check.stdout)


class SimulatedHmi(Operator):
    """Separate the request acknowledgement from the controller's playback feedback."""

    def __init__(self, policy="sonic"):
        super().__init__(None, "sim")
        self.calls = []
        self.updated = time.monotonic()
        self.catalog = {
            "robot": "g1",
            "environment": "sim",
            "policies": [
                {
                    "name": policy,
                    "voice_actions": ["wave_high", "sm_wave_high", "clap_short", "handshake", "blow_kiss"],
                    "actions": [
                        {"key": key} for key in ("wave_high", "sm_wave_high", "macarena", "clap_short", "handshake")
                    ],
                }
            ],
        }
        self.status = dict(
            environment="sim",
            state="RL",
            policy=policy,
            trajectory_enabled=False,
            online=True,
            hmi_connected=True,
            fault=dict(active=False, latched=False),
            owner="",
            owns_control=False,
            planner=dict(phase="IDLE"),
            request=dict(phase="completed", sequence=1),
            interaction=dict(sequence=5, phase="IDLE"),
            motion_rearm_required=False,
            target_velocity=dict(vx=0, vy=0, wz=0),
            command_velocity=dict(vx=0, vy=0, wz=0),
            velocity=dict(vx=0, vy=0, wz=0),
        )

    async def refresh(self):
        self.updated = time.monotonic()

    async def request(self, op, **args):
        self.calls.append((op, args))
        s = self.status
        if op in ("acquire", "release"):
            s.update(owner="voice#1" if op == "acquire" else "", owns_control=op == "acquire")
        elif op in ("interaction", "cancel", "policy"):
            s["request"] = dict(operation=op, sequence=s["request"]["sequence"] + 1, phase="accepted")
            if op != "policy":
                self.next_action = args.get("action") or s["interaction"]["action"]
            return {"request": s["request"].copy()}
        elif op != "renew":
            raise AssertionError(op)

    def ack(self, phase):
        self.status["request"]["phase"] = "completed"
        motion = self.status["interaction"]
        motion.update(sequence=motion["sequence"] + 1, accepted=True, action=self.next_action, phase=phase)


class VoiceActions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hmi = SimulatedHmi()
        self.body = Body(self.hmi)
        self.peer = object()
        grant = await self.cmd("lease.acquire")
        self.args = dict(epoch=grant["epoch"], action_key="a1", capability_id="wave", args={})

    async def cmd(self, op, **kwargs):
        return await self.body.command(self.peer, op, kwargs)

    async def submit(self, **changes):
        return await self.cmd("action.submit", **(self.args | changes))

    async def play(self):
        await self.submit()
        await self.body.poll()
        self.hmi.ack("PLAYING")
        await self.body.poll()

    async def test_one_shot_permit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            permit = root / "unlocked"
            for data in (None, b"corrupt"):
                if data:
                    permit.write_bytes(data)
                with self.assertRaises(Rejected):
                    take_permit(root)
            permit.write_bytes(b"ready\n")
            take_permit(root)
            with self.assertRaises(Rejected):
                take_permit(root)

    async def test_gates(self):
        s = self.hmi.status
        for block in (
            dict(environment="real"),
            dict(state="DAMP"),
            dict(owner="web#2"),
            dict(online=False),
            dict(hmi_connected=False),
            dict(policy="stand"),
            dict(fault=dict(latched=True, active=False)),
            dict(motion_rearm_required=True),
            dict(planner=dict(phase="RUNNING")),
            dict(velocity=dict(vx=float("nan"))),
            dict(command_velocity=dict(vx=0.2)),
            dict(target_velocity=dict(vx=0.1)),
        ):
            with self.subTest(block=block), self.assertRaisesRegex(Refusal, "blocked"):
                self.hmi.status = s | block
                await self.submit()
        self.hmi.status = s
        self.hmi.updated -= 1
        with self.assertRaisesRegex(Refusal, "blocked"):
            await self.submit()
        self.assertFalse(self.hmi.calls)

    async def test_catalog_and_policy(self):
        for name in ("macarena", "street", "../wave", "start", "stand"):
            with self.assertRaisesRegex(Refusal, "unsupported_capability"):
                await self.submit(capability_id=name)
        with self.assertRaisesRegex(Refusal, "unavailable"):
            await self.submit(capability_id="kiss")
        with self.assertRaisesRegex(Refusal, "invalid_args"):
            await self.submit(args=dict(action="macarena"))
        caps = {c["capability_id"]: c for c in Body(self.hmi).caps}
        self.assertNotIn("macarena", caps)
        self.assertEqual(caps["handshake"]["risk_class"], "normal")
        for name in ("rhythm_2", "rhythm_3", "rhythm_4", "twist", "sakura"):
            self.assertEqual(caps[name]["risk_class"], "elevated")
            self.assertTrue(caps[name]["operator_checks"])
        sm = Body(SimulatedHmi("supermimic_mode"))
        self.assertEqual(sm.key("wave"), "sm_wave_high")
        self.assertNotIn("macarena", sm.allowed)

    async def test_exclusive_lease_epoch_and_idempotence(self):
        for op, code in (("lease.acquire", "lease_held"), ("action.submit", "not_lease_holder")):
            with self.assertRaisesRegex(Refusal, code):
                await self.body.command(object(), op, self.args)
        with self.assertRaisesRegex(Refusal, "stale_epoch"):
            await self.submit(epoch="old")
        await self.submit()
        await self.submit()
        with self.assertRaisesRegex(Refusal, "action_key_reused"):
            await self.submit(capability_id="clap")
        with self.assertRaisesRegex(Refusal, "busy"):
            await self.submit(action_key="a2")
        await self.body.poll()
        self.assertEqual(self.hmi.calls, [("acquire", {}), ("interaction", dict(action="wave_high"))])

    async def test_finished_required_and_no_claim_of_physical_success(self):
        await self.play()
        self.assertEqual((await self.submit())["state"], "running")
        self.hmi.status["interaction"]["phase"] = "FINISHED"
        await self.body.poll()
        a = await self.cmd("action.get", action_key="a1")
        self.assertEqual(a["state"], "succeeded")
        self.assertEqual(a["result"]["effects"][0]["verdict"], "unverified")
        self.assertEqual(self.hmi.calls[-1], ("release", {}))
        self.assertEqual((await self.submit())["state"], "succeeded")
        self.assertFalse(self.hmi.status["owner"])

    async def test_mismatched_playback_is_not_success(self):
        await self.play()
        self.hmi.status["interaction"].update(phase="FINISHED", sequence=99)
        with self.assertRaises(Rejected):
            await self.body.poll()

    async def test_expired_idle_epoch_cannot_replay(self):
        self.body.deadline = 0
        await self.cmd("status")
        self.assertFalse(self.body.latch)
        self.assertNotEqual((await self.cmd("lease.acquire"))["epoch"], self.args["epoch"])
        with self.assertRaisesRegex(Refusal, "stale_epoch"):
            await self.submit()

    async def test_expiry_in_acquire_window(self):
        await self.submit()
        request = self.hmi.request

        async def expire(op, **args):
            if op == "acquire":
                self.body.deadline = 0
            return await request(op, **args)

        self.hmi.request = expire
        await self.body.poll()
        self.assertEqual([c[0] for c in self.hmi.calls], ["acquire", "release"])
        self.assertTrue(self.body.latch)
        self.assertEqual(self.body.actions["a1"]["code"], "lease_expired")

    async def test_manual_takeover(self):
        self.hmi.status.update(owner="web#2")
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertFalse(self.hmi.calls)
        self.assertFalse(self.body.latch)

    async def test_cancel_waits_for_return(self):
        await self.play()
        await self.cmd("action.cancel", action_key="a1")
        await self.body.poll()
        self.hmi.ack("BLEND_OUT")
        await self.body.poll()
        self.assertEqual(self.body.active["state"], "canceling")
        self.assertTrue(self.hmi.status["owns_control"])
        self.hmi.status["interaction"]["phase"] = "FINISHED"
        await self.body.poll()
        self.assertEqual(self.body.actions["a1"]["code"], "brain_cancel")
        self.assertFalse(self.body.latch)

    async def test_timeout_cancels_instead_of_completing(self):
        await self.play()
        self.body.started -= 31
        await self.body.poll()
        self.assertEqual(self.hmi.calls[-1], ("cancel", {}))
        self.hmi.ack("FINISHED")
        await self.body.poll()
        record = self.body.actions["a1"]
        self.assertEqual((record["state"], record["code"]), ("failed", "timeout"))

    async def test_cancel_timeout_does_not_return_success(self):
        await self.play()
        await self.cmd("action.cancel", action_key="a1")
        self.body.cancel_deadline = 0
        with self.assertRaises(Rejected):
            await self.body.poll()
        self.assertFalse(self.body.state()["stopped"])

    async def test_disconnect_stops_and_latches(self):
        await self.play()
        self.body.disconnect(self.peer)
        await self.body.poll()
        self.assertEqual(self.hmi.calls[-1], ("cancel", {}))
        self.hmi.ack("FINISHED")
        await self.body.poll()
        self.assertTrue(self.body.latch)
        self.assertEqual(self.body.actions["a1"]["code"], "lease_expired")

    async def test_independent_stop_link(self):
        await self.play()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "body.sock"
            transport = Server(self.body)
            async with await asyncio.start_unix_server(transport.serve, path=path):
                stop = asyncio.create_task(operator_stop(path))
                async with asyncio.timeout(1):
                    while not self.body.latch:
                        await asyncio.sleep(0)
                    with self.assertRaisesRegex(Refusal, "stop_latched"):
                        await self.submit()
                    await self.body.poll()
                    self.hmi.ack("FINISHED")
                    await self.body.poll()
                    reply = await stop
                self.assertTrue(reply["stopped"])
                self.assertTrue(reply["persisted"])
                self.assertFalse(self.hmi.status["owner"])
