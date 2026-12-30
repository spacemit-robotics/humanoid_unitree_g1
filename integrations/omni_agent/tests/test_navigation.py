# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Exercise the actual body/1 dispatch, output and stop code with isolated peers."""

import asyncio
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import g1_agent
from g1_runtime.body import Refusal
from g1_runtime.interlock import StopRecord
from g1_runtime.navigation import Settings, Velocity, shape
from g1_runtime.operator import Rejected
from navigation_fixture import fixture


class NavigationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.body, self.op, self.nav = fixture()
        self.addCleanup(self.body.close)
        self.peer = object()

    async def send(self, op, **kw):
        return await self.body.command(self.peer, op, kw)

    async def prepare(self):
        await self.body.arm_navigation()
        lease = await self.send("lease.acquire")
        self.epoch = lease["epoch"]
        self.action = dict(epoch=self.epoch, action_key="trip", capability_id="navigate_place",
                           args={"place": "近点"})

    async def start(self, key="trip"):
        await self.prepare()
        self.action["action_key"] = key
        await self.send("action.submit", **self.action)
        await self.body.poll()
        await self.body.poll()
        self.assertEqual(len(self.nav.starts), 1)
        self.nav.move(.2, 0., 0.)
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (.2, 0., 0.))

    async def start_again(self, key):
        await self.send("lease.renew", epoch=self.epoch)
        await self.send("action.submit", **dict(self.action, action_key=key))
        await self.body.poll()
        await self.body.poll()
        self.assertEqual(len(self.nav.starts), 2)
        self.nav.move(.2, 0., 0.)
        await self.body.poll()

    async def settle(self, timeout=1.5):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            await self.body.poll()
            if not self.body.active:
                return
            await asyncio.sleep(.02)
        self.fail("navigation did not settle")

    async def test_no_velocity_once_any_part_of_the_localization_expired(self):
        await self.start()
        await self.body.forward()
        self.assertEqual(self.op.speeds[-1], (.2, 0., 0.))
        # The snapshot and its odometry are fresh, but map -> odom or the map confirmation is not.
        self.nav.valid_until = time.monotonic() - .01
        await self.body.forward()
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))
        await self.body.poll()
        self.assertFalse(self.body.authorized)

    async def test_no_implicit_permission(self):
        with self.assertRaisesRegex(Refusal, "stop_latched"):
            await self.send("lease.acquire")
        with self.assertRaises(Rejected):
            await self.body.authorize(True)
        self.op.status["automation"].update(voice="armed", grant=10)
        with self.assertRaises(Rejected):
            await self.body.arm_navigation()
        self.assertFalse(self.nav.starts)

    async def test_navigation_session_needs_listen_on_real_and_sim(self):
        for mode in ("real", "sim"):
            args = SimpleNamespace(environment=mode, listen=False, navigation=Path("places.toml"),
                                   stop_source="remote")
            with self.assertRaisesRegex(Rejected, "--listen"):
                await g1_agent.main(args)

    async def test_real_navigation_arm_and_session_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(g1_agent, "STATE", Path(folder)), \
                    patch.object(g1_agent, "local_command", side_effect=FileNotFoundError("sentinel")) as command:
                with self.assertRaises(FileNotFoundError):
                    await g1_agent.main(SimpleNamespace(navigation=None, arm_navigation=True, environment="real",
                                                        stop=False, status=False, disarm=False, unlock=False,
                                                        stop_source=None))
                command.assert_called_once()
                self.assertEqual(command.call_args.args[1], "arm_navigation")
            with patch.object(g1_agent, "STATE", Path(folder)), \
                    patch.object(g1_agent, "connect", side_effect=RuntimeError("sentinel")) as connect:
                args = SimpleNamespace(environment="real", listen=True, navigation=Path("places.toml"),
                                       arm_navigation=False, agent_python=None, stop=False, status=False,
                                       disarm=False, unlock=False, stop_source="remote",
                                       connection=Path(folder) / "missing.json", text=True,
                                       voice_socket=Path(folder) / "voice.sock", config=None, planner=None)
                with self.assertRaisesRegex(RuntimeError, "sentinel"):
                    await g1_agent.main(args)
                self.assertTrue(connect.call_args.kwargs["navigation"])

    async def test_real_navigation_body_arms_and_starts(self):
        from g1_runtime.navigation import NavigationBody
        from navigation_fixture import NavigationHmi, SimulatedNavigation

        op, nav = NavigationHmi(), SimulatedNavigation()
        op.environment = op.catalog["environment"] = op.status["environment"] = "real"
        body = NavigationBody(op, nav, Settings("sonic", "test-map", {"近点": (1., 0., 0.)}, (0.4, 0., 0.6)))
        self.addCleanup(body.close)
        await body.arm_navigation()
        peer = object()
        lease = await body.command(peer, "lease.acquire", {})
        self.assertEqual(len(nav.starts), 0)
        await body.command(peer, "action.submit", dict(epoch=lease["epoch"], action_key="trip",
                                                       capability_id="navigate_place",
                                                       args={"place": "近点"}))
        for _ in range(5):
            await body.poll()
        self.assertEqual(len(nav.starts), 1)
        self.assertEqual(body.actions["trip"]["state"] if "state" in body.actions["trip"] else "running",
                         "running")

    def test_map_and_places_require_exact_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "places.toml"
            prefix = 'policy="stand"\nmap_id="example"\nlimits=[0.3,0,0.5]\n[places]\n"餐厅"='
            path.write_text(prefix + "[1,2,0]")
            self.assertEqual(Settings.load(path).places, {"餐厅": (1, 2, 0)})
            for point in ("[0,0]", "[0,true,0]", "[0,nan,0]", "[0,0,inf]", '"入口"'):
                path.write_text(prefix + point)
                with self.assertRaises(ValueError):
                    Settings.load(path)

            path.write_text(prefix.split('"餐厅"')[0])
            self.assertEqual(Settings.load(path).places, {})

    def test_optional_settings_are_bounded_and_defaulted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "places.toml"
            head = 'policy="stand"\nmap_id="example"\nlimits=[0.3,0,0.5]\n'
            tail = '[places]\n"餐厅"=[1,2,0]\n'

            def load(extra=""):
                path.write_text(head + extra + tail, encoding="utf-8")
                return Settings.load(path)

            cfg = load()
            self.assertEqual((cfg.min_angular_velocity, cfg.allow_reverse, cfg.velocity_ttl_s, cfg.dead_reckoning_m,
                              cfg.arrival_tolerance_m, cfg.cancel_timeout_s, cfg.max_pose_variance),
                             (.3, False, .5, 5., .3, 2., 1.))
            cfg = load("min_angular_velocity = 0.0\nallow_reverse = true\nvelocity_ttl_s = 0.2\n"
                       "dead_reckoning_m = 2\narrival_tolerance_m = 0.15\ncancel_timeout_s = 5\n"
                       "max_pose_variance = 0.5\n")
            self.assertEqual((cfg.min_angular_velocity, cfg.allow_reverse, cfg.velocity_ttl_s, cfg.dead_reckoning_m,
                              cfg.arrival_tolerance_m, cfg.cancel_timeout_s, cfg.max_pose_variance),
                             (0., True, .2, 2., .15, 5., .5))
            for extra in ("unknown = 1\n", 'allow_reverse = "yes"\n', "allow_reverse = 1\n",
                          "min_angular_velocity = -0.1\n", "min_angular_velocity = 0.6\n",
                          "min_angular_velocity = true\n", "velocity_ttl_s = 0\n", "velocity_ttl_s = nan\n",
                          "velocity_ttl_s = 10\n", "velocity_ttl_s = 0.05\n", "dead_reckoning_m = 0\n",
                          "arrival_tolerance_m = -1\n",
                          "cancel_timeout_s = 0\n", "max_pose_variance = 0\n"):
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    load(extra)
            (Path(folder) / "missing.toml").write_text('policy="stand"\nmap_id="example"\n[places]\n"x"=[1,2,0]\n')
            with self.assertRaises(ValueError):
                Settings.load(Path(folder) / "missing.toml")

    def test_shape_compensates_turn_bans_reverse_and_clamps(self):
        limits = (.4, 0., .6)
        self.assertEqual(shape((2., .4, -1.), limits, min_angular_velocity=.3), (.4, 0., -.6))
        self.assertEqual(shape((.2, 0., .04), limits, min_angular_velocity=.3), (.2, 0., .3))
        self.assertEqual(shape((.2, 0., -.04), limits, min_angular_velocity=.3), (.2, 0., -.3))
        self.assertEqual(shape((.2, 0., 0.), limits, min_angular_velocity=.3), (.2, 0., 0.))
        self.assertEqual(shape((-.05, 0., 0.), limits), (0., 0., 0.))
        self.assertEqual(shape((-.05, 0., .04), limits, min_angular_velocity=.3), (0., 0., .3))
        self.assertEqual(shape((-.05, 0., 0.), limits, allow_reverse=True), (-.05, 0., 0.))
        self.assertEqual(shape((.01, 0., .01), limits, min_angular_velocity=0.), (.01, 0., .01))

    @unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
    def test_navigation_allows_one_destination_and_denies_fast_phrases(self):
        from g1_core import build_core, single_navigation
        from robot_brain.catalog import from_body
        from robot_brain.tasks import Step

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = SimpleNamespace(navigation=root / "places.toml", planner=("http://127.0.0.1:1234/v1", "mock"),
                                   text=True, stop_source="remote", voice_socket=root / "voice.sock")
            custom, skip = [], False
            for line in g1_agent.configuration(args).splitlines(keepends=True):
                if line.startswith("["):
                    skip = line.startswith("[core.exclude]")
                if not skip:
                    custom.append(line)
            (root / "robot.toml").write_text("".join(custom), encoding="utf-8")
            self.assertNotIn("core.exclude", "".join(custom))
            core = build_core(root)
            cap = from_body(self.body.capabilities()[0])
            core.catalog.items[cap.id] = cap
            # The exclusion is injected even when the site config predates navigation.toml.
            self.assertEqual(core.authority.check("fast", cap).verdict, "deny")
            self.assertEqual(core.authority.check("planner", cap).verdict, "execute")

            nav_step = dict(capability_id="body:navigate_place", args={"place": "近点"})
            wave_step = dict(capability_id="body:wave", args={})
            task = core.tasks.new("planner", {"text": "去近点"})
            task.plan_id = core.tasks.next_plan(task)
            core.arbiter.task, core.arbiter.round_active = task, True

            def propose(steps):
                current = core.arbiter.task
                return core.arbiter._propose(dict(task_id=current.task_id, plan_id=current.plan_id,
                                                  call_id="c", steps=steps))

            def allowed(task, steps):
                return single_navigation(core.arbiter, dict(task_id=task.task_id, plan_id=task.plan_id,
                                                            steps=steps)) is None

            self.assertFalse(propose([nav_step, nav_step]).ok)
            self.assertEqual(propose([nav_step, nav_step]).code, "denied")
            self.assertFalse(propose([nav_step, wave_step]).ok)
            self.assertTrue(allowed(task, [wave_step, wave_step]))
            self.assertTrue(allowed(task, [nav_step]))
            # One user request navigates once, even after its step has finished.
            step = Step("k1", "body:navigate_place", {"place": "近点"}, True, state="succeeded")
            core.tasks.add_step(task, step)
            reply = propose([nav_step])
            self.assertFalse(reply.ok)
            self.assertEqual(reply.code, "denied")
            # A new request cannot start another navigation while one is still in flight.
            other = core.tasks.new("planner", {"text": "去台球桌"})
            other.plan_id = core.tasks.next_plan(other)
            core.tasks.add_step(other, Step("k2", "body:navigate_place", {"place": "近点"}, True))
            fresh = core.tasks.new("planner", {"text": "去会议室"})
            fresh.plan_id = core.tasks.next_plan(fresh)
            core.arbiter.task = fresh
            self.assertFalse(allowed(fresh, [nav_step]))
            self.assertEqual(propose([nav_step]).code, "busy")
            other.steps["k2"].state = "succeeded"
            self.assertTrue(allowed(fresh, [nav_step]))
            # A stale plan is left to the core's own answer.
            stale = dict(task_id="old", plan_id="p1", steps=[nav_step, nav_step])
            self.assertIsNone(single_navigation(core.arbiter, stale))

    @unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
    def test_planner_confirmation_and_fast_stop(self):
        from g1_core import build_core
        from robot_brain.catalog import from_body

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = SimpleNamespace(navigation=root / "places.toml", planner=None, text=True,
                                   stop_source="remote", voice_socket=root / "voice.sock")
            with self.assertRaises(Rejected):
                g1_agent.configuration(args)
            args.planner = ("http://127.0.0.1:1234/v1", "mock")
            for args.text in (True, False):
                (root / "robot.toml").write_text(g1_agent.configuration(args))
                core = build_core(root)
                cap = from_body(self.body.capabilities()[0])
                core.catalog.items[cap.id] = cap
                self.assertEqual(core.authority.check("fast", cap).verdict, "deny")
                self.assertEqual(core.authority.check("planner", cap).verdict, "execute")
                self.assertEqual(core.fast.decide("去近点").kind, "slow")
                for text in ("取消导航", "停止导航", "退出导航", "停下"):
                    self.assertEqual(core.fast.decide(text).kind, "stop", text)

    async def test_authorization_never_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            self.body.record = StopRecord(Path(folder))
            await self.body.arm_navigation()
            self.assertTrue(self.body.authorized)
            other, _, _ = fixture(StopRecord(Path(folder)))
            self.addCleanup(other.close)
            self.assertFalse(other.authorized)
            self.assertTrue(other.latch)
            self.assertFalse(other.stop_requested)
            receipt = await other.command(self.peer, "stop", {})
            self.assertTrue(receipt["persisted"])
            self.assertTrue(other.stop_requested)
            with self.assertRaises(Rejected):
                await other.arm_navigation()

    async def test_cancel_and_operator_stop_have_separate_receipts(self):
        await self.start()
        await self.send("action.cancel", action_key="trip")
        await self.settle()
        self.assertEqual(self.body.actions["trip"]["code"], "brain_cancel")
        self.assertTrue(self.body.actions["trip"]["halted"])
        self.assertFalse(self.body.latch)
        self.assertTrue(self.body.authorized)
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))
        self.assertTrue((await self.send("stop"))["latched"])
        self.assertFalse(self.body.authorized)

    async def test_rejected_goal_releases_control(self):
        await self.prepare()
        await self.send("action.submit", **self.action)
        with patch.object(self.nav, "start", side_effect=Rejected):
            await self.settle()
        self.assertFalse(self.op.status["owns_control"])
        self.assertEqual(self.op.speeds, [(0., 0., 0.)])
        self.assertFalse(self.nav.starts)
        self.assertEqual(self.body.actions["trip"]["state"], "failed")

    async def test_operator_timeout_never_acknowledges_stop_or_replays(self):
        await self.start()
        with patch.object(self.op, "request", side_effect=TimeoutError):
            with self.assertLogs(level="ERROR"):
                await self.body.poll()
        self.assertTrue(self.body.latch)
        self.assertFalse(self.body.halted)
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        self.assertFalse((await self.send("stop"))["stopped"])

    async def test_velocity_rejected_while_still_owner(self):
        await self.start()
        original = self.op.request

        async def reject_motion(op, **kwargs):
            if op == "velocity" and kwargs["vx"]:
                raise Rejected("motion blocked")
            return await original(op, **kwargs)

        self.op.request = reject_motion
        await self.settle()
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        self.assertTrue(self.body.latch)
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))
        self.assertFalse(self.op.status["owns_control"])
        self.assertEqual(self.body.actions["trip"]["state"], "failed")

    async def test_manual_takeover_during_acquire(self):
        await self.prepare()
        await self.send("action.submit", **self.action)

        async def takeover(op, **kwargs):
            self.assertEqual(op, "acquire")
            self.op.transfer("manual")
            raise Rejected("operator takeover")

        self.op.request = takeover
        await self.settle()
        self.assertFalse(self.body.authorized)
        self.assertFalse(self.body.latch)
        self.assertFalse(self.nav.starts)
        self.assertEqual(self.body.actions["trip"]["code"], "ownership_lost")

    async def test_schema_idempotence_and_mutual_exclusion(self):
        await self.prepare()
        for args in [{}, {"place": []}, {"place": "未知"}, {"place": "近点", "x": 4}]:
            with self.assertRaisesRegex(Refusal, "invalid_args"):
                await self.send("action.submit", **dict(self.action, args=args))
        await self.send("action.submit", **self.action)
        await self.send("action.submit", **self.action)
        with self.assertRaisesRegex(Refusal, "action_key_reused"):
            await self.send("action.submit", **dict(self.action, args={"place": "远点"}))
        with self.assertRaisesRegex(Refusal, "busy"):
            await self.send("action.submit", **dict(self.action, action_key="other"))
        await self.body.poll()
        await self.body.poll()
        self.assertEqual(len(self.nav.starts), 1)

    async def test_stop_while_zero_requires_terminal_goal(self):
        await self.start()
        self.nav.move(0., 0., 0.)
        self.nav.auto_cancel = False
        stop = asyncio.create_task(self.send("stop"))
        await asyncio.sleep(0)
        self.assertTrue(self.body.latch)
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        for _ in range(3):
            self.nav.move(.4, 0., 0.)
            await self.body.poll()
        self.assertFalse(stop.done())
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))
        self.assertFalse(self.body.state()["stopped"])
        self.nav.state = "canceled"
        await self.settle()
        self.assertTrue((await stop)["stopped"])
        self.assertEqual(self.body.actions["trip"]["code"], "stop")
        with self.assertRaisesRegex(Refusal, "stop_latched"):
            await self.send("action.submit", **self.action)
        self.assertEqual(len(self.nav.starts), 1)

    async def test_stuck_goal_fails_closed(self):
        await self.start()
        self.nav.auto_cancel = False
        stop = asyncio.create_task(self.send("stop"))
        await asyncio.sleep(0)
        self.body.cancel_deadline = 0.
        await self.body.poll()
        receipt = await stop
        self.assertFalse(receipt["stopped"])
        self.assertTrue(receipt["failures"])
        self.assertFalse(self.body.actions["trip"]["halted"])
        self.assertFalse(self.op.status["owns_control"])
        await self.body.poll()
        self.assertFalse(self.body.state()["stopped"])

    async def test_manual_takeover_no_reclaim_or_latch(self):
        await self.start()
        marker = len(self.op.calls)
        self.op.transfer("manual")
        await self.settle()
        self.assertFalse(self.body.authorized)
        self.assertFalse(self.body.latch)
        self.assertEqual(self.body.actions["trip"]["code"], "ownership_lost")
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        self.op.transfer("none")
        await self.body.poll()
        self.assertEqual(self.op.calls[marker:], [])

    async def test_withdrawal_names_its_cause_until_armed_again(self):
        self.assertIn("还没有授权", self.body.ownership_reason())
        await self.body.arm_navigation()
        self.assertEqual(self.body.state()["ownership_reason"], None)
        # An idle session loses its grant to a takeover and must not get it back on release.
        self.op.transfer("manual")
        with self.assertLogs(level="WARNING") as logs:
            await self.body.poll()
        self.assertIn("遥控端接管过", logs.output[0])
        self.assertIn("遥控端正在控制", self.body.state()["ownership_reason"])
        self.op.transfer("none")
        await self.body.poll()
        state = self.body.state()
        self.assertFalse(state["owned"])
        self.assertIn("遥控端接管过", state["ownership_reason"])
        self.assertEqual(state["blockers"], [state["ownership_reason"]])
        self.op.neutral_since = time.monotonic() - 1.
        await self.body.arm_navigation()
        self.assertEqual(self.body.withdrawn, "")
        self.op.status["online"] = False
        await self.body.poll()
        self.assertIn("运控状态过期", self.body.state()["ownership_reason"])
        self.op.status["online"] = True
        self.op.neutral_since = time.monotonic() - 1.
        await self.body.arm_navigation()
        await self.body.authorize(False)
        self.assertIn("操作员撤回", self.body.state()["ownership_reason"])

    async def test_edited_places_apply_without_a_restart(self):
        from dataclasses import replace

        edited = replace(self.body.cfg, places={"近点": (1., 0., 0.), "新点": (2., 0., 0.)})
        await self.start()
        with self.assertRaisesRegex(Rejected, "正在前往"):
            await self.body.reload_places(edited)
        self.nav.state = "succeeded"
        self.nav.xy = (1., 0.)
        await self.settle()
        with self.assertRaisesRegex(Rejected, "重新启动会话"):
            await self.body.reload_places(replace(edited, map_id="other-map"))
        self.assertTrue(self.body.valid_args("navigate_place", {"place": "远点"}))
        await self.body.reload_places(edited)
        self.assertTrue(self.body.valid_args("navigate_place", {"place": "新点"}))
        self.assertFalse(self.body.valid_args("navigate_place", {"place": "远点"}))
        self.assertEqual(self.body.caps[0]["input_schema"]["properties"]["place"]["enum"], ["近点", "新点"])
        # The command line reaches it over the private operator socket and reads the new list back.
        from g1_runtime.server import local_command, local_control

        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            path = Path(folder) / "operator.sock"

            async def reload():
                await self.body.reload_places(replace(edited, places={"近点": (1., 0., 0.)}))

            link = Path(folder) / "places.toml"
            link.symlink_to("edited.toml")
            server = await local_control(path, self.body, "sim", reload_places=reload, places_file=link,
                                         endpoint="ws://hmi")
            try:
                info = await local_command(path, "reload_places")
            finally:
                server.close()
            self.assertEqual((info["places_file"], info["endpoint"]),
                             (str((Path(folder) / "edited.toml").resolve()), "ws://hmi"))
        self.assertEqual(info["capabilities"][0]["input_schema"]["properties"]["place"]["enum"], ["近点"])

    async def test_last_place_can_be_removed_from_a_running_session(self):
        from dataclasses import replace

        await self.body.arm_navigation()
        await self.body.reload_places(replace(self.body.cfg, places={}))
        cap = self.body.caps[0]
        self.assertEqual((cap["available"], cap["unavailable_reason"]), (False, "还没有标过地点"))
        self.assertEqual(cap["input_schema"]["properties"]["place"], {"type": "string"})
        for place in ("近点", ""):
            self.assertFalse(self.body.valid_args("navigate_place", {"place": place}))
        self.assertEqual(self.body.state()["blockers"], ["还没有标过地点"])
        await self.body.authorize(False)
        with self.assertRaisesRegex(Rejected, "还没有标过地点"):
            await self.body.arm_navigation()
        await self.body.reload_places(replace(self.body.cfg, places={"近点": (1., 0., 0.)}))
        await self.start()

    async def test_localization_that_started_over_ends_the_authorization(self):
        await self.body.arm_navigation()
        self.nav.outages += 1
        with self.assertLogs(level="WARNING"):
            await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertIn("定位中断过", self.body.state()["ownership_reason"])
        # The operator can authorize the position that was found since then.
        self.op.neutral_since = time.monotonic() - 1.
        await self.start()
        self.assertTrue(self.body.authorized)
        self.nav.outages += 1
        await self.settle()
        self.assertFalse(self.body.authorized)
        self.assertEqual(self.nav.cancels, [self.nav.goal])

    async def test_a_foreign_goal_between_two_polls_ends_the_authorization(self):
        await self.start()
        self.nav.intrusions += 1
        with self.assertLogs(level="WARNING"):
            await self.settle()
        self.assertEqual((self.body.authorized, self.nav.cancels), (False, [self.nav.goal]))
        self.assertIn("其他导航目标", self.body.state()["ownership_reason"])
        self.op.neutral_since = time.monotonic() - 1.
        await self.body.arm_navigation()
        self.assertTrue(self.body.authorized)

    def restart_localization_during(self, name):
        """The localization starts over and recovers while the operator service still answers one request."""
        request = self.op.request

        async def slow(op, **args):
            result = await request(op, **args)
            if op == name:
                self.nav.outages += 1
            return result

        self.op.request = slow

    async def test_localization_that_restarts_during_renewal_stops_the_same_turn(self):
        await self.start()
        self.nav.move(.2, 0., 0.)
        self.body.last_renew = 0.
        self.restart_localization_during("renew")
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))
        await self.settle()
        self.assertFalse(self.body.authorized)
        self.assertIn("定位中断过", self.body.state()["ownership_reason"])

    async def test_localization_that_restarts_during_acquisition_sends_no_goal(self):
        await self.prepare()
        self.restart_localization_during("acquire")
        await self.send("action.submit", **self.action)
        await self.settle()
        self.assertEqual((self.nav.starts, self.body.authorized), ([], False))
        self.assertFalse(any(any(axes) for axes in self.op.speeds))
        self.assertFalse(self.op.status["owns_control"])
        self.assertIn("定位中断过", self.body.state()["ownership_reason"])

    async def test_expiry_closes_before_another_velocity(self):
        await self.start()
        marker = len(self.op.speeds)
        self.body.deadline = time.monotonic() - 1.
        self.nav.move(.2, 0., 0.)
        await self.settle()
        self.assertTrue(self.body.latch)
        self.assertEqual(self.op.speeds[marker:], [(0., 0., 0.)])
        self.assertEqual(self.body.actions["trip"]["code"], "lease_expired")

    async def test_manual_motion_after_takeover_is_not_a_stuck_agent(self):
        await self.start()
        marker = len(self.op.calls)
        self.op.transfer("manual")
        self.op.status["velocity"]["vx"] = .2
        await self.body.poll()
        self.body.cancel_deadline = 0
        await self.body.poll()
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        self.assertEqual(self.op.calls[marker:], [])
        self.assertFalse(self.body.latch)
        self.assertTrue(self.body.actions["trip"]["halted"])
        self.assertFalse(self.body.state()["stopped"])

    async def test_stop_only_reports_unconfirmed_sources(self):
        self.nav.foreign = True
        result = await self.send("stop")
        self.assertFalse(result["stopped"])
        self.assertEqual(result["failures"], ["nav2_goal"])
        self.assertFalse(self.nav.cancels)

    async def test_link_lost_during_refusal_recovery(self):
        await self.start()
        with patch.object(self.op, "refresh", side_effect=[None, TimeoutError()]), \
                patch.object(self.op, "request", side_effect=Rejected("not_owner")):
            with self.assertLogs(level="ERROR"):
                await self.body.poll()
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        self.assertTrue(self.body.latch)
        self.assertFalse(self.body.actions["trip"]["halted"])
        self.assertFalse((await self.send("stop"))["stopped"])

    async def test_zero_twist_is_not_goal_completion(self):
        await self.start()
        self.nav.move(0., 0., 0.)
        await self.body.poll()
        self.assertTrue(self.op.status["owns_control"])
        self.assertFalse(self.body.state()["stopped"])
        self.nav.move(.1, 0., 0.)
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (.1, 0., 0.))
        self.assertEqual(len(self.nav.starts), 1)

    async def test_release_then_braking_completion_preserves_authority(self):
        await self.start()
        self.nav.xy = (1., 0.)
        self.nav.state = "succeeded"
        auth = self.op.status["automation"]
        # operator_service increments revision on release and again after braking.
        request = self.op.request

        async def brake(op, **kwargs):
            result = await request(op, **kwargs)
            if op == "release":
                auth.update(returning=True, braking=True)
            return result

        with patch.object(self.op, "request", brake):
            await self.body.poll()
        await self.body.poll()
        self.assertFalse(self.op.status["owns_control"])
        self.assertFalse(self.body.state()["stopped"])
        auth.update(returning=False, braking=False, revision=auth["revision"] + 1)
        await self.settle()
        self.assertEqual(self.body.actions["trip"]["state"], "succeeded")
        self.assertTrue(self.body.authorized)
        auth["revision"] += 1
        await self.body.poll()
        self.assertFalse(self.body.authorized)

    async def test_takeover_racing_zero_cannot_release_human_control(self):
        await self.start()
        await self.send("action.cancel", action_key="trip")

        async def takeover(op, **kwargs):
            self.assertEqual(op, "velocity")
            self.assertEqual(kwargs["vx"], 0.)
            self.op.transfer("manual")
            raise Rejected("not_owner")

        self.op.request = takeover
        await self.settle()
        self.assertFalse(self.body.latch)
        self.assertFalse(self.body.authorized)
        self.assertTrue(self.body.actions["trip"]["halted"])

    async def test_forward_shapes_turn_and_blocks_reverse(self):
        await self.start()
        for raw, sent in (((-.05, 0., .04), (0., 0., .3)),
                          ((.2, 0., .04), (.2, 0., .3)),
                          ((.2, 0., -.04), (.2, 0., -.3)),
                          ((-.05, 0., 0.), (0., 0., 0.))):
            self.nav.move(*raw)
            await self.body.poll()
            self.assertEqual(self.op.speeds[-1], sent, raw)
        self.body.cfg = replace(self.body.cfg, allow_reverse=True)
        self.nav.move(-.05, 0., 0.)
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (-.05, 0., 0.))

    async def test_a_command_never_outlasts_the_localization(self):
        await self.start()
        for left, speed, longest in ((.3, .2, 150), (.1, .2, 100), (.03, 0., 50)):
            self.nav.move(.2, 0., 0.)
            self.nav.valid_until = time.monotonic() + left
            await self.body.forward()
            sent = next(args for op, args in reversed(self.op.calls) if op == "velocity")
            self.assertEqual(sent["vx"], speed, left)
            self.assertLessEqual(sent["valid_for_ms"], longest)

    async def test_stale_sample_within_configured_ttl_is_forwarded(self):
        await self.start()
        self.nav.sample = Velocity(self.nav.goal, time.monotonic() - .16, (.2, 0., 0.))
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (.2, 0., 0.))
        self.nav.sample = Velocity(self.nav.goal, time.monotonic() - .46, (.2, 0., 0.))
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))
        self.body.cfg = replace(self.body.cfg, velocity_ttl_s=.1)
        self.nav.sample = Velocity(self.nav.goal, time.monotonic() - .16, (.2, 0., 0.))
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))

    async def test_arrival_tolerance_is_configurable(self):
        await self.start()
        self.nav.xy = (1.21, 0.)
        self.nav.state = "succeeded"
        await self.settle()
        self.assertEqual(self.body.actions["trip"]["state"], "succeeded")
        self.assertEqual(self.body.actions["trip"]["result"]["effects"][0]["tolerance"],
                         dict(distance_to_goal_m=.3))
        await self.start_again("tight")
        self.body.cfg = replace(self.body.cfg, arrival_tolerance_m=.1)
        self.nav.xy = (1.21, 0.)
        self.nav.state = "succeeded"
        await self.settle()
        self.assertEqual(self.body.actions["tight"]["code"], "off_goal")

    async def test_cancel_timeout_is_configurable(self):
        await self.start()
        self.body.cfg = replace(self.body.cfg, cancel_timeout_s=.05)
        self.nav.auto_cancel = False
        stop = asyncio.create_task(self.send("stop"))
        await asyncio.sleep(0)
        self.assertLessEqual(self.body.cancel_deadline - time.monotonic(), .05)
        await asyncio.sleep(.07)
        await self.body.poll()
        receipt = await stop
        self.assertFalse(receipt["stopped"])
        self.assertEqual(self.body.actions["trip"]["code"], "cancel_timeout")

    async def test_handback_uses_neutral_commands_not_joint_stillness(self):
        def frame(sequence):
            return dict(stream_id=1, sequence=sequence, available=True, fresh=True,
                        joint_positions=[0]*29, joint_velocities=[.6]*29,
                        orientation=[1, 0, 0, 0], angular_velocity=[0, 0, 0])

        self.op.monitoring = True
        self.op.observe(frame(1))
        self.assertFalse(self.op.settled)
        self.assertEqual(self.op.issue(), "")
        self.assertTrue(self.op.neutral)
        self.assertTrue(self.body.state()["stopped"])
        await self.start()
        self.nav.xy = (1., 0.)
        self.nav.state = "succeeded"
        for i in range(30):
            self.op.observe(frame(2 + i))
            await self.body.poll()
            if not self.body.active:
                break
            await asyncio.sleep(.02)
        self.assertFalse(self.op.settled)
        self.assertEqual(self.body.actions["trip"]["state"], "succeeded")

    async def test_neutral_commands_need_zero_dwell(self):
        self.op.status["command_velocity"]["vx"] = .05
        await self.op.refresh()
        self.assertFalse(self.op.neutral)
        self.op.status["command_velocity"]["vx"] = 0.
        await self.op.refresh()
        self.assertFalse(self.op.neutral)
        self.op.neutral_since -= .25
        self.assertTrue(self.op.neutral)
        self.op.status["automation"]["returning"] = True
        await self.op.refresh()
        self.assertFalse(self.op.neutral)
        self.op.status["automation"]["returning"] = False
        await self.op.refresh()
        self.assertFalse(self.op.neutral)
        self.op.status["velocity"]["wz"] = float("nan")
        await self.op.refresh()
        self.op.neutral_since = time.monotonic() - 1.
        self.assertFalse(self.op.neutral)

    async def test_velocity_gate(self):
        await self.start()
        self.nav.move(2., .4, -1.)
        await self.body.poll()
        self.assertEqual(self.op.speeds[-1], (.4, 0., -.6))
        valid = self.nav.sample
        for sample in (None, replace(valid, goal="old"), replace(valid, at=0.), replace(valid, at=time.monotonic()+1),
                       replace(valid, axes=(1., 2.)), replace(valid, axes=(0., float("nan"), 0.))):
            self.nav.sample = sample
            await self.body.poll()
            self.assertEqual(self.op.speeds[-1], (0., 0., 0.))

    async def test_foreign_goal_closes_output(self):
        await self.start()
        self.nav.foreign = True
        self.nav.move(.2, 0., 0.)
        await self.body.poll()
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        self.assertFalse(self.body.authorized)
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))

    async def test_invalid_motion_feedback_immediately_closes_gate(self):
        await self.start()
        self.op.status["velocity"]["vx"] = float("nan")
        self.nav.move(.3, 0., 0.)
        await self.body.poll()
        self.assertFalse(self.body.authorized)
        self.assertEqual(self.nav.cancels, [self.nav.goal])
        self.assertEqual(self.op.speeds[-1], (0., 0., 0.))
        self.assertFalse(self.op.status["owns_control"])
        self.op.status["velocity"]["vx"] = 0.
        await self.settle()
        self.assertEqual(self.body.actions["trip"]["state"], "failed")

    async def test_lost_localization_and_map_mismatch(self):
        self.nav.map_id = "other-map"
        self.assertFalse((await self.send("location.get"))["known"])
        with self.assertRaises(Rejected):
            await self.body.arm_navigation()
        self.nav.map_id = "test-map"
        self.assertEqual((await self.send("location.get"))["places"][0], dict(place="近点", distance_m=1.))
        await self.start()
        self.nav.age = 10
        await self.settle()
        self.assertEqual(self.body.actions["trip"]["state"], "failed")
        self.assertFalse(self.body.authorized)

    async def test_goal_completion_is_not_arrival(self):
        await self.start()
        self.nav.state = "succeeded"
        await self.settle()
        end = self.body.actions["trip"]
        self.assertEqual(end["state"], "failed")
        self.assertEqual(end["result"]["effects"][0]["verdict"], "contradicted")

    async def test_verified_arrival_after_fresh_pose(self):
        await self.start()
        self.nav.xy = (1., 0.)
        self.nav.state = "succeeded"
        await self.settle()
        end = self.body.actions["trip"]
        self.assertEqual(end["state"], "succeeded")
        self.assertTrue(end["halted"])
        self.assertEqual(end["result"]["effects"][0]["verdict"], "verified")

    async def test_arrival_needs_an_observation_sampled_after_handover(self):
        await self.start()
        self.nav.xy = (1., 0.)
        self.nav.pose_ns = time.monotonic_ns() - 1_000_000  # sampled before control returned
        self.nav.state = "succeeded"
        with self.assertLogs(level="WARNING") as logs:
            await self.settle()
        end = self.body.actions["trip"]
        self.assertEqual(end["state"], "failed")
        self.assertEqual(end["code"], "position_unknown")
        self.assertEqual(end["result"]["effects"][0]["verdict"], "unverified")
        self.assertIn("交权后尚无新的定位观测", "\n".join(logs.output))

    async def test_arrival_waits_briefly_for_a_post_handover_observation(self):
        await self.start()
        self.nav.xy = (1., 0.)
        self.nav.pose_ns = time.monotonic_ns() - 1_000_000
        self.nav.state = "succeeded"
        await self.body.poll()  # control returned; only an older sample was available
        self.assertTrue(self.body.active)
        self.nav.pose_ns = None  # the next sample is collected after the handover
        await self.settle()
        end = self.body.actions["trip"]
        self.assertEqual(end["state"], "succeeded")
        self.assertEqual(end["result"]["effects"][0]["verdict"], "verified")

    async def test_arrival_rejects_a_stale_source_observation(self):
        await self.start()
        self.nav.xy = (1., 0.)
        self.nav.pose_ns = time.monotonic_ns() - 1_000_000
        self.nav.state = "succeeded"
        await self.body.poll()  # handover recorded
        self.nav.pose_ns = time.monotonic_ns()  # new by stamp, delivered late
        await asyncio.sleep(.6)
        with self.assertLogs(level="WARNING") as logs:
            await self.settle()
        end = self.body.actions["trip"]
        self.assertEqual(end["code"], "position_unknown")
        self.assertIn("有效窗口", "\n".join(logs.output))

    async def test_stop_during_acquire_never_starts_planner(self):
        await self.prepare()
        await self.send("action.submit", **self.action)
        request = self.op.request

        async def race(op, **kw):
            reply = await request(op, **kw)
            if op == "acquire":
                self.body.latch_stop("stop")
            return reply

        self.op.request = race
        await self.settle()
        self.assertFalse(self.nav.starts)
        self.assertFalse(any(any(v) for v in self.op.speeds))
        self.assertFalse(self.op.status["owns_control"])
