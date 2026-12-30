# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Offline checks for g1-agent nav: site nav config, stack commands and session switching."""

import contextlib
import fcntl
import io
import itertools
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import g1_ctl
from g1_runtime import nav_config, nav_ready, places

ROOT = Path(__file__).resolve().parent.parent
MAP_ID = "rtabmap:1@1.000000@2026-01-01 00:00:00"


def make_db(path, identity=MAP_ID):
    node_id, stamp, enter = identity[len("rtabmap:"):].split("@")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE Node (id INTEGER PRIMARY KEY, stamp REAL, time_enter TEXT)")
    db.execute("INSERT INTO Node VALUES (?, ?, ?)", (int(node_id), float(stamp), enter))
    db.commit()
    db.close()
    return identity


def write_nav(site, **overrides):
    values = {
        "database": str(site / "map.db"),
        "places": str(site / "places.toml"),
        "domain": 73,
    }
    values.update(overrides)
    lines = []
    for key, value in values.items():
        if isinstance(value, str):
            lines.append(f"{key} = {json.dumps(value)}")
        elif isinstance(value, bool):
            lines.append(f"{key} = {'true' if value else 'false'}")
        elif isinstance(value, int):
            lines.append(f"{key} = {value}")
        elif isinstance(value, float):
            lines.append(f"{key} = {value}")
        elif isinstance(value, list):
            lines.append(f"{key} = " + json.dumps(value))
    (site / "nav.toml").write_text("\n".join(lines) + "\n")
    return site / "nav.toml"


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def session(owned=False, reason="还没有授权导航，要操作员授权", places=("会议室", "起点"), **state):
    """Status reply of a running navigation session."""
    values = dict(owned=owned, motion_ready=owned, ownership_reason=None if owned else reason,
                  blockers=[] if owned else [reason], active_actions=[],
                  latch=dict(latched=not owned, reason="navigation_startup"))
    values.update(state)
    caps = [dict(capability_id="navigate_place", input_schema=dict(properties=dict(place=dict(enum=list(places)))))]
    return dict(state=values, capabilities=caps)


def recorded(pid, command=("x",), log="l"):
    return g1_ctl._record(type("P", (), {"pid": pid})(), list(command), log)


class NavConfig(unittest.TestCase):
    def test_defaults_and_explicit_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            write_nav(site)
            nav = nav_config.load(site / "nav.toml", site)
            self.assertEqual(nav["places"], site / "places.toml")
            self.assertEqual(nav["connection"], site / "connection.json")
            self.assertEqual(nav["stop_source"], "remote")
            self.assertEqual(nav["wait"], 90.0)
            self.assertEqual(nav["domain"], 73)
            self.assertEqual(nav["ros_setup"], [])
            self.assertEqual((nav["start"], nav["stop"]), ([], []))
            self.assertEqual(nav["voice_socket"], Path(f"/run/user/{os.getuid()}/g1-voicekit/voice.sock"))
            write_nav(site, stop_source="estop", wait=30, ros_setup=["/opt/ros/humble/setup.bash"],
                      start=[["/bin/true", "a"]], stop=[["/bin/false"]])
            nav = nav_config.load(site / "nav.toml", site)
            self.assertEqual(nav["stop_source"], "estop")
            self.assertEqual(nav["wait"], 30)
            self.assertEqual(nav["ros_setup"], ["/opt/ros/humble/setup.bash"])
            self.assertEqual(nav["start"], [["/bin/true", "a"]])

    def test_rejects_unknown_missing_and_bad_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            path = write_nav(site)
            path.write_text(path.read_text() + 'extra = 1\n')
            with self.assertRaises(ValueError):
                nav_config.load(path, site)
            (site / "missing.toml").write_text('connection = "/x.json"\n')
            with self.assertRaises(ValueError):
                nav_config.load(site / "missing.toml", site)
            for bad in ({"domain": 233}, {"domain": True}, {"domain": -1}, {"wait": 0.1}, {"wait": 601},
                        {"stop_source": "voice"}, {"connection": "relative.json"},
                        {"database": "/x.db\0"}, {"ros_setup": ["relative/setup.bash"]},
                        {"start": "bash x.sh"}, {"start": [[]]}, {"start": [["bash", 1]]}):
                write_nav(site, **bad)
                with self.assertRaises(ValueError, msg=str(bad)):
                    nav_config.load(path, site)
            with self.assertRaises(ValueError):
                nav_config.load(site / "absent.toml", site)

    def test_refuses_velocity_bridge_in_start_and_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            for key in ("start", "stop"):
                write_nav(site, **{key: [["bash", "/opt/g1/run_cmd_vel_bridge.sh"]]})
                with self.assertRaises(ValueError):
                    nav_config.load(site / "nav.toml", site)
                write_nav(site, **{key: [["/usr/bin/python3", "g1_cmd_vel_bridge.py"]]})
                with self.assertRaises(ValueError):
                    nav_config.load(site / "nav.toml", site)

    def test_session_config_merges_site_planner_model(self):
        template = (ROOT / "navigation.toml").read_text(encoding="utf-8")
        robot = {"planner": {"model": {
            "base_url": "https://api.deepseek.com", "model": "deepseek-flash", "context_window": 32768,
            "vision": False, "api_key_env": "LLM_API_KEY", "keep_warm_s": 15,
            "extra": {"planning": {"thinking": {"type": "disabled"}},
                      "prewarm": {"thinking": {"type": "disabled"}}}}}}
        text = nav_config.session_config(template, robot)
        from g1_runtime.compat import tomllib

        data = tomllib.loads(text)
        self.assertEqual(data["planner"]["model"]["model"], "deepseek-flash")
        self.assertEqual(data["planner"]["model"]["extra"]["prewarm"]["thinking"], {"type": "disabled"})
        self.assertIs(data["planner"]["model"]["vision"], False)
        self.assertEqual(data["core"]["fast"]["phrases"]["停下"], "stop")
        with self.assertRaises(ValueError):
            nav_config.session_config(template, {"planner": {}})
        with self.assertRaises(ValueError):
            nav_config.session_config(template, {"planner": {"model": {"base_url": "x"}}})
        with self.assertRaises(ValueError):
            nav_config.session_config(template + '\n[planner.model]\nbase_url = "a"\nmodel = "b"\n', robot)


