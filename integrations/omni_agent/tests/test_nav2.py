# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Run only in an isolated ROS_DOMAIN_ID with no real hardware or other navigation nodes."""

import asyncio
import contextlib
from dataclasses import replace
from importlib.util import find_spec
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from g1_runtime import nav_ready, place_ros
from g1_runtime.localization import MAP_ASK_TIMEOUT, Localization, localization_database, localized_pose, map_identity
from g1_runtime.nav2 import Nav2
from g1_runtime.navigation import NavigationBody, Settings, Snapshot
from g1_runtime.place_ros import Sensor
from navigation_fixture import NavigationHmi


ROS = unittest.skipUnless(
    find_spec("rclpy") and find_spec("nav2_msgs") and os.environ.get("G1_NAV2_TESTS") == "1",
    "requires an isolated ROS 2 environment and G1_NAV2_TESTS=1")


def pose_at(x, y):
    """The pose field of an odometry message."""
    return SimpleNamespace(pose=SimpleNamespace(position=SimpleNamespace(x=x, y=y, z=0.)))


class MapRequest:
    """One question about the RTAB-Map mode. The test answers it whenever it likes."""

    def __init__(self, request):
        self.values = None

    def add_done_callback(self, callback):
        self.callback = callback

    def answer(self, *values):
        self.values = [SimpleNamespace(type=4, string_value=str(value)) for value in values]
        self.callback(self)

    def result(self):
        return SimpleNamespace(values=self.values) if self.values else None


