# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Standing gestures inside the navigation session, against the operator service's authority rules."""

import asyncio
from importlib.util import find_spec
from pathlib import Path
import os
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import g1_agent
from g1_runtime import body as body_module
from g1_runtime.activity import Activity, publish
from g1_runtime.body import Refusal
from g1_runtime.catalog import descriptor
from g1_runtime.compat import tomllib
from g1_runtime.interlock import StopRecord
from g1_runtime.navigation import GESTURES, Gesture, NavigationBody, Settings
from g1_runtime.operator import Rejected
from g1_runtime.server import local_control
from navigation_fixture import SimulatedNavigation
from test_voice_actions import SimulatedHmi

HERE = Path(__file__).resolve().parents[1]
SONIC = {"wave": "wave_high", "clap": "clap_short", "kiss": "blow_kiss", "handshake": "handshake",
         "wave_chest": "wave_chest", "greeting": "greeting_sequence"}


class Service:
    """The parts of operator_service that arbitrate between manual, voice and navigation."""

    def __init__(self):
        self.revision = 7
        self.owner = ""
        self.voice = self.armed = self.paused = False
        self.returning = ""
        self.quiet = self.settles = True
        self.policy = "stand"
        self.origin = ""
        self.pending = None  # (policy, time it becomes active)
        self.motion = dict(sequence=5, phase="IDLE", accepted=True, action="")
        self.motion_end = 0
        self.result = dict(operation="", sequence=1, phase="completed")
        self.calls = []
        self.clip_s = .1

    def step(self):
        now = time.monotonic()
        if self.pending and now >= self.pending[1]:
            self.policy, self.pending = self.pending[0], None
            self.result["phase"] = "completed"
            self.revision += 1  # every change of the running policy counts
        if self.motion["phase"] in ("PLAYING", "BLEND_OUT") and now >= self.motion_end:
            self.motion["phase"] = "FINISHED"
        if self.returning and self.settles:
            self.returning = ""
            self.revision += 1

    def revoke(self):
        if self.armed:
            self.armed = False
            self.revision += 1

    def release(self):
        source, self.owner, self.origin = self.owner, "", ""
        settled = self.settles and self.motion["phase"] in ("IDLE", "FINISHED") and not self.pending
        if source != "web" and not settled:
            if source == "voice":
                self.revoke()
            self.returning = source
        self.revision += 1
        if self.pending:
            self.pending = None
            self.result["phase"] = "cancelled"
        if self.motion["phase"] == "PLAYING":
            self.cancel()

    def cancel(self):
        self.motion.update(sequence=self.motion["sequence"] + 1, phase="BLEND_OUT")
        self.motion_end = time.monotonic() + .02

    def takeover(self):
        self.revoke()
        if self.owner:
            self.paused |= self.owner == "navigation"
            self.release()
        self.owner = "web"
        self.revision += 1

    def request(self, role, op, args):
        self.calls.append((role, op, *args.values()))

        def require(ok):
            if not ok:
                raise Rejected(f"{op}: not_ready")

        if op == "voice_register":
            require(not self.voice)
            self.voice = True
            self.revision += 1
        elif op == "voice_grant":
            require(self.voice and not self.armed and not self.owner and self.quiet and not self.returning)
            self.armed = True
            self.revision += 1
            self.grant = self.revision
        elif op == "voice_disarm":
            self.revoke()
            if self.owner == "voice":
                self.release()
        elif op == "acquire":
            require(not self.owner and not self.returning)
            require(self.armed if role == "voice" else not self.armed and not self.paused)
            self.owner = role
            self.revision += 1
        elif op == "policy":
            require(self.owner == role == "voice" and self.armed)
            require(args["policy"] == (self.origin or "sonic") != self.policy)
            self.origin = self.origin or self.policy
            self.pending = args["policy"], time.monotonic() + .03
            self.result = dict(operation=op, sequence=self.result["sequence"] + 1, phase="accepted")
        elif op in ("interaction", "cancel"):
            require(self.owner == role == "voice")
            if op == "cancel":
                self.cancel()
            else:
                self.motion = dict(sequence=self.motion["sequence"] + 1, phase="PLAYING", accepted=True,
                                   action=args["action"])
                self.motion_end = time.monotonic() + self.clip_s
            self.result = dict(operation=op, sequence=self.result["sequence"] + 1, phase="completed")
        else:
            require(self.owner == role)
            if op == "release":
                self.release()
        return {"request": dict(self.result)}