class Environment(unittest.TestCase):
    def test_sources_setup_and_sets_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            setup = Path(tmp) / "setup.sh"
            setup.write_text('echo a warning\nexport G1_TEST_ROS=yes\nexport PYTHONPATH=/ros/site:$PYTHONPATH\n')
            nav = {"ros_setup": [str(setup)], "domain": 73}
            env = g1_ctl.ros_environment(nav, base={"PATH": "/usr/bin:/bin", "PYTHONPATH": "/agent"})
            self.assertFalse([name for name in env if "warning" in name])
            self.assertEqual(env["G1_TEST_ROS"], "yes")
            self.assertEqual(env["PYTHONPATH"], "/ros/site:/agent")
            self.assertEqual(env["ROS_DOMAIN_ID"], "73")
            broken = Path(tmp) / "broken.sh"
            broken.write_text("return 7\n")
            with self.assertRaises(ValueError):
                g1_ctl.ros_environment({"ros_setup": [str(broken)], "domain": None}, base={})
            plain = g1_ctl.ros_environment({"ros_setup": [], "domain": None},
                                           base={"PATH": "/usr/bin", "ROS_LOCALHOST_ONLY": "1"})
            self.assertEqual(plain, {"PATH": "/usr/bin", "ROS_LOCALHOST_ONLY": "1"})

    def test_stale_or_diverged_odometry_is_not_ready(self):
        self.assertEqual(nav_ready.odometry_problem((.08, 1., -2.)), "")
        self.assertIn("收不到", nav_ready.odometry_problem(None))
        self.assertIn("落后 315.0 秒", nav_ready.odometry_problem((315., 1., 2.)))
        self.assertIn("发散", nav_ready.odometry_problem((.05, -5.9e5, 3.5e5)))
        self.assertIn("发散", nav_ready.odometry_problem((.05, float("nan"), 0.)))
        self.assertIn("快 2.0 秒", nav_ready.odometry_problem((-2., 1., 2.)))

    def test_navigation_programs_never_wait_for_a_stuck_network(self):
        nav = {"ros_setup": [], "domain": 73}
        profile = g1_ctl.ros_environment(nav, {})["FASTRTPS_DEFAULT_PROFILES_FILE"]
        ns = "{http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles}"
        root = ElementTree.parse(profile).getroot()
        udp = [t for t in root.iter(ns + "transport_descriptor") if t.findtext(ns + "type") == "UDPv4"]
        self.assertEqual([t.findtext(ns + "non_blocking_send") for t in udp], ["true"])
        own = {"FASTRTPS_DEFAULT_PROFILES_FILE": "/site.xml"}
        self.assertEqual(g1_ctl.ros_environment(nav, own)["FASTRTPS_DEFAULT_PROFILES_FILE"], "/site.xml")
        self.assertNotIn("FASTRTPS_DEFAULT_PROFILES_FILE",
                         g1_ctl.ros_environment(nav, {"ROS_LOCALHOST_ONLY": "1"}))

    def test_only_nav2_and_one_session_may_use_cmd_vel(self):
        check = nav_ready.velocity_problems
        self.assertEqual(check(["velocity_smoother", "behavior_server"], ["g1_agent_velocity"], True), [])
        self.assertEqual(check([], [], False), [])
        self.assertIn("速度发布者", check([], [], True)[0])
        self.assertIn("速度发布者", check(["velocity_smoother", "teleop"], [], True)[0])
        self.assertIn("g1_cmd_vel_bridge", check(["velocity_smoother"], ["g1_cmd_vel_bridge"], True)[0])
        self.assertIn("多个", check(["velocity_smoother"], ["g1_agent_velocity"] * 2, True)[0])

    def test_parse_probe(self):
        self.assertEqual(g1_ctl.parse_probe('{"ready": true, "problems": [], "running": ["Nav2"]}\n'),
                         (True, [], ["Nav2"]))
        self.assertEqual(g1_ctl.parse_probe('log line\n{"ready": false, "problems": ["缺服务"], "running": []}\n'),
                         (False, ["缺服务"], []))
        self.assertFalse(g1_ctl.parse_probe('{"ready": true, "problems": ["x"], "running": []}')[0])
        for broken in ("", "not json", "[]", '{"ready": true}', '{"ready": true, "problems": []}'):
            ready, problems, parts = g1_ctl.parse_probe(broken)
            self.assertEqual((ready, len(problems), parts), (False, 1, None))


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")  # socket paths must be short
        self.site = private_dir(Path(self.tmp.name) / "site")
        self.identity = make_db(self.site / "map.db")
        write_nav(self.site)
        places.create(self.site / "places.toml", "walk", (0.3, 0.0, 0.5))
        places.add_place(self.site / "places.toml", "会议室", 1.0, 2.0, 0.0, self.identity)

    def tearDown(self):
        self.tmp.cleanup()

    def status(self, nav, probe):
        with patch.object(g1_ctl, "STATE", Path(self.tmp.name) / "state"):
            return g1_ctl.nav_status(nav, {}, probe=probe)

    def test_status_requires_ready_stack_and_bound_places(self):
        nav = nav_config.load(self.site / "nav.toml", self.site)
        self.assertTrue(self.status(nav, lambda nav, env, timeout=5.: (True, [], [])))
        self.assertFalse(self.status(nav, lambda nav, env, timeout=5.: (False, ["缺 Nav2"], [])))
        for parts, text in (([], "没有启动"), (["FAST-LIO", "Nav2"], "还没就绪，在运行的有 FAST-LIO、Nav2"),
                            (None, "无法检查")):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.status(nav, lambda nav, env, timeout=5.: (False, ["x"], parts))
            self.assertIn(text, output.getvalue().splitlines()[0])
        data = places.read(self.site / "places.toml")
        data["map_id"] = "rtabmap:9@1.0@x"
        places.write(self.site / "places.toml", data)
        self.assertFalse(self.status(nav, lambda nav, env, timeout=5.: (True, [], [])))

    def test_empty_or_unbound_places_block_check(self):
        places.create(self.site / "empty.toml", "walk", (0.3, 0.0, 0.5))
        nav = nav_config.load(self.site / "nav.toml", self.site)
        nav["places"] = self.site / "empty.toml"
        self.assertEqual(g1_ctl.places_problems(nav), ["还没有标过地点"])
        data = places.read(nav["places"])
        data["places"]["前台"] = [1., 0., 0.]
        places.write(nav["places"], data)
        self.assertRegex(g1_ctl.places_problems(nav)[0], "没有绑定地图")
        nav["places"] = self.site / "missing.toml"
        self.assertTrue(g1_ctl.places_problems(nav))

    def test_session_rows_say_whether_it_moves_and_what_to_do(self):
        def text(info):
            return "\n".join(g1_ctl.session_rows(info))

        self.assertIn("nav up", text(None))
        self.assertIn("语音动作会话", text(dict(state={}, capabilities=[dict(capability_id="wave")])))
        fresh = text(session())
        self.assertIn("未授权", fresh)
        self.assertIn("nav arm", fresh)
        self.assertNotIn("锁存", fresh)
        taken = text(session(reason="导航授权已收回：遥控端接管过，要操作员重新授权"))
        self.assertIn("遥控端接管过", taken)
        self.assertNotIn("先处理", taken)
        self.assertIn("先处理：定位不可用或已过期", text(session(blockers=["定位不可用或已过期"])))
        ready = text(session(owned=True, latch=dict(latched=False, reason=None)))
        self.assertIn("喊它就会走", ready)
        self.assertIn("会议室", ready)
        self.assertIn("暂时不能走：等待收稳", text(session(owned=True, motion_ready=False, blockers=["等待收稳"])))
        self.assertIn("正在动", text(session(owned=True, active_actions=["a"])))
        info = session(owned=True)
        self.assertNotIn("动作", text(info))
        info["capabilities"] += [dict(capability_id="wave", title="高举挥手", available=True),
                                 dict(capability_id="clap", title="鼓掌", available=False)]
        self.assertIn("还可以喊动作：高举挥手", text(info))
        self.assertNotIn("鼓掌", text(info))
        self.assertIn("锁存（operator）", text(session(latch=dict(latched=True, reason="operator"))))