class MapTest(unittest.TestCase):
    def test_goal_accepted_after_stop_is_canceled_once(self):
        nav = Nav2.__new__(Nav2)
        nav.lock = threading.Lock()
        nav.state = Snapshot(time.monotonic(), goal="first", state="sending")
        nav.handle = nav.canceling = None
        canceled, callbacks = [], []
        handle = SimpleNamespace(accepted=True, cancel_goal_async=lambda: canceled.append("first"),
                                 get_result_async=lambda: SimpleNamespace(add_done_callback=callbacks.append))
        nav.cancel("first")
        nav._accepted("first", SimpleNamespace(result=lambda: handle))
        nav._cancel_pending()
        self.assertEqual(canceled, ["first"])
        self.assertEqual(nav.snapshot().state, "canceling")
        callbacks[0](SimpleNamespace(result=lambda: SimpleNamespace(status=5)))
        self.assertEqual(nav.snapshot().state, "canceled")

    def test_a_foreign_goal_ends_the_authorization_but_blocks_only_while_it_lasts(self):
        nav = Nav2.__new__(Nav2)
        nav.lock, nav.handle, own, other = threading.Lock(), None, "ab" * 16, "cd" * 16
        nav.state = Snapshot(time.monotonic(), map_id="map", pose=(0., 0., time.monotonic()),
                             valid_until=time.monotonic() + 5., goal=own, state="running")
        basis = nav.state.basis

        def statuses(*goals):
            nav._statuses(SimpleNamespace(status_list=[SimpleNamespace(status=2, goal_info=SimpleNamespace(
                goal_id=SimpleNamespace(uuid=bytes.fromhex(goal)))) for goal in goals]))

        statuses(own)
        self.assertEqual((nav.snapshot().foreign, nav.snapshot().lapsed(basis)), (False, ""))
        for _ in range(2):
            statuses(own, other)
            self.assertIn("其他导航目标", nav.snapshot().issue("map", own))
        self.assertEqual(nav.snapshot().intrusions, 1)
        # The last list may arrive before our own result. Nothing is published after it.
        statuses()
        nav._finish(own, "aborted")
        self.assertIn("其他导航目标", nav.snapshot().lapsed(basis))
        self.assertEqual((nav.snapshot().issue("map"), nav.snapshot().lapsed(nav.snapshot().basis)), ("", ""))

    def test_replayed_frames_and_pre_acceptance_velocity(self):
        nav = Nav2.__new__(Nav2)
        nav.stamps, nav.velocity_ttl_s = {}, .5
        header = SimpleNamespace(stamp=SimpleNamespace(sec=3, nanosec=0))
        self.assertTrue(nav._advances("odom", header))
        self.assertFalse(nav._advances("odom", header))
        header.stamp.sec -= 1
        self.assertFalse(nav._advances("odom", header))
        nav.lock = threading.Lock()
        nav.state = Snapshot(time.monotonic(), goal="current", state="running")
        nav.active = {"current"}
        nav.feedback_at = time.monotonic()
        nav.accepted_ns = time.time_ns() - 1_000_000
        msg = SimpleNamespace(linear=SimpleNamespace(x=.2, y=0.), angular=SimpleNamespace(z=0.))
        nav._velocity(msg, {"source_timestamp": nav.accepted_ns - 1})
        self.assertIsNone(nav.snapshot().sample)
        nav._velocity(msg, {"source_timestamp": time.time_ns()})
        self.assertEqual(nav.snapshot().sample.goal, "current")

    def test_velocity_ttl_is_configurable(self):
        nav = Nav2.__new__(Nav2)
        nav.lock = threading.Lock()
        nav.state = Snapshot(time.monotonic(), goal="current", state="running")
        nav.active = {"current"}
        nav.feedback_at = time.monotonic()
        nav.accepted_ns = time.time_ns() - 1_000_000_000
        nav.velocity_ttl_s = .5
        msg = SimpleNamespace(linear=SimpleNamespace(x=.2, y=0.), angular=SimpleNamespace(z=0.))
        nav._velocity(msg, {"source_timestamp": time.time_ns() - 160_000_000})
        self.assertIsNotNone(nav.snapshot().sample)
        nav._velocity(msg, {"source_timestamp": time.time_ns() - 600_000_000})
        self.assertIsNone(nav.snapshot().sample)

    def test_pose_covariance_quality(self):
        good = [0.] * 36
        self.assertTrue(localized_pose(good, 1.))
        bad = [0.] * 36
        for i in (0, 7, 35):
            bad[i] = 9999.
        self.assertFalse(localized_pose(bad, 1.))
        for i in (0, 7, 35):
            cov = [0.] * 36
            cov[i] = 2.
            self.assertFalse(localized_pose(cov, 1.))
            cov[i] = float("nan")
            self.assertFalse(localized_pose(cov, 1.))
            cov[i] = -1.
            self.assertFalse(localized_pose(cov, 1.))
        self.assertFalse(localized_pose([0.] * 35, 1.))
        # Roll and pitch variances are ignored: RTAB-Map leaves them 9999 or epsilon in 2D.
        planar = [0.] * 36
        planar[21] = planar[28] = 9999.
        self.assertTrue(localized_pose(planar, 1.))

    def test_localization_needs_good_fix_and_dead_reckoning_budget(self):
        nav = Nav2.__new__(Nav2)
        nav._clear()
        nav.max_pose_variance = 1.
        nav.dead_reckoning_m = 1.
        clock = [0]
        nav.now_ns = lambda: clock[0]

        def header(sec, frame="map"):
            clock[0] = sec * 1_000_000_000
            return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=sec, nanosec=0))

        def odom(sec, x, y):
            nav._odom(SimpleNamespace(header=header(sec, "odom"), child_frame_id="base_footprint",
                                      pose=pose_at(x, y)))

        def tf(sec):
            tr = SimpleNamespace(header=header(sec), child_frame_id="odom",
                                 transform=SimpleNamespace(translation=SimpleNamespace(x=0., y=0., z=0.),
                                                           rotation=SimpleNamespace(x=0., y=0., z=0., w=1.)))
            nav._tf(SimpleNamespace(transforms=[tr]))

        def fix(sec, variance):
            cov = [0.] * 36
            for i in (0, 7, 35):
                cov[i] = variance
            msg = SimpleNamespace(header=header(sec), pose=SimpleNamespace(
                covariance=cov, pose=SimpleNamespace(position=SimpleNamespace(x=0., y=0., z=0.))))
            nav._fix(msg)

        odom(1, 0., 0.)
        tf(1)
        self.assertIsNone(nav._position(time.monotonic()))
        fix(1, 9999.)
        self.assertIsNone(nav.fixed_at)
        self.assertIsNone(nav._position(time.monotonic()))
        fix(2, .01)
        self.assertIsNotNone(nav.fixed_at)
        self.assertEqual(nav._position(time.monotonic())[:2], (0., 0.))
        # Standing-still sway below the anchor step does not accumulate.
        for sec, x in ((2, .05), (3, 0.), (4, -.05), (5, 0.)):
            odom(sec, x, 0.)
        self.assertEqual(nav.travel, 0.)
        for sec, x in ((6, .3), (7, .6), (8, .9), (9, 1.2)):
            odom(sec, x, 0.)
        self.assertAlmostEqual(nav.travel, 1.2, places=6)
        self.assertIsNone(nav._position(time.monotonic()))
        fix(10, .01)
        self.assertEqual(nav.travel, 0.)
        self.assertEqual(nav._position(time.monotonic())[:2], (1.2, 0.))
        # Without travel the last fix stays valid, however old it is.
        nav.odom = (1.2, 0., time.monotonic())
        nav.transform = (0., 0., 0., time.monotonic())
        nav.fixed_at = time.monotonic() - 60.
        self.assertEqual(nav._position(time.monotonic())[:2], (1.2, 0.))

    def test_pose_composes_map_to_odom_and_needs_fresh_inputs(self):
        nav = Nav2.__new__(Nav2)
        nav._clear()
        nav.max_pose_variance = 1.
        nav.dead_reckoning_m = 1.
        clock = [0]
        nav.now_ns = lambda: clock[0]

        def header(sec, frame="map"):
            clock[0] = sec * 1_000_000_000
            return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=sec, nanosec=0))

        def odom(sec, x, y):
            nav._odom(SimpleNamespace(header=header(sec, "odom"), child_frame_id="base_footprint",
                                      pose=pose_at(x, y)))

        def tf(sec, dx=0., dy=0., yaw=0.):
            tr = SimpleNamespace(header=header(sec), child_frame_id="odom",
                                 transform=SimpleNamespace(
                                     translation=SimpleNamespace(x=dx, y=dy, z=0.),
                                     rotation=SimpleNamespace(x=0., y=0., z=math.sin(yaw / 2), w=math.cos(yaw / 2))))
            nav._tf(SimpleNamespace(transforms=[tr]))

        odom(1, 1., 0.)
        tf(1, 1., 2., math.pi / 2)
        self.assertIsNone(nav._position(time.monotonic()))  # no /localization_pose fix yet
        nav.fixed_at = time.monotonic()
        x, y = nav._position(time.monotonic())[:2]
        self.assertAlmostEqual(x, 1., places=6)
        self.assertAlmostEqual(y, 3., places=6)
        # Freshness still bounds both inputs.
        nav.odom = (1., 0., time.monotonic() - .6)
        self.assertIsNone(nav._position(time.monotonic()))
        nav.odom = (1., 0., time.monotonic())
        nav.transform = (1., 2., math.pi / 2, time.monotonic() - 1.1)
        self.assertIsNone(nav._position(time.monotonic()))
        nav.transform = (1., 2., math.pi / 2, time.monotonic())
        x, y = nav._position(time.monotonic())[:2]
        self.assertAlmostEqual(x, 1., places=6)
        self.assertAlmostEqual(y, 3., places=6)

    @staticmethod
    def _map_nav(clock):
        nav = Nav2.__new__(Nav2)
        nav._clear()
        nav.max_pose_variance = 1.
        nav.dead_reckoning_m = 1.
        nav.now_ns = lambda: clock[0]
        return nav

    def test_a_source_that_may_have_restarted_needs_a_new_fix(self):
        clock = [0]

        def header(at, frame, now=None):
            clock[0] = round((at if now is None else now) * 1e9)
            return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=int(at), nanosec=round(at % 1 * 1e9)))

        def odom(at, x, now=None):
            nav._odom(SimpleNamespace(header=header(at, "odom", now), child_frame_id="base_footprint",
                                      pose=pose_at(x, 0.)))

        def tf(at, x):
            nav._tf(SimpleNamespace(transforms=[SimpleNamespace(
                header=header(at, "map"), child_frame_id="odom", transform=SimpleNamespace(
                    translation=SimpleNamespace(x=x, y=0., z=0.), rotation=SimpleNamespace(x=0., y=0., z=0., w=1.)))]))

        def fix(at, now=None):
            nav._fix(SimpleNamespace(header=header(at, "map", now), pose=SimpleNamespace(
                covariance=[.01] * 36, pose=pose_at(0., 0.).pose)))

        def x():
            position = nav._position(time.monotonic())
            return position and round(position[0], 2)

        def localized():
            nav = self._map_nav(clock)
            nav.dead_reckoning_m = 5.
            return nav

        def start():
            odom(1., .3)
            tf(1.1, 8.)
            fix(1.2)
            self.assertEqual((x(), nav.outages), (8.3, 0))

        # RTAB-Map comes back and publishes its default map origin before it has recognized anything.
        nav = localized()
        start()
        for at in (2., 2.9, 3.8):
            odom(at, .3)
        tf(3.9, 0.)
        self.assertEqual((x(), nav.outages), (None, 1))
        # An image taken before the restart was matched in the old origin.
        fix(3.8, now=4.)
        self.assertIsNone(x())
        fix(4.1)
        self.assertEqual(x(), .3)
        # FAST-LIO comes back where it now stands, near its former origin or far from it, after a gap or at once.
        for at, now_x in ((12., .02), (1.4, 3.)):
            nav = localized()
            start()
            odom(at, now_x)
            tf(at + .1, 8.)
            self.assertEqual((x(), nav.outages), (None, 2 if at > 2. else 1))
        # A short gap, fast walking and messages that are only late are no restart.
        nav = localized()
        start()
        odom(1.9, 1.2)
        tf(2., 8.)
        for at in (2.4, 2.9, 3.4):
            odom(at, 1.2, now=at + .8)
        odom(4.3, 1.2)
        tf(2.9, 8.)
        tf(3.8, 8.)
        tf(4.4, 8.)
        self.assertEqual((x(), nav.outages), (9.2, 0))

    def test_a_delay_before_arrival_counts_towards_the_age(self):
        def position(odom_age, tf_age, silence):
            nav = self._map_nav([10_000_000_000])
            nav.fixed_at = time.monotonic()

            def header(frame, age):
                return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=9, nanosec=round((1. - age) * 1e9)))

            nav._odom(SimpleNamespace(header=header("odom", odom_age), child_frame_id="base_footprint",
                                      pose=pose_at(1., 0.)))
            nav._tf(SimpleNamespace(transforms=[SimpleNamespace(
                header=header("map", tf_age), child_frame_id="odom", transform=SimpleNamespace(
                    translation=SimpleNamespace(x=0., y=0., z=0.),
                    rotation=SimpleNamespace(x=0., y=0., z=0., w=1.)))]))
            return nav._position(time.monotonic() + silence)

        self.assertIsNotNone(position(.4, .4, 0.))
        self.assertIsNone(position(.4, .1, .3))
        self.assertIsNone(position(.01, .8, .3))
        # The body repeats the odometry check on this time later.
        self.assertAlmostEqual(time.monotonic() - position(.4, .1, 0.)[2], .4, delta=.05)
        # A publisher whose clock runs ahead gains no extra time.
        self.assertIsNone(position(-.4, .1, .6))

    def test_a_snapshot_expires_with_its_first_input_even_when_navigation_stalls(self):
        def issue(stall, odom=0., tf=0., mode=0.):
            now = time.monotonic()
            nav = self._map_nav([10_000_000_000])
            nav.lock, nav.request, nav.handle, nav.canceling = threading.Lock(), None, None, None
            nav.state, nav.velocity = Snapshot(0.), MagicMock()
            nav.velocity.handle.take_message.return_value = None
            nav._graph_problem = lambda now: ""
            nav.odom, nav.odom_ns = (1., 0., now - odom), 10_000_000_000
            nav.transform, nav.fixed_at = (0., 0., 0., now - tf), now
            nav.map_id, nav.mode_at = "map", now - mode
            nav._tick()
            self.assertEqual(nav.snapshot().issue("map"), "")
            with patch("g1_runtime.navigation.time", SimpleNamespace(monotonic=lambda: now + stall)):
                return nav.snapshot().issue("map")

        self.assertEqual(issue(.3), "")
        for late in (dict(odom=.4), dict(tf=.9), dict(mode=4.9)):
            self.assertIn("过期", issue(.3, **late), late)

    def test_delayed_sources_cannot_refresh_localization_or_travel_budget(self):
        clock = [0]
        nav = self._map_nav(clock)

        def header(sec, frame="map"):
            return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=sec, nanosec=0))

        def odom(sec, x):
            clock[0] = sec * 1_000_000_000
            nav._odom(SimpleNamespace(header=header(sec, "odom"), child_frame_id="base_footprint",
                                      pose=pose_at(x, 0.)))

        def tf(sec):
            clock[0] = sec * 1_000_000_000
            tr = SimpleNamespace(header=header(sec), child_frame_id="odom",
                                 transform=SimpleNamespace(translation=SimpleNamespace(x=0., y=0., z=0.),
                                                           rotation=SimpleNamespace(x=0., y=0., z=0., w=1.)))
            nav._tf(SimpleNamespace(transforms=[tr]))

        def fix(sec, variance=.01, *, at=None):
            clock[0] = (sec if at is None else at) * 1_000_000_000
            cov = [0.] * 36
            for i in (0, 7, 35):
                cov[i] = variance
            nav._fix(SimpleNamespace(header=header(sec), pose=SimpleNamespace(
                covariance=cov, pose=SimpleNamespace(position=SimpleNamespace(x=0., y=0., z=0.)))))

        odom(2, 0.)
        tf(2)
        fix(2)
        self.assertIsNotNone(nav.fixed_at)
        for sec, x in ((3, 0.), (4, .3), (5, .6), (6, .9), (7, 1.2)):
            odom(sec, x)
        self.assertAlmostEqual(nav.travel, 1.2, places=6)
        self.assertIsNone(nav._position(time.monotonic()))
        fixed_at, stamps = nav.fixed_at, dict(nav.stamps)
        # A relocalization sampled long ago but delivered now must not zero the budget.
        fix(8, at=30)
        self.assertEqual(nav.fixed_at, fixed_at)
        self.assertEqual(nav.travel, 1.2)
        self.assertEqual(nav.stamps, stamps)
        self.assertIsNone(nav._position(time.monotonic()))
        # Nor may a stale odometry or transform sample move the anchor or look fresh.
        nav._odom(SimpleNamespace(header=SimpleNamespace(frame_id="odom", stamp=SimpleNamespace(sec=9, nanosec=0)),
                                  child_frame_id="base_footprint",
                                  pose=pose_at(9., 0.)))
        self.assertEqual(nav.odom[:2], (1.2, 0.))
        self.assertEqual(nav.odom_ns, 7_000_000_000)
        self.assertEqual(nav.stamps, stamps)
        tr = SimpleNamespace(header=SimpleNamespace(frame_id="map", stamp=SimpleNamespace(sec=10, nanosec=0)),
                             child_frame_id="odom",
                             transform=SimpleNamespace(translation=SimpleNamespace(x=5., y=0., z=0.),
                                                       rotation=SimpleNamespace(x=0., y=0., z=0., w=1.)))
        nav._tf(SimpleNamespace(transforms=[tr]))
        self.assertEqual(nav.stamps, stamps)
        # After that gap a new fix is not combined with the transform from before it.
        fix(30)
        self.assertIsNone(nav._position(time.monotonic()))
        odom(31, 1.2)
        tf(31)
        fix(31)
        self.assertNotEqual(nav.fixed_at, fixed_at)
        self.assertEqual(nav.travel, 0.)
        self.assertIsNotNone(nav._position(time.monotonic()))

    def test_a_late_localization_keeps_what_was_walked_since_its_image(self):
        clock = [0]
        nav = self._map_nav(clock)

        def header(ms, frame):
            return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=ms // 1000, nanosec=ms % 1000 * 1_000_000))

        def walk(start, end):
            for ms in range(start, end, 100):  # 0.6 m/s
                clock[0] = ms * 1_000_000
                nav._odom(SimpleNamespace(header=header(ms, "odom"), child_frame_id="base_footprint",
                                          pose=pose_at(ms * .0006, 0.)))

        def fix(ms):
            nav._fix(SimpleNamespace(header=header(ms, "map"), pose=SimpleNamespace(
                covariance=[.01] * 36, pose=pose_at(0., 0.).pose)))

        walk(1000, 6000)
        fix(4000)
        self.assertAlmostEqual(nav.travel, 1.14, delta=.12)
        fix(5900)
        self.assertAlmostEqual(nav.travel, 0., delta=.12)
        walk(6000, 20_000)
        self.assertLess(len(nav.steps), 30)  # only as far back as a localization may reach

    def test_localization_before_odometry_still_enforces_travel_budget(self):
        clock = [1_000_000_000]
        nav = self._map_nav(clock)

        def header(sec, frame="map"):
            clock[0] = sec * 1_000_000_000
            return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=sec, nanosec=0))

        def odom(sec, x):
            nav._odom(SimpleNamespace(header=header(sec, "odom"), child_frame_id="base_footprint",
                                      pose=pose_at(x, 0.)))

        tr = SimpleNamespace(header=header(1), child_frame_id="odom",
                             transform=SimpleNamespace(translation=SimpleNamespace(x=0., y=0., z=0.),
                                                       rotation=SimpleNamespace(x=0., y=0., z=0., w=1.)))
        nav._tf(SimpleNamespace(transforms=[tr]))
        cov = [0.] * 36
        nav._fix(SimpleNamespace(header=header(1), pose=SimpleNamespace(
            covariance=cov, pose=SimpleNamespace(position=SimpleNamespace(x=0., y=0., z=0.)))))
        self.assertIsNotNone(nav.fixed_at)
        self.assertIsNone(nav.travel_anchor)  # no odometry had arrived yet
        odom(2, 0.)
        self.assertEqual(nav.travel_anchor, (0., 0.))
        odom(3, .3)
        self.assertAlmostEqual(nav.travel, .3, places=6)
        self.assertIsNotNone(nav._position(time.monotonic()))
        for sec, x in ((4, .6), (5, .9), (6, 1.2), (7, 1.5)):
            odom(sec, x)
        self.assertAlmostEqual(nav.travel, 1.5, places=6)
        self.assertIsNone(nav._position(time.monotonic()))

    def test_database_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "map.db"
            with self.assertRaises(OSError):
                map_identity(path)
            db = sqlite3.connect(path)
            self.addCleanup(db.close)
            db.execute("CREATE TABLE Node(id,stamp,time_enter)")
            with self.assertRaises(ValueError):
                map_identity(path)
            db.execute("INSERT INTO Node VALUES (1,2.0,'first')")
            db.commit()
            identity = map_identity(path)
            db.execute("UPDATE Node SET time_enter='second'")
            db.commit()
            self.assertNotEqual(identity, map_identity(path))