class Client(SimulatedHmi):
    def __init__(self, service, role):
        super().__init__("sonic")
        self.service, self.role = service, role
        self.broken = False
        self.beats, self.events = [], []
        sonic = self.catalog["policies"][0]
        keys = [*SONIC.values(), "rhythm_1", "slow_walk"]
        sonic.update(switch_group="body", voice_actions=keys, actions=[{"key": key} for key in keys])
        self.catalog["policies"].append(
            dict(name="stand", switch_group="body", voice_action_policies=["sonic"], actions=[]))
        self.neutral_since = time.monotonic() - 1
        self.sync()

    def sync(self):
        s = self.service
        s.step()
        self.status = dict(
            self.status, policy=s.policy, owner=s.owner, owns_control=s.owner == self.role,
            request=dict(s.result), interaction=dict(s.motion),
            automation=dict(
                source={"": "none", "web": "manual"}.get(s.owner, s.owner), revision=s.revision,
                voice="armed" if s.armed else "chat" if s.voice else "offline", grant=s.grant if s.armed else 0,
                can_grant=s.voice and not s.armed and not s.owner and s.quiet, returning=bool(s.returning),
                braking=s.returning == "navigation", navigation_paused=s.paused,
                registered=self.role == "voice" and s.voice))

    async def refresh(self):
        await asyncio.sleep(0)
        if self.broken:
            raise ConnectionError("link lost")
        self.sync()
        self.updated = time.monotonic()
        self.beats.append(self.updated)
        if self.activity:
            self.events += self.activity.take()
        self.track_neutral()

    async def request(self, op, **args):
        await asyncio.sleep(0)
        if self.broken:
            raise ConnectionError("link lost")
        reply = self.service.request(self.role, op, args)
        self.sync()
        return reply

    async def grant(self):
        self.service.request("web", "voice_grant", {})