class UpDown(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")  # socket paths must be short
        self.site = private_dir(Path(self.tmp.name) / "site")
        make_db(self.site / "map.db")
        write_nav(self.site, wait=10, start=[["/bin/start-odom"], ["/bin/start-nav"]], stop=[["/bin/stop-nav"]])
        self.nav = nav_config.load(self.site / "nav.toml", self.site)
        self.state = private_dir(Path(self.tmp.name) / "state")
        self.patch = patch.object(g1_ctl, "STATE", self.state)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_up_does_nothing_when_ready_and_never_arms(self):
        calls = []
        rc = g1_ctl.stack_up(self.nav, {}, probe=lambda nav, env, timeout=5.: (True, [], []),
                           popen=lambda *a, **k: calls.append(a))
        self.assertTrue(rc)
        self.assertEqual(calls, [])

    def test_up_requires_configured_start(self):
        nav = dict(self.nav, start=[])
        with self.assertRaises(ValueError):
            g1_ctl.stack_up(nav, {}, probe=lambda nav, env, timeout=5.: (False, ["缺 Nav2"], []))

    def test_up_starts_commands_in_order_and_waits_for_ready(self):
        class Process:
            def __init__(self, pid):
                self.pid, self.code = pid, None

            def poll(self):
                return self.code

        launched = []

        def popen(command, **kwargs):
            launched.append((command, kwargs))
            return Process(1000 + len(launched))

        answers = iter([(False, ["缺 Nav2"], []), (False, ["缺 Nav2"], []), (True, [], [])])
        clock = itertools.count(0, 1)
        rc = g1_ctl.stack_up(self.nav, {"ROS_DOMAIN_ID": "73"}, probe=lambda nav, env, timeout=5.: next(answers),
                           popen=popen, sleep=lambda s: None, clock=lambda: next(clock))
        self.assertTrue(rc)
        self.assertEqual([c for c, _ in launched], self.nav["start"])
        for _, kwargs in launched:
            self.assertTrue(kwargs["start_new_session"])
            self.assertEqual(kwargs["env"], {"ROS_DOMAIN_ID": "73"})
        records = json.loads((self.state / "g1-agent/nav/started.json").read_text())
        self.assertEqual([r["pid"] for r in records], [1001, 1002])
        self.assertEqual([r["command"] for r in records], self.nav["start"])
        self.assertTrue(Path(records[0]["log"]).is_file())

    def test_up_reports_command_failure_and_timeout(self):
        class Process:
            def __init__(self, pid, code=None):
                self.pid, self.code = pid, code

            def poll(self):
                return self.code

        process = Process(2000, 3)
        with self.assertRaises(ValueError) as error:
            g1_ctl.stack_up(dict(self.nav, start=[["/bin/fail"]]), {},
                            probe=lambda nav, env, timeout=5.: (False, ["x"], []), popen=lambda *a, **k: process,
                            sleep=lambda s: None, clock=itertools.count(0, 1).__next__)
        self.assertIn("启动命令退出", str(error.exception))
        process.code = 0
        clock = itertools.count(0, 1000)
        rc = g1_ctl.stack_up(dict(self.nav, start=[["/bin/slow"]]), {},
                           probe=lambda nav, env, timeout=5.: (False, ["缺 Nav2"], []),
                           popen=lambda *a, **k: Process(2001), sleep=lambda s: None, clock=lambda: next(clock))
        self.assertFalse(rc)

    def test_up_waits_for_a_stack_that_is_already_starting(self):
        state = self.state / "g1-agent/nav"
        state.mkdir(parents=True)
        sleeper = subprocess.Popen(["sleep", "30"], start_new_session=True)
        answers = iter([(False, ["x"], []), (False, ["x"], []), (True, [], [])])
        try:
            (state / "started.json").write_text(json.dumps([recorded(sleeper.pid)]))
            self.assertTrue(g1_ctl.stack_up(
                self.nav, {}, probe=lambda nav, env, timeout=5.: next(answers),
                popen=lambda *a, **k: self.fail("must not start"), sleep=lambda s: None))
            # A second copy would publish twice, so an endless wait must not start one either.
            self.assertFalse(g1_ctl.stack_up(
                self.nav, {}, probe=lambda nav, env, timeout=5.: (False, ["x"], []),
                popen=lambda *a, **k: self.fail("must not start"), sleep=lambda s: None,
                clock=itertools.count(0, 1000).__next__))
        finally:
            sleeper.terminate()
            sleeper.wait()

    def test_up_never_adds_to_a_stack_started_by_hand(self):
        launched = []

        def up(*answers):
            launched.clear()
            answers = itertools.chain(answers, itertools.repeat(answers[-1]))
            with contextlib.redirect_stdout(io.StringIO()) as output:
                ready = g1_ctl.stack_up(
                    self.nav, {}, probe=lambda nav, env, timeout=5.: next(answers), sleep=lambda s: None,
                    popen=lambda command, **k: launched.append(command) or type(
                        "P", (), {"pid": 4242, "poll": lambda self: None})(),
                    clock=itertools.count(0, 5).__next__)
            return ready, output.getvalue()

        part, whole = (False, ["相机没有启动"], ["FAST-LIO", "RTAB-Map", "Nav2"]), (True, [], ["Nav2"])
        ready, output = up(part)
        self.assertEqual((ready, launched), (False, []))
        self.assertIn("FAST-LIO、RTAB-Map、Nav2", output)
        self.assertIn("相机没有启动", output)
        self.assertEqual((up(part, part, whole)[0], launched), (True, []))
        # Traces of a killed program expire. Only then is everything started.
        self.assertTrue(up((False, ["x"], ["Nav2"]), (False, ["x"], []), whole)[0])
        self.assertEqual(launched, self.nav["start"])
        # Unknown is not the same as gone, neither at once nor after some of it was seen.
        unknown = (False, ["导航检查无法运行"], None)
        for answers in ((unknown,), (part, unknown), (part, unknown, whole)):
            with self.assertRaisesRegex(ValueError, "无法运行"):
                up(*answers)
            self.assertEqual(launched, [])

    def test_down_says_stopped_only_when_nothing_is_left(self):
        def down(*answers):
            answers = itertools.chain(answers, itertools.repeat(answers[-1]))
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = g1_ctl.nav_down(dict(self.nav, stop=[]), {}, probe=lambda nav, env, timeout=5.: next(answers),
                                       sleep=lambda s: None, clock=itertools.count(0, 5).__next__)
            return code, output.getvalue()

        code, output = down((False, ["相机没有启动"], ["RTAB-Map"]))
        self.assertEqual(code, 1)
        self.assertIn("还有导航程序在运行：RTAB-Map", output)
        self.assertNotIn("已停止", output)
        self.assertEqual(down((False, ["x"], ["RTAB-Map"]), (False, ["x"], [])), (0, "✓ 导航栈已停止\n"))
        with self.assertRaisesRegex(ValueError, "没法确认"):
            down((False, ["导航检查无法运行"], None))

    def test_down_refuses_while_session_runs(self):
        root = self.state / "g1-agent/real"
        root.mkdir(parents=True)
        with (root / "session.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(ValueError):
                g1_ctl.nav_down(self.nav, {}, run=lambda *a, **k: self.fail("must not stop"),
                                probe=lambda nav, env, timeout=5.: (False, [], []))

    def test_down_terminates_started_groups_runs_stop_and_waits(self):
        state = self.state / "g1-agent/nav"
        state.mkdir(parents=True)
        child = subprocess.Popen(["sleep", "30"], start_new_session=True)
        (state / "started.json").write_text(json.dumps([recorded(child.pid)]))
        ran = []
        answers = iter([(True, [], []), (False, ["缺 Nav2"], [])])
        rc = g1_ctl.nav_down(self.nav, {}, run=lambda cmd, **k: ran.append(cmd) or
                             subprocess.CompletedProcess(cmd, 1, "", ""),
                             probe=lambda nav, env, timeout=5.: next(answers), sleep=lambda s: None,
                             clock=itertools.count(0, 1).__next__)
        self.assertEqual(rc, 0)
        self.assertEqual(ran, self.nav["stop"])
        self.assertIsNotNone(child.wait(timeout=5))
        self.assertFalse((state / "started.json").exists())

    def test_records_from_another_boot_or_a_reused_pid_are_never_signalled(self):
        state = private_dir(self.state / "g1-agent/nav")
        stranger = subprocess.Popen(["sleep", "30"], start_new_session=True)
        try:
            ours = recorded(stranger.pid)
            incomplete = {k: v for k, v in ours.items() if k not in ("boot", "start")}
            for record in (dict(ours, boot="before-reboot"), incomplete):
                (state / "started.json").write_text(json.dumps([record]))
                self.assertEqual(g1_ctl._started(state), [])
                g1_ctl.nav_down(dict(self.nav, stop=[]), {}, probe=lambda nav, env, timeout=5.: (False, [], []))
                self.assertIsNone(stranger.poll())
            with patch.object(g1_ctl, "_start_time", return_value="200"):
                (state / "started.json").write_text(json.dumps([dict(ours, start="100")]))
                self.assertEqual(g1_ctl._started(state), [])
        finally:
            stranger.terminate()
            stranger.wait()

    def test_broken_stop_command_still_ends_orphans_of_our_group(self):
        state = private_dir(self.state / "g1-agent/nav")
        # The launcher exits at once; its child ignores SIGTERM and keeps the process group alive.
        launcher = subprocess.Popen(
            [sys.executable, "-c", "import subprocess,sys; subprocess.Popen([sys.executable, '-c', "
             "'import signal,time; signal.signal(15, signal.SIG_IGN); print(1, flush=True); time.sleep(30)'])"],
            stdout=subprocess.PIPE, start_new_session=True)
        self.addCleanup(launcher.stdout.close)
        launcher.stdout.readline()
        launcher.wait()
        self.assertTrue(g1_ctl._alive(launcher.pid))
        (state / "started.json").write_text(json.dumps([recorded(launcher.pid)]))
        self.assertFalse(g1_ctl.stack_up(
            self.nav, {}, probe=lambda nav, env, timeout=5.: (False, ["x"], []), sleep=lambda s: None,
            popen=lambda *a, **k: self.fail("must not start"), clock=itertools.count(0, 1000).__next__))
        script = self.state / "stop.sh"
        script.write_text("#!/bin/sh\n")  # not executable
        rc = g1_ctl.nav_down(dict(self.nav, stop=[[str(script)]]), {}, sleep=lambda s: None,
                             probe=lambda nav, env, timeout=5.: (False, [], []), clock=itertools.count(0, 1).__next__)
        self.assertEqual(rc, 0)
        self.assertFalse((state / "started.json").exists())
        for _ in range(100):
            if not g1_ctl._alive(launcher.pid):
                break
            time.sleep(.02)
        self.assertFalse(g1_ctl._alive(launcher.pid))

    def test_down_leaves_a_voice_action_session_alone(self):
        # nav up starts the stack, then stops at the missing places before it replaces that session.
        voice_actions = dict(session(), capabilities=[])

        async def ask(path, name):
            return voice_actions

        with patch.object(g1_ctl, "session_busy", return_value=True), \
                patch.object(g1_ctl.os, "kill", side_effect=AssertionError("must keep running")):
            g1_ctl.session_down(ask=ask)
            # The record of a navigation session that crashed before it.
            crashed = subprocess.Popen(["true"], start_new_session=True)
            state = private_dir(self.state / "g1-agent/nav")
            (state / "session.json").write_text(json.dumps([recorded(crashed.pid)]))
            crashed.wait()
            g1_ctl.session_down(ask=ask)

    def test_down_ends_only_an_idle_background_session(self):
        root, state = private_dir(self.state / "g1-agent/real"), private_dir(self.state / "g1-agent/nav")
        holder = subprocess.Popen(
            [sys.executable, "-c", "import fcntl,sys,time; f=open(sys.argv[1],'a'); fcntl.flock(f, 2); "
             "print('held', flush=True); time.sleep(30)", str(root / "session.lock")],
            stdout=subprocess.PIPE, start_new_session=True)
        try:
            holder.stdout.readline()
            (state / "session.json").write_text(json.dumps([recorded(holder.pid)]))

            async def moving(path, name):
                return session(owned=True, active_actions=["trip"])

            async def idle(path, name):
                return session(owned=True)

            with self.assertRaisesRegex(ValueError, "正在动"):
                g1_ctl.session_down(ask=moving)
            self.assertIsNone(holder.poll())
            g1_ctl.session_down(ask=idle)
            self.assertEqual(holder.wait(timeout=5), -signal.SIGTERM)
            self.assertFalse((state / "session.json").exists())
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()

    def test_down_fails_when_stack_stays_ready(self):
        clock = itertools.count(0, 1000)
        rc = g1_ctl.nav_down(dict(self.nav, stop=[]), {}, run=lambda *a, **k: None,
                             probe=lambda nav, env, timeout=5.: (True, ["x"], []), sleep=lambda s: None,
                             clock=lambda: next(clock))
        self.assertEqual(rc, 1)


class Listen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")  # socket paths must be short
        self.site = private_dir(Path(self.tmp.name) / "site")
        current = self.site / "current"
        current.mkdir()
        (current / "robot.toml").write_text(
            '[planner.model]\nbase_url = "https://api.deepseek.com"\nmodel = "deepseek-flash"\n'
            'context_window = 32768\napi_key_env = "LLM_API_KEY"\n'
            '[planner.model.extra.planning]\nthinking = {type = "disabled"}\n')
        secrets = self.site / "secrets.env"
        secrets.write_text("LLM_API_KEY=sk-test\n")
        os.chmod(secrets, 0o600)
        (self.site / "connection.json").write_text(
            json.dumps({"endpoint": "ws://hmi", "navigation_token": "t", "v": 1}))
        make_db(self.site / "map.db")
        write_nav(self.site, stop_source="remote")
        places.create(self.site / "places.toml", "walk", (0.3, 0.0, 0.5))
        places.add_place(self.site / "places.toml", "会议室", 1.0, 2.0, 0.0,
                         MAP_ID)
        self.state = private_dir(Path(self.tmp.name) / "state")
        self.patch = patch.object(g1_ctl, "STATE", self.state)
        self.patch.start()
        self.nav = nav_config.load(self.site / "nav.toml", self.site)

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_session_validates_connection_and_secret(self):
        (self.site / "connection.json").write_text(json.dumps({"endpoint": "ws://hmi"}))
        with self.assertRaises(ValueError):
            g1_ctl.session_command(self.nav, self.site, {})
        (self.site / "connection.json").write_text(json.dumps({"endpoint": "ws://hmi", "navigation_token": "t"}))
        (self.site / "secrets.env").write_text("")
        with self.assertRaises(ValueError):
            g1_ctl.session_command(self.nav, self.site, {})
        (self.site / "secrets.env").unlink()
        with self.assertRaisesRegex(OSError, "g1-agent secret"):
            g1_ctl.session_command(self.nav, self.site, {})
        # Another service may need no key, or take it from the environment. The file goes first when it has one.
        (self.site / "current/robot.toml").write_text(
            '[planner.model]\nbase_url = "http://10.0.0.2/v1"\nmodel = "m"\napi_key_env = "OTHER_KEY"\n')
        env = {"OTHER_KEY": "from-the-environment"}
        self.assertEqual(g1_ctl.session_command(self.nav, self.site, {})[1], {})
        self.assertEqual(g1_ctl.session_command(self.nav, self.site, env)[1], env)
        (self.site / "secrets.env").write_text("OTHER_KEY=from-the-file\n")
        (self.site / "secrets.env").chmod(0o600)
        self.assertEqual(g1_ctl.session_command(self.nav, self.site, env)[1], {"OTHER_KEY": "from-the-file"})
        (self.site / "current/robot.toml").write_text("[planner]\n")
        with self.assertRaisesRegex(ValueError, "没有启用大模型"):
            g1_ctl.session_command(self.nav, self.site, {})

    def test_session_uses_the_site_connection_and_disabled_actions(self):
        command = g1_ctl.session_command(self.nav, self.site, {})[0]
        self.assertEqual(command[command.index("--connection") + 1], str(self.site / "connection.json"))
        self.assertNotIn("--body", command)
        (self.site / "current/body.json").write_text("{}")
        command = g1_ctl.session_command(self.nav, self.site, {})[0]
        self.assertEqual(command[command.index("--body") + 1], str(self.site / "current/body.json"))
        (self.site / "connection.json").unlink()
        with self.assertRaisesRegex(ValueError, "不可读"):
            g1_ctl.session_command(self.nav, self.site, {})

    def test_status_dispatch_uses_site_config(self):
        calls = []
        with patch.object(g1_ctl, "nav_probe", side_effect=lambda nav, env, timeout=5.: calls.append(nav) or
                          (True, [], [])):
            self.assertEqual(g1_ctl.main(["nav", "--site", str(self.site), "status"]), 0)
        self.assertEqual(calls[0]["database"], self.site / "map.db")
        with patch.object(g1_ctl, "nav_probe", return_value=(False, ["缺 Nav2"], [])):
            self.assertEqual(g1_ctl.main(["nav", "--site", str(self.site), "status"]), 1)

    def own(self, reply):
        """The reply of a session that was started for this site."""
        return dict(reply, places_file=str(self.nav["places"].resolve()), endpoint="ws://hmi")

    def serve(self, path):
        """Listen like VoiceKit until the test ends."""
        path.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(path))
        server.listen()
        return server

    def up(self, *, unit="active", voice=True, replies=(), busy=False, exit_code=None, probe=(True, [], [])):
        """Run nav up against fakes. Returns its exit code and everything it started or asked."""
        log = dict(run=[], popen=[], asked=[])
        sock = self.state / "v.sock"
        if voice and not sock.exists():
            self.serve(sock)
        nav = dict(self.nav, voice_socket=sock)
        answers = iter(replies)

        async def ask(path, name):
            log["asked"].append(name)
            return self.own(next(answers))

        def popen(command, **kwargs):
            log["popen"].append(command)
            return type("P", (), {"pid": 4242, "poll": lambda self: exit_code})()

        with patch.object(g1_ctl, "unit_state", return_value=unit), \
             patch.object(g1_ctl, "lingering", return_value=True), \
             patch.object(g1_ctl, "session_busy", side_effect=lambda root: busy):
            code = g1_ctl.nav_up(self.site, nav, {}, probe=lambda nav, env, timeout=5.: probe,
                                 run=lambda cmd, **k: log["run"].append(cmd), popen=popen, ask=ask,
                                 sleep=lambda s: None, clock=itertools.count(0, 1).__next__)
        return code, log

    def test_up_switches_from_voice_actions_and_never_arms(self):
        starting = session(blockers=["等待 ROS 2"])
        code, log = self.up(replies=[starting, session()])
        self.assertEqual(code, 0)
        # Older units stop VoiceKit along with the agent, so it is started again even with a socket left.
        self.assertEqual([cmd[2:] for cmd in log["run"]],
                         [["stop", "g1-agent.service"], ["start", "g1-agent-voice.service"]])
        self.assertEqual(len(log["popen"]), 1)
        self.assertIn("--listen", log["popen"][0])
        self.assertNotIn("--arm-navigation", log["popen"][0])
        self.assertEqual(set(log["asked"]), {"status"})
        self.assertEqual(json.loads((self.state / "g1-agent/nav/session.json").read_text())[0]["pid"], 4242)
        # A service that waits for its restart would take the lock back later.
        self.assertIn(["systemctl", "--user", "stop", "g1-agent.service"],
                      self.up(unit="activating", replies=[session()])[1]["run"])

    def test_voice_is_ready_once_it_answers(self):
        sock = self.state / "v.sock"
        self.serve(sock).close()  # killed: the file stays until the next one has loaded its models
        self.assertTrue(sock.is_socket())
        nav, started, waits = dict(self.nav, voice_socket=sock), [], []

        def sleep(_):
            waits.append(sock.is_socket())
            if len(waits) == 3:
                self.serve(sock)

        def up(**options):
            g1_ctl.voice_up(nav, run=lambda command, **_: started.append(command), clock=itertools.count().__next__,
                            **options)

        with contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(ValueError, "60 秒内没有就绪"):
                up(sleep=lambda _: None)
            self.assertNotIn("已就绪", output.getvalue())
            up(sleep=sleep)
            self.assertEqual((waits, output.getvalue()), ([True] * 3, "✓ 语音已就绪\n"))
            up(sleep=sleep)
        self.assertEqual(started, [["systemctl", "--user", "start", "g1-agent-voice.service"]] * 2)

    def test_status_tells_a_silent_voice_socket_from_a_running_one(self):
        sock = self.state / "v.sock"
        nav = dict(self.nav, voice_socket=sock)

        def row():
            with contextlib.redirect_stdout(io.StringIO()) as output:
                g1_ctl.nav_status(nav, {}, probe=lambda nav, env: (True, [], []))
            return next(line for line in output.getvalue().splitlines() if "语音：" in line)

        self.assertIn("- 语音：没有运行", row())
        server = self.serve(sock)
        self.assertIn("✓ 语音：已就绪", row())
        server.close()
        self.assertIn("- 语音：没有响应", row())

    def test_down_brings_back_only_the_voice_actions_that_navigation_stopped(self):
        nav, start = dict(self.nav, stop=[]), ["systemctl", "--user", "start", "g1-agent.service"]

        def down(run, ready=False):
            return g1_ctl.nav_down(nav, {}, run=run, probe=lambda nav, env, timeout=5.: (ready, ["x"], []),
                                   sleep=lambda s: None, clock=itertools.count(0, 1).__next__)

        def broken(cmd, **k):
            raise subprocess.CalledProcessError(1, cmd)

        self.up(unit="inactive", replies=[session()])
        self.assertEqual(down(lambda *a, **k: self.fail("was not running before")), 0)
        self.up(replies=[session()])
        self.up(unit="inactive", replies=[session()])  # a second nav up must not forget it

        def never(*args, **kwargs):
            self.fail("navigation is still running")

        self.assertEqual(down(never, ready=True), 1)
        self.assertEqual(down(broken), 1)
        ran = []
        self.assertEqual(down(lambda cmd, **k: ran.append(cmd)), 0)
        self.assertEqual(down(lambda cmd, **k: ran.append(cmd)), 0)
        self.assertEqual(ran, [start])

    def test_up_keeps_a_running_navigation_session(self):
        code, log = self.up(busy=True, replies=[session(owned=True)] * 4)
        self.assertEqual((code, log["run"], log["popen"]), (0, [], []))

    def test_up_makes_a_running_session_forget_the_last_place(self):
        for name in list(places.read(self.site / "places.toml")["places"]):
            places.remove_place(self.site / "places.toml", name)
        old, empty = session(owned=True), session(owned=True, places=())
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code, log = self.up(busy=True, replies=[old, old, empty, empty])
        self.assertEqual((code, log["run"], log["popen"]), (1, [], []))
        self.assertIn("reload_places", log["asked"])
        self.assertIn("现在没有能去的地点", output.getvalue())
        self.assertIn("还没有标过地点", output.getvalue())

    def test_up_stops_before_the_session_without_places_or_stack(self):
        (self.site / "places.toml").unlink()
        places.create(self.site / "places.toml", "walk", (0.3, 0.0, 0.5))
        code, log = self.up(voice=False)
        self.assertEqual((code, log["run"], log["popen"]), (1, [], []))
        with self.assertRaises(ValueError):
            self.up(voice=False, probe=(False, ["缺 Nav2"], []))

    def test_up_checks_the_whole_place_file_before_it_stops_voice_actions(self):
        path = self.site / "places.toml"
        text = path.read_text()
        many = text + "".join(f"P{i} = [1.0, 2.0, 0.0]\n" for i in range(100))
        for bad, why in (("velocity_ttl_s = 0.04\n" + text, "velocity_ttl_s"), (many, "最多 100 个地点")):
            path.write_text(bad)
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code, log = self.up(voice=False)
            self.assertEqual((code, log["run"], log["popen"]), (1, [], []))
            self.assertIn(why, output.getvalue())

    def test_only_one_terminal_starts_or_stops_the_stack(self):
        def nav(name):
            return g1_ctl.main(["nav", "--site", str(self.site), name])

        with patch.object(g1_ctl, "nav_up", side_effect=lambda *args: nav("down")), \
             patch.object(g1_ctl, "nav_down", return_value=0) as down:
            with self.assertRaisesRegex(ValueError, "另一个终端"):
                nav("up")
            down.assert_not_called()
            self.assertEqual(nav("down"), 0)  # free again, although nav up failed

    def test_up_reports_a_session_that_exits(self):
        log = private_dir(self.state / "g1-agent/nav/logs") / "session.log"
        log.write_text("Traceback\nG1 Agent 已退出 · 请检查 G1 及仿真或实机环境\n")
        with self.assertRaisesRegex(ValueError, "实机环境"):
            self.up(unit="inactive", exit_code=1)

    def test_place_add_measures_with_the_site_environment_and_updates_the_session(self):
        measured, asked = [], []

        def measure(env, options):
            measured.append(env["ROS_DOMAIN_ID"])
            return 3., 4., 0., MAP_ID

        async def ask(path, name="status"):
            asked.append(name)
            return self.own(session(places=tuple(places.read(self.site / "places.toml")["places"])))

        async def refuse(path, name="status"):
            if name == "reload_places":
                raise g1_ctl.Rejected("机器人正在前往地点")
            return self.own(session())

        def place(*args):
            return g1_ctl.main(["place", "--site", str(self.site), *args])

        with patch.object(g1_ctl, "measure_place", side_effect=measure), patch.object(g1_ctl, "_command", ask):
            self.assertEqual(place("add", "前台"), 0)
            self.assertEqual((measured, asked), (["73"], ["status", "reload_places"]))
            with self.assertRaisesRegex(ValueError, "--replace"):
                place("add", "前台")
            self.assertEqual(place("add", "前台", "--replace"), 0)
            self.assertEqual(place("rm", "会议室"), 0)
            self.assertEqual(asked[-1], "reload_places")
            self.assertEqual(list(places.read(self.site / "places.toml")["places"]), ["前台"])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(place("rm", "前台"), 0)
            self.assertIn("现在没有能去的地点", output.getvalue())
            self.assertEqual(place("add", "前台"), 0)
            # The file changed but the session did not take it, so this is no success.
            with patch.object(g1_ctl, "_command", refuse), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(place("add", "后台"), 1)
                self.assertEqual(place("rm", "后台"), 1)
            self.assertIn("仍会去（机器人正在前往地点）", output.getvalue())
            # Another file is not what the session uses, so leave the session alone.
            asked.clear()
            other = self.site / "other.toml"
            other.write_text((self.site / "places.toml").read_text())
            g1_ctl.main(["place", "--site", str(self.site), "--file", str(other), "rm", "前台"])
            self.assertEqual(asked, [])

    def test_a_session_of_another_site_is_neither_updated_nor_armed(self):
        # Every site reaches the same session, and this one may have changed since the session was started.
        asked, changed = [], {}

        async def ask(path, name="status"):
            asked.append(name)
            return {**self.own(session()), **changed}

        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                try:
                    code = g1_ctl.main([args[0], "--site", str(self.site), *args[1:]])
                except ValueError as error:
                    return str(error)
            return code, output.getvalue()

        with patch.object(g1_ctl, "_command", ask), patch.object(g1_ctl, "session_busy", return_value=True), \
             patch.object(g1_ctl, "nav_probe", return_value=(True, [], [])), \
             patch.object(g1_ctl, "measure_place", return_value=(9., 0., 0., MAP_ID)):
            for changed, why in ((dict(places_file="/other/places.toml"), "另一份地点文件（/other/places.toml）"),
                                 (dict(endpoint="ws://other"), "另一块运控板（ws://other）"),
                                 (dict(endpoint=None), "没有说明"), (dict(places_file=None), "没有说明")):
                for args in (("place", "add", "会议室", "--replace"), ("nav", "up"), ("nav", "status")):
                    code, output = run(*args)
                    self.assertEqual(code, 1, args)
                    self.assertIn(why, output)
                self.assertIn(why, run("nav", "arm"))
            self.assertEqual(set(asked), {"status"})
            changed = {}
            self.assertEqual(run("place", "add", "会议室", "--replace")[0], 0)
            self.assertEqual([run("nav", name)[0] for name in ("up", "status", "arm")], [0, 0, 0])
            self.assertEqual([name for name in asked if name != "status"],
                             ["reload_places", "reload_places", "reload_places", "arm_navigation"])
            # A mistyped site must not authorize whatever runs, but withdrawing always works.
            asked.clear()
            (self.site / "nav.toml").unlink()
            for site in (self.site, self.site / "typo"):
                with self.assertRaises(ValueError):
                    g1_ctl.main(["nav", "--site", str(site), "arm"])
            self.assertEqual(asked, [])
            self.assertEqual(g1_ctl.main(["nav", "--site", str(self.site / "typo"), "disarm"]), 0)

    def test_place_measurement_reports_a_missing_ros_environment(self):
        with self.assertRaisesRegex(ValueError, "ros_setup"):
            g1_ctl.measure_place(dict(os.environ, PYTHONPATH=""), dict(timeout=1.))

    def test_arm_is_the_only_command_that_authorizes(self):
        asked = []

        def ask(*replies):
            answers = iter(replies)

            async def reply(path, name):
                asked.append(name)
                return self.own(next(answers))
            return reply

        self.assertEqual(g1_ctl.nav_arm(self.nav, ask=ask(session(), session(), session(owned=True))), 0)
        self.assertEqual(asked, ["status", "reload_places", "arm_navigation"])
        asked.clear()
        self.assertEqual(g1_ctl.nav_arm(self.nav, ask=ask(session(owned=True))), 0)
        self.assertEqual(asked, ["status"])
        with self.assertRaisesRegex(ValueError, "nav up"):
            g1_ctl.nav_arm(self.nav, ask=ask(dict(state={}, capabilities=[])))

        async def ending(path, name):
            if name != "status":
                raise ConnectionRefusedError
            return self.own(session())

        with self.assertRaisesRegex(ValueError, "nav up"):
            g1_ctl.nav_arm(self.nav, ask=ending)
        self.assertTrue(g1_ctl.refresh_places(self.nav["places"], self.nav, ask=ending))
        self.assertIsNone(g1_ctl.session_info())
        asked.clear()
        self.assertEqual(g1_ctl.nav_disarm(ask=ask(session())), 0)
        self.assertEqual(asked, ["disarm"])

    def test_arm_authorizes_only_the_map_and_places_of_now(self):
        asked, refusal = [], None

        async def ask(path, name):
            asked.append(name)
            if name == "reload_places" and refusal:
                raise g1_ctl.Rejected(refusal)
            return self.own(session(owned=name == "arm_navigation"))

        def refused(why, *commands):
            asked.clear()
            with self.assertRaisesRegex((ValueError, g1_ctl.Rejected), why):
                g1_ctl.nav_arm(nav_config.load(self.site / "nav.toml", self.site), ask=ask)
            self.assertEqual(asked, ["status", *commands])

        path = self.site / "places.toml"
        marked = places.read(path)
        # Another map, and what setup leaves of the places then.
        make_db(self.site / "other.db", MAP_ID.replace(":1@", ":7@"))
        write_nav(self.site, stop_source="remote", database=str(self.site / "other.db"))
        refused("地图与 nav.toml 指定的数据库不同")
        places.write(path, {**marked, "map_id": "", "places": {}})
        refused("还没有标过地点.*place add")
        places.write(path, marked)
        write_nav(self.site, stop_source="remote")
        refusal = "地图、策略或限速也改了"  # the session compares them with what it runs on
        refused(refusal, "reload_places")
        refusal = None
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(g1_ctl.nav_arm(self.nav, ask=ask), 0)

    def test_wrapper_reads_site_environment_once(self):
        fake = Path(self.tmp.name) / "python"
        fake.write_text('#!/bin/sh\n[ "$1" = -c ] && exit 0\necho "$PYTHONPATH|$2|$3"\n')
        fake.chmod(0o700)
        (self.site / "env").write_text(f"G1_AGENT_PYTHON={fake}\nPYTHONPATH=/agent${{PYTHONPATH:+:$PYTHONPATH}}\n")
        env = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "G1_AGENT_SITE": str(self.site)}
        wrapper = ROOT.parent.parent / "scripts/g1-agent"
        result = subprocess.run([str(wrapper), "nav", "status"], env=env, capture_output=True, text=True)
        self.assertEqual((result.stdout.strip(), result.returncode), ("/agent|nav|status", 0), result.stderr)
        # An explicit interpreter still wins over the site file.
        result = subprocess.run([str(wrapper), "nav"], env=dict(env, G1_AGENT_PYTHON="/bin/false"),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)

    def test_wrapper_stops_the_session_when_omni_agent_is_broken(self):
        broken = private_dir(Path(self.tmp.name) / "broken/omni_agent")
        (broken / "__init__.py").write_text('raise ImportError("broken")\n')
        wrapper = ROOT.parent.parent / "scripts/g1-agent"
        greeting = dict(type="hello", data=dict(contract="body/1"))
        stopped = dict(type="reply", id="stop", ok=True, data=dict(latched=True, persisted=True, stopped=True))
        with tempfile.TemporaryDirectory(dir="/tmp") as state:  # socket paths are short
            run = private_dir(Path(state) / "g1-agent/real/run/omni-agent")
            private_dir(Path(state) / "g1-agent/real")
            env = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "XDG_STATE_HOME": state,
                   "G1_AGENT_SITE": str(self.site), "G1_AGENT_PYTHON": sys.executable,
                   "PYTHONPATH": str(broken.parent)}

            def call(*command, name, replies):
                got = []

                def serve():
                    peer, _ = server.accept()
                    with peer, peer.makefile("rwb") as stream:
                        for before, reply in replies:
                            if before:
                                got.append(stream.readline())
                            stream.write((json.dumps(reply) + "\n").encode())
                            stream.flush()

                with socket.socket(socket.AF_UNIX) as server:
                    server.bind(str(run / name))
                    server.listen()
                    server.settimeout(20)
                    thread = threading.Thread(target=serve, daemon=True)
                    thread.start()
                    result = subprocess.run([str(wrapper), *command], env=env, capture_output=True, text=True)
                    if result.returncode == 0:
                        thread.join(5)
                (run / name).unlink()
                self.assertEqual(result.returncode, 0, result.stderr)
                return got

            request, = call("stop", name="body.sock", replies=[(False, greeting), (True, stopped)])
            self.assertEqual(json.loads(request)["name"], "stop")
            for command in (["disarm"], ["nav", "disarm"], ["nav", "--site", str(self.site), "disarm"]):
                with self.subTest(command=command):
                    self.assertEqual(call(*command, name="operator.sock", replies=[(True, {})]), [b"disarm\n"])
            result = subprocess.run([str(wrapper), "nav", "up"], env=env, capture_output=True, text=True)
            self.assertIn("请先执行 g1-agent setup", result.stderr)


if __name__ == "__main__":
    unittest.main()