class MapCheck(unittest.TestCase):
    """RTAB-Map may answer its parameter service late, or not at all."""

    def observer(self, kind=Localization):
        nav = kind.__new__(kind)
        self.requests, self.warnings = [], []
        nav.node = SimpleNamespace(get_logger=lambda: SimpleNamespace(warning=self.warnings.append))
        self.dropped = []

        def call(request):
            self.requests.append(MapRequest(request))
            return self.requests[-1]

        nav.params = SimpleNamespace(service_is_ready=lambda: True, call_async=call,
                                     remove_pending_request=self.dropped.append)
        nav._map_request = lambda: None
        nav.now_ns = time.time_ns
        nav._clear()
        return nav

    @staticmethod
    def database(folder):
        path = Path(folder) / "map.db"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE Node(id,stamp,time_enter)")
        db.execute("INSERT INTO Node VALUES (1,2.0,'sim')")
        db.commit()
        db.close()
        return path

    def test_lost_reply_keeps_the_confirmation_until_it_expires(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.database(folder)
            nav = self.observer()
            nav._query_map()
            self.requests[0].answer("false", path)
            confirmed, now = nav.map_id, time.monotonic()
            self.assertEqual(confirmed, map_identity(path))
            self.assertEqual(nav.map_problem(now), "")
            nav.fixed_at = now
            nav._query_map()
            self.requests[1].answer()
            self.assertEqual((nav.map_id, nav.fixed_at), (confirmed, now))
            self.assertEqual(len(self.warnings), 1)
            self.assertIn("固定地图", nav.map_problem(now + 60.))
            # A real answer that RTAB-Map is mapping withdraws the map at once.
            nav._query_map()
            self.requests[2].answer("true", path)
            self.assertEqual((nav.map_id, nav.fixed_at), ("", None))
            self.assertIn("固定地图", nav.map_problem(time.monotonic()))

    def test_unanswered_request_is_asked_again(self):
        nav = self.observer()
        nav._query_map()
        nav._query_map()
        self.assertEqual(len(self.requests), 1)
        nav.ask_at -= MAP_ASK_TIMEOUT + 1.
        nav._query_map()
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.dropped, self.requests[:1])
        self.assertIn("未回复", self.warnings[0])

    def test_an_answer_that_was_given_up_on_cannot_confirm_the_map(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.database(folder)
            nav = self.observer()
            nav._query_map()
            nav.ask_at -= MAP_ASK_TIMEOUT + 1.
            nav._query_map()
            late, current = self.requests
            late.answer("false", path)
            self.assertEqual(nav.map_id, "")
            nav._query_map()
            self.assertEqual(len(self.requests), 2)  # the current request still waits for its own answer
            current.answer("true", path)
            late.answer("false", path)
            self.assertIn("固定地图", nav.map_problem(time.monotonic()))
            # Late is late, also when the answer comes just before the timer would have given up.
            nav._query_map()
            nav.ask_at -= MAP_ASK_TIMEOUT + .2
            self.requests[2].answer("false", path)
            self.assertEqual(nav.map_id, "")
            nav._query_map()
            self.requests[3].answer("false", path)
            self.assertEqual(nav.map_problem(time.monotonic()), "")

    def test_another_map_needs_a_pose_and_transform_sampled_after_the_switch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.database(folder)
            nav = self.observer()
            nav.max_pose_variance, nav.dead_reckoning_m = 1., 5.
            clock = [10_000]
            nav.now_ns = lambda: clock[0] * 1_000_000

            def header(frame, ms):
                return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(
                    sec=ms // 1000, nanosec=ms % 1000 * 1_000_000))

            def confirm(incremental):
                nav._query_map()
                self.requests[-1].answer(incremental, path)

            def tf(ms):
                nav._tf(SimpleNamespace(transforms=[SimpleNamespace(
                    header=header("map", ms), child_frame_id="odom", transform=SimpleNamespace(
                        translation=SimpleNamespace(x=2., y=0., z=0.),
                        rotation=SimpleNamespace(x=0., y=0., z=0., w=1.)))]))

            def fix(ms):
                nav._fix(SimpleNamespace(header=header("map", ms), pose=SimpleNamespace(
                    covariance=[.01] * 36, pose=pose_at(0., 0.).pose)))

            def localized():
                return nav._position(time.monotonic()) is not None

            confirm("false")
            for ms in (10_100, 11_000):
                clock[0] = ms
                nav._odom(SimpleNamespace(header=header("odom", ms), child_frame_id="base_footprint",
                                          pose=pose_at(1., 0.)))
                tf(ms)
                if ms == 10_100:
                    fix(ms)
                self.assertTrue(localized())
            clock[0] = 11_040
            confirm("true")
            confirm("false")
            clock[0] = 11_100
            fix(10_200)
            tf(11_020)
            self.assertEqual((nav.fixed_at, nav.transform), (None, None))
            fix(11_050)
            self.assertFalse(localized())
            tf(11_050)
            self.assertTrue(localized())

    def test_a_queued_goal_is_not_sent_for_a_localization_that_restarted(self):
        def send(outages):
            nav, sent = Nav2.__new__(Nav2), []
            nav.lock, nav.request, nav.handle = threading.Lock(), None, None
            nav.state = Snapshot(time.monotonic(), map_id="map", pose=(0., 0., time.monotonic()),
                                 valid_until=time.monotonic() + 5., outages=1)
            nav._goal = nav._uuid = MagicMock()
            nav.client = SimpleNamespace(send_goal_async=lambda *args, **kwargs: sent.append(args) or MagicMock())
            nav.start("ab" * 16, (1., 0., 0.), "map", (1, 0))
            nav.state = replace(nav.state, outages=outages)
            nav._send(*nav.request)
            return len(sent), nav.state.state

        self.assertEqual(send(1), (1, "sending"))
        self.assertEqual(send(2), (0, "rejected"))

    def test_place_sensor_adds_heading_and_skips_odometry_without_a_pose(self):
        nav = self.observer(Sensor)
        nav.odom_yaw, nav.dead_reckoning_m = 0., 5.
        nav.now_ns = lambda: 1_000_000_000

        def header(frame, nanosec):
            return SimpleNamespace(frame_id=frame, stamp=SimpleNamespace(sec=1, nanosec=nanosec))

        def odom(x, nanosec, yaw=0., norm=1.):
            return nav._odom(SimpleNamespace(
                header=header("odom", nanosec), child_frame_id="base_footprint",
                pose=SimpleNamespace(pose=SimpleNamespace(
                    position=SimpleNamespace(x=x, y=0., z=0.),
                    orientation=SimpleNamespace(x=0., y=0., z=norm * math.sin(yaw / 2), w=norm * math.cos(yaw / 2))))))

        self.assertFalse(odom(0., 1, norm=0.))
        self.assertIsNone(nav.odom)
        self.assertIn("固定地图", nav.snapshot()[0])
        nav.map_id, nav.mode_at = "map", time.monotonic()
        self.assertIn("/odom", nav.snapshot()[0])
        self.assertTrue(odom(0., 2, yaw=math.pi / 2))  # the odometry origin is a place like any other
        nav._tf(SimpleNamespace(transforms=[SimpleNamespace(
            header=header("map", 1), child_frame_id="odom", transform=SimpleNamespace(
                translation=SimpleNamespace(x=2., y=0., z=0.),
                rotation=SimpleNamespace(x=0., y=0., z=1., w=0.)))]))
        self.assertIn("/localization_pose", nav.snapshot()[0])
        nav.fixed_at = time.monotonic()
        problem, (x, y, yaw, _) = nav.snapshot()
        self.assertEqual(problem, "")
        self.assertAlmostEqual(x, 2.)
        self.assertAlmostEqual(y, 0.)
        self.assertAlmostEqual(yaw, -math.pi / 2)


@ROS
class Tools(unittest.TestCase):
    def test_readiness_and_place_measurement(self):
        import rclpy
        from geometry_msgs.msg import PoseWithCovarianceStamped, TransformStamped, Twist
        from nav2_msgs.action import NavigateToPose
        from nav_msgs.msg import Odometry
        from rclpy.action import ActionServer
        from rclpy.executors import SingleThreadedExecutor
        from sensor_msgs.msg import Image
        from tf2_msgs.msg import TFMessage

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "map.db"
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE Node(id,stamp,time_enter)")
            db.execute("INSERT INTO Node VALUES (1,2.0,'sim')")
            db.commit()
        context = rclpy.Context()
        rclpy.init(context=context)
        self.addCleanup(context.try_shutdown)
        node = rclpy.create_node("rtabmap", context=context)
        node.declare_parameter("Mem/IncrementalMemory", False)
        node.declare_parameter("database_path", str(path))
        smoother = rclpy.create_node("velocity_smoother", context=context)
        smoother.create_publisher(Twist, "/cmd_vel", 1)
        node.create_publisher(Image, "/camera/color/image_raw", 1)
        ActionServer(node, NavigateToPose, "/navigate_to_pose", lambda goal: NavigateToPose.Result())
        odometry = node.create_publisher(Odometry, "/odom", 10)
        transforms = node.create_publisher(TFMessage, "/tf", 10)
        fixes = node.create_publisher(PoseWithCovarianceStamped, "/localization_pose", 10)
        ahead = 0.  # seconds, or None to stay silent
        east = 1.

        def publish():
            if ahead is None:
                return
            stamp = (node.get_clock().now() + rclpy.duration.Duration(seconds=ahead)).to_msg()
            odom, fix, tr = Odometry(), PoseWithCovarianceStamped(), TransformStamped()
            odom.header.stamp = fix.header.stamp = tr.header.stamp = stamp
            odom.header.frame_id = tr.child_frame_id = "odom"
            odom.child_frame_id = "base_footprint"
            fix.header.frame_id = tr.header.frame_id = "map"
            odom.pose.pose.position.x, odom.pose.pose.orientation.w = east, 1.
            tr.transform.translation.y, tr.transform.rotation.w = 2., 1.
            odometry.publish(odom)
            transforms.publish(TFMessage(transforms=[tr]))
            fixes.publish(fix)

        node.create_timer(.1, publish)
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)
        spinning = threading.Thread(target=executor.spin, daemon=True)
        spinning.start()
        self.addCleanup(spinning.join, 2)
        self.addCleanup(executor.shutdown, 1)

        self.assertEqual(nav_ready.probe(str(path)), (True, [], ["FAST-LIO", "RTAB-Map", "Nav2"]))
        x, y, yaw, map_id = place_ros.measure(timeout=8.)
        self.assertEqual((x, y, yaw, map_id), (1., 2., 0., map_identity(path)))

        def during_the_probe(ahead_then, east_then):
            """Change the odometry after the probe has found everything it asks for."""
            def change(reply):
                nonlocal ahead, east
                ahead, east = ahead_then, east_then
                return localization_database(reply)

            with patch.object(nav_ready, "localization_database", change):
                return nav_ready.probe(str(path))[1]

        self.assertIn("里程计落后", "".join(during_the_probe(None, 1.)))
        ahead = 0.
        self.assertIn("里程计已发散", "".join(during_the_probe(0., 1234.)))
        ahead, east = 0., 1.
        stranger = rclpy.create_node("velocity_smoother", context=context, namespace="/other")
        stranger.create_publisher(Twist, "/cmd_vel", 1)
        ahead = 2.
        ready, problems, _ = nav_ready.probe(str(path))
        self.assertFalse(ready)
        self.assertIn("快 2.0 秒", problems[0])
        self.assertIn("速度发布者", problems[-1])
        ahead = None
        self.assertIn("收不到 /odom", nav_ready.probe(str(path), 1.)[1][0])


@ROS
class Nav2Test(unittest.IsolatedAsyncioTestCase):
    async def test_nav2_goal_stop_and_graph_exclusion(self):
        import rclpy
        from geometry_msgs.msg import PoseWithCovarianceStamped, TransformStamped, Twist
        from nav2_msgs.action import NavigateToPose
        from nav_msgs.msg import Odometry
        from rclpy.action import ActionClient, ActionServer, CancelResponse
        from tf2_msgs.msg import TFMessage

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "map.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE Node(id,stamp,time_enter)")
            db.execute("INSERT INTO Node VALUES (1,2.0,'sim')")
            db.commit()
            db.close()
            rclpy.init()
            self.addCleanup(rclpy.shutdown)
            rt = rclpy.create_node("rtabmap")
            self.addCleanup(rt.destroy_node)
            rt.declare_parameter("Mem/IncrementalMemory", False)
            rt.declare_parameter("database_path", str(path))
            smoother = rclpy.create_node("velocity_smoother")
            self.addCleanup(smoother.destroy_node)
            velocities = smoother.create_publisher(Twist, "/cmd_vel", 1)
            recovery = rclpy.create_node("behavior_server")
            self.addCleanup(recovery.destroy_node)
            for _ in range(2):
                recovery.create_publisher(Twist, "/cmd_vel", 1)
            fixes = rt.create_publisher(PoseWithCovarianceStamped, "/localization_pose", 10)
            odometry = rt.create_publisher(Odometry, "/odom", 10)
            transforms = rt.create_publisher(TFMessage, "/tf", 10)
            goals = []
            canceled = []

            def cancel(handle):
                canceled.append(bytes(handle.goal_id.uuid).hex())
                return CancelResponse.ACCEPT

            def result(handle):
                if handle.is_cancel_requested:
                    handle.canceled()
                else:
                    handle.succeed()
                return NavigateToPose.Result()

            server = ActionServer(rt, NavigateToPose, "/navigate_to_pose", result,
                                  handle_accepted_callback=goals.append, cancel_callback=cancel)
            self.addCleanup(server.destroy)
            settings = Settings("sonic", map_identity(path), {"门口": (1., 0., .5)}, (.4, 0., .6))
            nav = Nav2(settings)
            self.addCleanup(nav.close)
            op = NavigationHmi()
            body = NavigationBody(op, nav, settings)
            self.addCleanup(body.close)
            cmd = Twist()
            cmd.linear.x = .2
            fix = PoseWithCovarianceStamped()
            fix.header.frame_id = "map"
            tr = TransformStamped()
            tr.header.frame_id = "map"
            tr.child_frame_id = "odom"
            tr.transform.rotation.w = 1.
            odom = Odometry()
            odom.header.frame_id = "odom"
            odom.child_frame_id = "base_footprint"

            recognized = [True]

            async def until(condition, timeout=5):
                deadline = time.monotonic() + timeout
                while not condition():
                    if time.monotonic() > deadline:
                        self.fail(f"{nav.snapshot()} {op.calls[-4:]} {body.actions}")
                    fix.header.stamp = tr.header.stamp = odom.header.stamp = rt.get_clock().now().to_msg()
                    if recognized[0]:
                        fixes.publish(fix)
                    transforms.publish(TFMessage(transforms=[tr]))
                    odometry.publish(odom)
                    velocities.publish(cmd)
                    for goal in goals:
                        if goal.is_active and not goal.is_cancel_requested:
                            goal.publish_feedback(NavigateToPose.Feedback())
                    for _ in range(4):
                        rclpy.spin_once(rt, timeout_sec=0.)
                    await body.poll()
                    await asyncio.sleep(.01)

            await until(lambda: body.available("navigate_place"))
            self.assertFalse(op.calls)
            # The sources were silent and may have restarted: their poses alone count again only after a new fix.
            recognized[0], outages = False, nav.snapshot().outages
            await asyncio.sleep(1.3)
            await until(lambda: nav.snapshot().outages > outages)
            await until(lambda: min(nav.odom[2], nav.transform[3]) > time.monotonic() - .1)
            self.assertIsNone(nav.snapshot().pose)
            recognized[0] = True
            await until(lambda: body.available("navigate_place"))
            duplicate = ActionServer(smoother, NavigateToPose, "/navigate_to_pose", result)
            try:
                await until(lambda: "目标服务" in nav.snapshot().problem)
                self.assertFalse(body.available("navigate_place"))
            finally:
                duplicate.destroy()
            await until(lambda: body.available("navigate_place"))
            listener = smoother.create_subscription(Twist, "/cmd_vel", lambda msg: None, 1)
            await until(lambda: "不独占" in nav.snapshot().problem)
            smoother.destroy_subscription(listener)
            await until(lambda: body.available("navigate_place"))
            other_publisher = rt.create_publisher(Twist, "/cmd_vel", 1)
            await until(lambda: "发布者" in nav.snapshot().problem)
            rt.destroy_publisher(other_publisher)
            await until(lambda: body.available("navigate_place"))
            await body.arm_navigation()
            peer = object()
            lease = await body.command(peer, "lease.acquire", {})

            async def submit(key):
                await body.command(peer, "lease.renew", {"epoch": lease["epoch"]})
                await body.command(peer, "action.submit", dict(action_key=key, capability_id="navigate_place",
                                   epoch=lease["epoch"], args={"place": "门口"}))
                await until(lambda: any(op.speeds) and op.speeds[-1][0] == .2)

            await submit("first")
            self.assertEqual(goals[0].request.pose.pose.position.x, 1.)
            self.assertEqual(goals[0].request.pose.header.frame_id, "map")
            self.assertEqual(bytes(goals[0].goal_id.uuid).hex(), body.goal)
            await body.command(peer, "action.cancel", {"action_key": "first"})
            await until(lambda: goals[0].is_cancel_requested)
            self.assertFalse(body.state()["stopped"])
            goals[0].execute()
            await until(lambda: not body.active)
            self.assertEqual(body.actions["first"]["code"], "brain_cancel")
            self.assertTrue(body.actions["first"]["halted"])

            await submit("second")
            own = body.goal
            other = ActionClient(rt, NavigateToPose, "/navigate_to_pose")
            self.addCleanup(other.destroy)
            self.assertTrue(other.wait_for_server(timeout_sec=1.))
            other.send_goal_async(NavigateToPose.Goal())
            await until(lambda: len(goals) == 3 and goals[1].is_cancel_requested)
            self.assertFalse(body.authorized)
            self.assertEqual(canceled, [bytes(goals[0].goal_id.uuid).hex(), own])
            self.assertFalse(goals[2].is_cancel_requested)
            self.assertEqual(op.speeds[-1], (0., 0., 0.))
            goals[1].execute()
            goals[2].execute()
            await until(lambda: not body.active)
            self.assertFalse(body.latch)