class Gestures(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.patch = patch.object(body_module, "POLICY_BLEND_S", .03)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.service = Service()
        self.nav = SimulatedNavigation()
        self.voice = Client(self.service, "voice")
        settings = Settings("stand", "test-map", {"近点": (1., 0., 0.)}, (0.4, 0., 0.6))
        self.body = NavigationBody(Client(self.service, "navigation"), self.nav, settings, voice=self.voice,
                                   gestures=True)
        self.addCleanup(self.body.close)
        await self.voice.register()
        self.assertEqual(self.service.calls, [("voice", "voice_register", ["sonic", "stand"])])
        self.service.calls.clear()
        self.peer = object()

    async def arm(self):
        await self.body.arm_navigation()
        self.epoch = (await self.body.command(self.peer, "lease.acquire", {}))["epoch"]

    async def submit(self, name="wave", key="g1", args=None):
        await self.body.command(self.peer, "action.submit",
                                dict(action_key=key, epoch=self.epoch, capability_id=name, args=args or {}))
        return self.body.actions[key]

    async def run_until(self, done, timeout=3):
        end = time.monotonic() + timeout
        while not done():
            self.assertLess(time.monotonic(), end, "timed out")
            self.body.deadline = time.monotonic() + 2
            await self.body.poll()
            await asyncio.sleep(.005)

    async def finish(self, record):
        await self.run_until(lambda: record["finished_at"])
        return record

    def voice_ops(self):
        return [call[1:] for call in self.service.calls if call[0] == "voice" and call[1] != "renew"]

    async def travel(self):
        """Navigation must still own the walking policy without another authorization."""
        await self.run_until(lambda: self.body.state()["motion_ready"])
        trip = await self.submit("navigate_place", "trip", {"place": "近点"})
        await self.run_until(lambda: self.nav.starts)
        self.assertEqual(trip["state"], "running")
        self.assertEqual(self.service.owner, "navigation")

    async def test_wave_then_walk_with_one_authorization(self):
        await self.arm()
        for number, name in enumerate(("wave", "clap")):
            record = await self.finish(await self.submit(name, f"g{number}"))
            self.assertEqual((record["state"], record["code"], record["halted"]), ("succeeded", "completed", True))
            self.assertEqual(self.service.policy, "stand")
            self.assertEqual(self.voice_ops(), [
                ("acquire",), ("policy", "sonic"), ("interaction", SONIC[name]), ("policy", "stand"),
                ("release",), ("voice_disarm",)])
            self.service.calls.clear()
            self.assertTrue(self.body.authorized)
            self.assertTrue(self.body.state()["motion_ready"])
        await self.travel()

    async def test_only_standing_gestures_are_offered(self):
        names = {cap["capability_id"] for cap in self.body.capabilities()}
        self.assertEqual(names, {"navigate_place", *GESTURES})
        # Voice records alone, without the operator credential, never offer a gesture.
        plain = NavigationBody(self.body.op, self.nav, self.body.cfg, voice=self.voice)
        self.addCleanup(plain.close)
        self.assertEqual([cap["capability_id"] for cap in plain.capabilities()], ["navigate_place"])
        await self.arm()
        for name in ("rhythm_1", "slow_walk", "sidestep"):
            with self.assertRaisesRegex(Refusal, "unsupported_capability"):
                await self.submit(name)
        with self.assertRaisesRegex(Refusal, "invalid_args"):
            await self.submit("wave", args={"place": "近点"})
        self.body.disabled = {"wave": "空间不足"}
        with self.assertRaisesRegex(Refusal, "unavailable"):
            await self.submit("wave")
        self.assertFalse(self.service.calls)

    async def test_nothing_moves_without_the_operator(self):
        with self.assertRaisesRegex(Refusal, "stop_latched"):
            await self.submit_unarmed()
        self.assertFalse(self.service.calls)

    async def submit_unarmed(self):
        self.epoch = self.body.epoch
        return await self.submit()

    async def test_trip_and_gesture_never_overlap(self):
        await self.arm()
        await self.travel()
        with self.assertRaisesRegex(Refusal, "busy"):
            await self.submit()
        self.assertFalse(self.voice_ops())

    async def test_a_grant_from_the_phone_changes_nothing(self):
        await self.voice.grant()
        await self.run_until(lambda: not self.service.armed)
        self.assertFalse(self.body.authorized)
        await self.arm()
        await self.voice.grant()
        await self.run_until(lambda: not self.service.armed)
        self.assertTrue(self.body.authorized)
        await self.travel()

    async def test_a_takeover_right_after_a_phone_grant_still_counts(self):
        await self.arm()
        await self.voice.grant()
        self.service.takeover()
        self.service.release()
        self.service.paused = False
        await self.voice.grant()
        await self.run_until(lambda: not self.service.armed)
        self.assertFalse(self.body.authorized)

    async def test_the_phone_keeps_receiving_records(self):
        self.voice.activity = activity = Activity(self.body)
        self.addCleanup(activity.close)
        await self.arm()
        publish(activity.writer, "heard", "挥挥手")
        await self.finish(await self.submit())
        await self.run_until(lambda: "高举挥手 · 已结束" in [e["text"] for e in self.voice.events])
        await self.travel()
        end = time.monotonic() + .7
        await self.run_until(lambda: time.monotonic() > end)
        self.nav.state = "succeeded"
        self.nav.xy = (1., 0.)
        await self.run_until(lambda: not self.body.active)
        await self.run_until(lambda: "前往近点 · 已到达" in [e["text"] for e in self.voice.events])
        self.assertEqual([(e["kind"], e["text"]) for e in self.voice.events], [
            ("heard", "挥挥手"), ("action", "高举挥手 · 已受理"), ("action", "高举挥手 · 播放中"),
            ("action", "高举挥手 · 已结束"), ("action", "前往近点 · 行进中"), ("action", "前往近点 · 已到达")])
        gaps = [b - a for a, b in zip(self.voice.beats, self.voice.beats[1:])]
        self.assertLess(max(gaps), .6)  # the service gives up after one second

    async def test_losing_the_voice_session_ends_the_trip(self):
        await self.arm()
        await self.travel()
        self.voice.broken = True
        await self.run_until(lambda: not self.body.active)
        self.assertTrue(self.body.stop_requested)
        self.assertTrue(self.nav.cancels)

    async def test_takeover_during_the_clip_needs_a_new_authorization(self):
        await self.arm()
        self.service.clip_s = 5
        record = await self.submit()
        await self.run_until(lambda: self.service.motion["phase"] == "PLAYING")
        self.service.takeover()
        await self.finish(record)
        self.assertEqual((record["state"], record["code"]), ("canceled", "ownership_lost"))
        self.assertEqual(self.service.owner, "web")
        self.assertFalse(self.body.authorized)
        self.assertIn("遥控端接管过", self.body.withdrawn)

    async def test_brief_takeover_around_the_handover_is_noticed(self):
        request = Client.request
        for number, before in enumerate((True, False)):
            async def raced(client, op, **args):
                if op != "voice_disarm":
                    return await request(client, op, **args)
                if before:
                    self.service.takeover()
                    self.service.release()
                reply = await request(client, op, **args)
                if not before:
                    self.service.takeover()
                    self.service.release()
                return reply

            with self.subTest(before=before):
                await self.run_until(self.body.can_start)
                await self.arm()
                with patch.object(Client, "request", raced):
                    record = await self.finish(await self.submit(key=f"g{number}"))
                self.assertEqual(record["state"], "succeeded")
                self.assertFalse(self.body.authorized)

    async def test_stop_during_the_clip_stays_put(self):
        await self.arm()
        self.service.clip_s = 5
        record = await self.submit()
        await self.run_until(lambda: self.service.motion["phase"] == "PLAYING")
        await self.body.command(self.peer, "action.cancel", dict(action_key="g1"))
        await self.finish(record)
        self.assertEqual((record["state"], record["code"], record["halted"]), ("canceled", "brain_cancel", True))
        self.assertNotIn(("policy", "stand"), self.voice_ops())
        self.assertEqual(self.service.policy, "sonic")
        self.assertFalse(self.body.authorized)
        self.assertIn("遥控端切回", self.body.state()["ownership_reason"])

    async def test_latched_stop_withdraws_the_grant(self):
        await self.arm()
        self.service.clip_s = 5
        await self.submit()
        await self.run_until(lambda: self.service.motion["phase"] == "PLAYING")
        stop = asyncio.create_task(self.body.command(object(), "stop", {}))
        await asyncio.sleep(0)
        await self.run_until(stop.done)
        self.assertTrue(stop.result()["stopped"], stop.result())
        self.assertFalse(self.service.armed)
        self.assertFalse(self.service.owner)

    async def test_cancel_before_the_grant_leaves_navigation_authorized(self):
        await self.arm()
        self.service.quiet = False
        record = await self.submit()
        await self.body.poll()
        await self.body.command(self.peer, "action.cancel", dict(action_key="g1"))
        await self.finish(record)
        self.assertEqual((record["state"], record["code"]), ("canceled", "brain_cancel"))
        self.assertNotIn(("web", "voice_grant"), self.service.calls)
        self.assertTrue(self.body.authorized)
        await self.travel()

    async def test_moving_joints_or_a_refused_grant_leave_navigation_authorized(self):
        await self.arm()
        self.service.quiet = False
        with patch("g1_runtime.navigation.GRANT_WAIT_S", .1):
            record = await self.finish(await self.submit())
        self.assertEqual((record["state"], record["halted"]), ("failed", True))
        self.assertNotIn(("web", "voice_grant"), self.service.calls)

        self.service.quiet = True
        with patch.object(self.voice, "grant", side_effect=ConnectionRefusedError("no service")):
            record = await self.finish(await self.submit(key="g2"))
        self.assertEqual((record["state"], record["halted"]), ("failed", True))
        self.assertTrue(self.body.authorized)
        await self.travel()

    async def test_unsettled_release_needs_a_new_authorization(self):
        await self.arm()
        release = self.service.release

        def unsettled():
            self.service.settles = False
            release()
            asyncio.get_running_loop().call_later(.1, setattr, self.service, "settles", True)

        self.service.release = unsettled
        record = await self.finish(await self.submit())
        self.service.release = release
        # The clip played, but the service saw motion at the handover, so it is not claimed as done.
        self.assertEqual((record["state"], record["halted"]), ("canceled", True))
        self.assertEqual(self.service.policy, "stand")
        self.assertFalse(self.body.authorized)
        await self.run_until(self.body.can_start)
        await self.arm()
        await self.travel()

    async def test_lost_link_is_never_reported_as_stopped(self):
        await self.arm()
        self.service.clip_s = 5
        record = await self.submit()
        await self.run_until(lambda: self.service.motion["phase"] == "PLAYING")
        self.voice.broken = True
        await self.finish(record)
        self.assertEqual((record["state"], record["halted"]), ("failed", False))
        self.assertTrue(self.body.stop_requested)
        self.assertFalse(self.body.authorized)

    async def test_lost_navigation_link_ends_the_clip_and_the_session(self):
        await self.arm()
        self.service.clip_s = 5
        record = await self.submit()
        await self.run_until(lambda: self.service.motion["phase"] == "PLAYING")
        self.body.op.broken = True
        await self.finish(record)
        self.assertTrue(self.body.stop_requested)
        self.assertNotEqual(record["state"], "succeeded")
        self.assertFalse(self.service.armed)

    async def test_lost_lease_cancels_the_clip(self):
        await self.arm()
        self.service.clip_s = 5
        record = await self.submit()
        await self.run_until(lambda: self.service.motion["phase"] == "PLAYING")
        self.body.disconnect(self.peer)
        await self.run_until(lambda: record["finished_at"])
        self.assertEqual(record["state"], "canceled")
        self.assertTrue(self.body.stop_requested)

    async def expire_while_the_navigation_link_waits(self, record):
        """The brain stops renewing while a status request of the session hangs and the voice link still answers."""
        refresh, answer = self.body.op.refresh, asyncio.Event()

        async def slow():
            await answer.wait()
            await refresh()

        self.body.op.refresh = slow
        waiting = asyncio.create_task(self.body.poll())
        await asyncio.sleep(0)
        self.body.deadline = time.monotonic()
        self.service.quiet = True
        await asyncio.sleep(.3)  # enough to be granted control, switch the policy and play
        self.assertNotIn("interaction", [op[0] for op in self.voice_ops()])
        self.assertTrue(self.body.stop_requested)
        answer.set()
        await waiting
        await self.finish(record)
        self.assertEqual((record["state"], record["code"]), ("canceled", "lease_expired"))
        self.assertFalse(self.service.armed)

    async def test_a_lost_lease_stops_a_gesture_before_its_grant(self):
        await self.arm()
        self.service.quiet = False
        record = await self.submit()
        await self.body.poll()
        await self.expire_while_the_navigation_link_waits(record)
        self.assertNotIn(("web", "voice_grant"), self.service.calls)

    async def test_a_lease_lost_right_after_the_grant_stops_the_gesture(self):
        await self.arm()
        authorize = Gesture.authorize

        async def late(gesture, enable):
            await authorize(gesture, enable)
            self.body.deadline = time.monotonic()

        with patch.object(Gesture, "authorize", late):
            record = await self.submit()
            await self.finish(record)
        self.assertEqual((record["state"], record["code"]), ("canceled", "lease_expired"))
        self.assertNotIn(("acquire",), self.voice_ops())
        self.assertFalse(self.service.armed)

    async def test_a_lost_lease_stops_a_gesture_that_has_control(self):
        await self.arm()
        record = await self.submit()
        await self.run_until(lambda: ("acquire",) in self.voice_ops())
        await self.expire_while_the_navigation_link_waits(record)

    async def test_a_grant_given_after_a_takeover_does_not_start_the_waiting_gesture(self):
        await self.arm()
        grant = self.voice.grant

        async def raced():
            await grant()
            self.service.takeover()
            self.service.release()
            await grant()

        with patch.object(self.voice, "grant", raced):
            record = await self.finish(await self.submit())
        self.assertEqual((record["state"], record["halted"]), ("failed", True))
        self.assertNotIn(("acquire",), self.voice_ops())
        self.assertFalse(self.body.authorized or self.service.armed)

    async def test_no_gesture_starts_on_a_lapsed_authorization(self):
        def intrude(stays):
            self.nav.intrusions += 1
            self.nav.foreign = stays

        def relocalize():
            self.nav.outages += 1

        causes = ((lambda: intrude(True), "其他导航目标"), (lambda: intrude(False), "其他导航目标"),
                  (relocalize, "定位中断过"))
        stages = dict(waiting=lambda: self.body.performing, switched=lambda: self.service.policy == "sonic",
                      playing=lambda: self.service.motion["phase"] == "PLAYING")
        for stage, reached in stages.items():
            for number, (cause, why) in enumerate(causes):
                with self.subTest(stage=stage, cause=number):
                    await self.asyncSetUp()
                    await self.arm()
                    self.service.quiet = stage != "waiting"
                    record = await self.submit()
                    await self.run_until(reached)
                    cause()
                    self.service.quiet = True
                    # The gesture notices without a poll of the session, which may be waiting for its connection.
                    await asyncio.sleep(.3)
                    played = "interaction" in [op[0] for op in self.voice_ops()]
                    self.assertEqual(played, stage == "playing")
                    self.assertEqual(("web", "voice_grant") in self.service.calls, stage != "waiting")
                    await self.finish(record)
                    self.assertEqual((record["state"], record["code"], record["halted"]),
                                     ("succeeded", "completed", True) if played else ("canceled", "blocked", True))
                    self.assertFalse(self.body.authorized)  # already when the receipt arrives
                    self.assertIn(why, self.body.state()["ownership_reason"])
                    self.assertFalse(self.body.stop_requested or self.service.armed or self.service.owner)
                    self.nav.foreign = False
                    if stage == "switched":
                        self.assertIn("遥控端切回", self.body.issue())
                        self.service.policy = "stand"
                        self.service.revision += 1
                    # The operator can authorize again, without a restart.
                    await self.run_until(self.body.can_start)
                    await self.arm()


class Launch(unittest.IsolatedAsyncioTestCase):
    async def test_core_gets_the_records_channel_and_both_links_are_closed(self):
        service = Service()
        links = [Client(service, "navigation"), Client(service, "voice")]
        for link in links:
            link.ws, link.endpoint = SimpleNamespace(close=AsyncMock()), "ws://" + link.role
        settings = Settings("stand", "test-map", {"近点": (1., 0., 0.)}, (0.4, 0., 0.6))
        body = NavigationBody(links[0], SimulatedNavigation(), settings, voice=links[1], gestures=True)
        spawned, keys, listening = [], [], []

        async def control(*args, **hooks):
            listening.append((service.voice, hooks["places_file"].name, hooks["endpoint"]))
            return await local_control(*args, **hooks)


        async def spawn(*command, env, start_new_session, pass_fds):
            spawned.append((command, pass_fds))
            keys.append({name: value for name, value in env.items() if name.startswith("LLM_API_KEY")})
            # The session ends as soon as one of its processes is gone.
            return SimpleNamespace(returncode=0 if len(spawned) == 2 else None, terminate=lambda: None,
                                   wait=AsyncMock())

        with tempfile.TemporaryDirectory(dir="/tmp") as folder, \
                patch.dict(os.environ, {"LLM_API_KEY": "a", "LLM_API_KEY_OTHER": "b"}), \
                patch.object(asyncio, "create_subprocess_exec", spawn), \
                patch.object(g1_agent, "local_control", control):
            root = Path(folder)
            body.record = StopRecord(root)
            args = SimpleNamespace(navigation=root / "places.toml", planner=("http://127.0.0.1:1/v1", "m"),
                                   text=False, voice_socket=root / "voice.sock", stop_source="remote",
                                   environment="sim", agent_python="python3")
            with self.assertRaisesRegex(Rejected, "已锁存"):
                await g1_agent.run_agent(root, args, links[0], navigation_body=body)
        (core, descriptors), (planner, none) = spawned
        self.assertEqual((core[-1], none), (str(descriptors[0]), ()))
        self.assertIn("planner", planner)
        self.assertEqual(keys, [{}, {"LLM_API_KEY": "a"}])
        # Registering counts as a change of authority, so nav arm must not come before it.
        self.assertEqual(listening, [(True, "places.toml", "ws://navigation")])
        for link in links:
            link.ws.close.assert_awaited_once()


class Phrases(unittest.TestCase):
    def test_gestures_use_the_voice_session_spellings(self):
        def spoken(name):
            config = tomllib.loads((HERE / name).read_text(encoding="utf-8"))
            return {word: target for word, target in config["core"]["fast"]["phrases"].items() if target != "stop"}

        wanted = {"body:" + name for name in GESTURES}
        expected = {word: target for word, target in spoken("robot.toml").items() if target in wanted}
        self.assertEqual(spoken("navigation.toml"), expected)

    @unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
    def test_only_a_whole_command_reaches_a_gesture(self):
        from g1_core import build_core
        from robot_brain.catalog import from_body

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = SimpleNamespace(navigation=root / "places.toml", planner=("http://127.0.0.1:1/v1", "m"), text=False,
                                   voice_socket=root / "voice.sock", stop_source="remote", environment="sim")
            (root / "robot.toml").write_text(g1_agent.configuration(args), encoding="utf-8")
            core = build_core(root)
        self.assertEqual(core.fast.decide("挥挥手").kind, "slow")  # not offered: the slow brain explains
        for name in GESTURES:
            cap = from_body(descriptor(name))
            core.catalog.items[cap.id] = cap
        for phrase, name in (("挥挥手", "wave"), ("挥手。", "wave"), ("握个手", "handshake"), ("鼓掌", "clap"),
                             ("来个飞吻", "kiss"), ("胸前挥手", "wave_chest"), ("挥手鼓掌飞吻", "greeting")):
            decision = core.fast.decide(phrase)
            self.assertEqual((decision.kind, [m.cap.id for m in decision.matches]), ("act", ["body:" + name]), phrase)
        for phrase in ("不要挥手", "你会挥手吗", "去会议室挥挥手", "先挥手再去会议室", "到了会议室再鼓掌",
                       "去会议室", "律动一"):
            self.assertEqual(core.fast.decide(phrase).kind, "slow", phrase)
        self.assertEqual(core.fast.decide("停下").kind, "stop")


if __name__ == "__main__":
    unittest.main()
