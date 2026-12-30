# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Offline checks for g1-agent setup: answers in, site files out. No network, services or robot."""

import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

import g1_setup
import g1_site
from g1_runtime import nav_config, places
from g1_runtime.compat import tomllib
from g1_runtime.operator import Rejected
from g1_runtime.prompts import Back
from omni_agent.config import read_env
from test_g1_nav import make_db, session

ROOT = Path(__file__).resolve().parent.parent
REMOTE = dict(v=1, endpoint="ws://127.0.0.1:8766", token="t", voice_token="v", navigation_token="n")
SPV = "usb-Space_touch_Team._SPV_Composite_Device_00000000000000-03"
DEEPSEEK_KEY = g1_setup.key_name("https://api.deepseek.com")


class Setup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.site = self.root / "site"
        self.site.mkdir(mode=0o700)
        self.output = io.StringIO()
        # The machine running the tests may have a map of its own.
        home = patch.dict(os.environ, {"HOME": str(self.root), "XDG_CONFIG_HOME": ""})
        home.start()
        self.addCleanup(home.stop)
        redirect = contextlib.redirect_stdout(self.output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def answer(self, *answers):
        """Script the questions: part of a label for a list, the typed line for a text, or Back for Esc."""
        self.waiting, self.asked = list(answers), []

        def select(title, rows, index=0, hint=""):
            self.asked.append((title, rows))
            wanted = self.waiting.pop(0)
            if wanted is Back:
                raise Back
            matches = [number for number, (label, _) in enumerate(rows) if wanted in label]
            self.assertEqual(len(matches), 1, (wanted, title, rows))
            return matches[0]

        def text(question, default="", secret=False):
            self.asked.append((question, default))
            wanted = self.waiting.pop(0)
            if wanted is Back:
                raise Back
            return wanted or default

        for name, fake in (("select", select), ("text", text)):
            patcher = patch.object(g1_setup, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def page(self, **changes):
        """A page whose network, services and navigation software are replaced."""
        ros = self.root / "ros/humble"
        ros.mkdir(parents=True, exist_ok=True)
        (ros / "setup.bash").touch()
        fakes = dict(ROS=ros.parent, greet=AsyncMock(), try_model=Mock(return_value=""),
                     find_boards=lambda: ["10.1.2.3"],
                     read_connection=Mock(return_value=(json.dumps(REMOTE), "")), sound_card=lambda: (SPV, "0"),
                     navigation_problems=lambda _: [], install_services=Mock(), wait_voice=Mock())
        for name, fake in {**fakes, **changes}.items():
            patcher = patch.object(g1_setup, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.command = Mock(return_value=subprocess.CompletedProcess([], 0))
        for patcher in (patch("g1_ctl.lingering", return_value=False), patch("g1_ctl.session_info", return_value=None),
                        patch.object(g1_setup.subprocess, "run", self.command)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return g1_setup.Setup(self.site, self.root)

    def files(self):
        return {str(path.relative_to(self.site)): path.read_bytes() for path in self.site.rglob("*") if path.is_file()}

    def row(self, page, name):
        return next(row for label, row, _ in page.settings() if label == name)

    def maps(self, *names):
        folder = self.root / ".ros"
        folder.mkdir(exist_ok=True)
        for name in names:
            make_db(folder / name)
        return [folder / name for name in names]

    def installed(self):
        """Mark the site as set up before, so that the page opens without the guide."""
        wants = self.root / ".config/systemd/user/default.target.wants"
        wants.mkdir(parents=True)
        (wants / "g1-agent.service").symlink_to(self.site / "g1-agent.service")

    def test_first_run_asks_for_everything_and_writes_only_when_saved(self):
        self.maps("office.db")
        page = self.page(read_connection=Mock(side_effect=[("", g1_setup.DENIED), (json.dumps(REMOTE), "")]))
        self.assertTrue(page.first)
        self.answer("10.1.2.3", "robot", "secret", "DeepSeek", "sk-1", "office.db")
        page.check()
        page.guide()
        self.assertEqual(self.waiting, [])
        self.assertEqual(self.files(), {})
        self.assertEqual([call.args for call in g1_setup.read_connection.call_args_list],
                         [("10.1.2.3", "robot"), ("10.1.2.3", "robot", "secret")])
        self.assertEqual([row.mark for _, row, _ in page.settings()], ["✓"] * 5 + [" "] * 2)
        # Refusing the safety question returns to the page.
        self.answer("保存并启动", "还没有试过", "保存并启动", "能停下")
        self.assertEqual(page.run(), 0)
        connection = self.site / "connection.json"
        self.assertEqual(json.loads(connection.read_text()), dict(REMOTE, endpoint="ws://10.1.2.3:8766"))
        self.assertEqual(connection.stat().st_mode & 0o777, 0o600)
        self.assertEqual(read_env(self.site / "secrets.env"), {DEEPSEEK_KEY: "sk-1"})
        self.assertEqual(nav_config.load(self.site / "nav.toml", self.site)["database"], self.root / ".ros/office.db")
        self.assertEqual(json.loads((self.site / "draft/voicekit.json").read_text())["audio"]["speech_channel"], 2)
        self.assertEqual((self.root / ".local/bin/g1-agent").readlink(), self.root / "bin/g1-agent")
        self.assertEqual(self.command.call_args.args[0], ["loginctl", "enable-linger"])
        g1_setup.wait_voice.assert_called_once()
        for hidden in ("sk-1", "secret"):
            self.assertNotIn(hidden, self.output.getvalue())

    def test_everything_can_be_left_out(self):
        page = self.page(find_boards=lambda: [], sound_card=lambda: None)
        self.answer(Back, Back, Back, "保存并启动", "能停下", "退出")
        page.check()
        page.guide()
        # Without a board nothing works, so the page stays open and says why.
        self.assertEqual(page.run(), 1)
        for word in ("运控板 还没有连接", "没有找到 USB 声卡"):
            self.assertIn(word, self.asked[-1][1][-2][1])
        g1_setup.wait_voice.assert_not_called()
        # With a board and a sound card the voice works, and the rest is explained.
        page.board_row = g1_setup.Row("✓", "10.1.2.3，已连接")
        with patch.object(g1_setup, "sound_card", lambda: (SPV, "0")):
            self.answer("保存并启动")
            self.assertEqual(page.run(), 1)
        for word in ("语音动作可以用了", g1_setup.NO_MAP, g1_setup.NO_MODEL):
            self.assertIn(word, self.output.getvalue())

    def saved(self):
        """A site that was set up before."""
        self.test_first_run_asks_for_everything_and_writes_only_when_saved()
        self.installed()

    def test_another_run_opens_the_page_and_leaving_changes_nothing(self):
        self.saved()
        before = self.files()
        page = self.page()
        self.assertFalse(page.first)
        page.check()
        self.assertIn("✓ 10.1.2.3，已连接", "{0.mark} {0.text}".format(self.row(page, "运控板")))
        self.answer(Back)
        self.assertEqual(page.run(), 1)
        self.answer("大模型", "不用大模型", "开机自动运行", "退出，不保存", "回去继续", Back, "不保存，退出")
        self.assertEqual(page.run(), 1)
        self.assertEqual(self.waiting, [])
        self.assertEqual(self.files(), before)
        # Saving again keeps every answer.
        page = self.page()
        page.check()
        self.answer("保存并启动")
        self.assertEqual(page.run(), 0)
        self.assertEqual(self.files(), before)

    def test_failed_start_returns_to_the_page(self):
        self.saved()
        page = self.page(wait_voice=Mock(side_effect=[ValueError("VoiceKit 未运行"), None]),
                         install_services=Mock(side_effect=[subprocess.CalledProcessError(1, ["voicekitd", "--check"]),
                                                            None, None]))
        self.answer("保存并启动", "保存并启动", "保存并启动")
        self.assertEqual(page.run(), 0)
        details = [rows[-2] for _, rows in self.asked]
        self.assertEqual(details[0], ("保存并启动", ""))
        self.assertIn("voicekitd --check", details[1][1])
        self.assertEqual(details[2], ("保存并启动   ✗ 上次没有成功", "VoiceKit 未运行"))

    def test_saving_again_does_not_repeat_what_was_written(self):
        self.saved()
        lab, = self.maps("lab.db")
        points = self.site / "places.toml"
        places.add_place(points, "会议室", 1., 2., 0., "rtabmap:1@1.0@2026-01-01 00:00:00")
        marked = points.read_text()
        page = self.page(wait_voice=Mock(side_effect=[ValueError("未运行"), None]))
        page.check()
        self.answer("导航地图", "lab.db", "重新标地点", "保存并启动", "保存并启动")
        self.assertEqual(page.run(), 0)
        self.assertEqual((self.site / "places.toml.bak").read_text(), marked)
        self.assertIn("office.db", (self.site / "nav.toml.bak").read_text())
        self.assertEqual(nav_config.load(self.site / "nav.toml", self.site)["database"], lab)

    def test_nothing_is_saved_while_the_robot_is_in_use(self):
        self.saved()
        self.maps("lab.db")
        page = self.page()
        page.check()
        before = self.files()
        moving = dict(state=dict(active_actions=["wave"]), capabilities=[])
        for use, why in ((dict(return_value=session()), "nav down"), (dict(return_value=moving), "nav down"),
                         (dict(side_effect=Rejected("可能正在退出")), "可能正在退出")):
            # The page was opened first, and nav up was executed in another terminal.
            self.answer(*(["导航地图", "lab.db"] if page.map.name != "lab.db" else []), "保存并启动", Back, "不保存")
            with patch("g1_ctl.session_info", **use):
                self.assertEqual(page.run(), 1)
            self.assertIn(why, page.failure)
            self.assertEqual(self.files(), before)
        self.answer("保存并启动")
        self.assertEqual(page.run(), 0)
        self.assertNotEqual(self.files(), before)

    def test_connection_for_voice_only_is_accepted(self):
        path = self.site / "connection.json"
        path.write_text(json.dumps({"endpoint": "ws://10.1.2.3:8766", "voice_token": "v"}))
        page = self.page()
        page.check()
        self.assertEqual(self.row(page, "运控板").mark, "!")
        g1_setup.greet.assert_awaited_with(path, False)

    def test_board_questions_go_back_one_step(self):
        page = self.page(find_boards=lambda: ["10.1.2.3", "127.0.0.1"], read_connection=Mock(side_effect=[
            ("", "连不上 10.9.9.9"), ("", ""), (json.dumps(dict(REMOTE, voice_token="")), ""),
            (json.dumps(REMOTE), "")]))
        self.answer("输入别的地址", Back, "输入别的地址", "10.9.9.9", "robot", "10.1.2.3", Back,
                    "10.1.2.3", "", "10.1.2.3", "", "本机")
        page.edit_board()
        self.assertEqual(self.waiting, [])
        self.assertEqual(page.credentials["endpoint"], "ws://127.0.0.1:8766")
        for word in ("连不上 10.9.9.9", "内容不完整", "缺少 voice_token"):
            self.assertIn(word, self.output.getvalue())
        self.assertEqual(self.files(), {})

    def test_saved_board_needs_no_password_while_it_answers(self):
        self.saved()
        offline = AsyncMock(side_effect=ConnectionRefusedError("down"))
        page = self.page(greet=offline, find_boards=lambda: [])
        page.check()
        self.assertEqual(self.row(page, "运控板").mark, "✗")
        offline.side_effect = None
        self.answer("10.1.2.3", "")
        page.edit_board()
        self.assertEqual(self.row(page, "运控板").mark, "✓")
        g1_setup.read_connection.assert_not_called()
        offline.side_effect = Rejected("hello: unauthorized")
        page.check()
        self.assertIn("凭据不能用", self.row(page, "运控板").text)

    def test_login_uses_the_password_once_and_explains_failures(self):
        reply = subprocess.CompletedProcess([], 0, stdout="{}", stderr="")
        with patch.object(g1_setup.subprocess, "run", return_value=reply) as run:
            self.assertEqual(g1_setup.read_connection("x", "robot"), ("{}", ""))
            self.assertIn("BatchMode=yes", run.call_args.args[0])
            self.assertEqual(g1_setup.read_connection("x", "robot", "pass word"), ("{}", ""))
            self.assertNotIn("pass word", " ".join(run.call_args.args[0]))
            self.assertEqual(run.call_args.kwargs["env"]["G1_SETUP_PASSWORD"], "pass word")
        self.assertNotIn("G1_SETUP_PASSWORD", os.environ)
        for code, stderr, text in ((255, "Permission denied (publickey,password).", "密码不对"),
                                   (255, "Permission denied (publickey).", "公钥"),
                                   (1, "cat: no file", "启动一次 G1 服务"),
                                   (255, "Host key verification failed.", "ssh-keygen -R x"),
                                   (255, "ssh: connect to host x port 22: No route to host", "No route to host")):
            with patch.object(g1_setup.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], code, stdout="", stderr=stderr)):
                self.assertIn(text, g1_setup.read_connection("x", "robot")[1])

    def test_agent_is_reinstalled_only_after_a_new_build(self):
        wheels = self.root / "share/omni-agent/wheels"
        with self.assertRaisesRegex(ValueError, "omni_agent && mm"):
            g1_setup.prepare_python(self.site, self.root)
        wheels.mkdir(parents=True)
        wheel = wheels / "spacemit_omni_agent-0.1.0-py3-none-any.whl"
        wheel.write_text("first")
        (self.site / "env").write_text("PYTHONPATH=/old\nEXTRA=1\nG1_AGENT_PYTHON=/usr/bin/python3\n")
        calls = []

        def run(command, **_):
            calls.append([str(part) for part in command])
            if "venv" in calls[-1]:
                (self.site / "venv/bin").mkdir(parents=True, exist_ok=True)
                (self.site / "venv/bin/python").touch()
            return subprocess.CompletedProcess(command, 0)

        with patch.object(g1_setup.subprocess, "run", run):
            python = g1_setup.prepare_python(self.site, self.root)
            self.assertEqual(len(calls), 3)
            self.assertIn("--system-site-packages", calls[0])
            self.assertIn("--force-reinstall", calls[1])
            g1_setup.prepare_python(self.site, self.root)
            self.assertEqual(len(calls), 3)
            wheel.write_text("second")
            g1_setup.prepare_python(self.site, self.root)
            self.assertEqual(len(calls), 6)
            wheel.write_text("third")
            with patch.object(g1_setup.subprocess, "run", lambda command, **_: subprocess.CompletedProcess(
                    command, int("pip" in command))), self.assertRaisesRegex(ValueError, "检查网络"):
                g1_setup.prepare_python(self.site, self.root)
        self.assertEqual((self.site / "env").read_text(), f"G1_AGENT_PYTHON={python}\nEXTRA=1\n")

    def test_boards_are_looked_for_among_known_hosts_only(self):
        table = self.root / "arp"
        table.write_text("IP address HW type Flags HW address Mask Device\n"
                         "127.0.0.2 0x1 0x2 02:00:00:00:00:01 * end1\n"
                         "127.0.0.3 0x1 0x0 00:00:00:00:00:00 * end1\n")
        opened = []

        async def connect(host, port):
            opened.append((host, port))
            if host == "127.0.0.1":
                raise ConnectionRefusedError
            return None, Mock()

        with patch.object(g1_setup, "ARP", table), patch.object(g1_setup.asyncio, "open_connection", connect):
            self.assertEqual(g1_setup.find_boards(), ["127.0.0.2"])
        self.assertEqual(opened, [("127.0.0.1", 8766), ("127.0.0.2", 8766)])

    def test_sound_card_is_named_only_when_it_is_the_single_usb_card(self):
        cards = self.root / "by-id"
        self.assertIsNone(g1_setup.sound_card(cards))
        cards.mkdir()
        (cards / SPV).symlink_to("../controlC2")
        self.assertEqual(g1_setup.sound_card(cards), (SPV, "2"))
        (cards / "usb-Other-00").symlink_to("../controlC3")
        self.assertIsNone(g1_setup.sound_card(cards))

    def test_model_is_the_users_choice_and_can_be_changed(self):
        preset = {**tomllib.loads((ROOT / "deepseek.toml").read_text())["planner"]["model"],
                  "api_key_env": DEEPSEEK_KEY}
        page = self.page()
        self.answer("不用大模型")
        page.edit_model()
        self.assertEqual((page.model, page.new_model), (None, True))
        # An empty key is refused, Esc returns to the list.
        self.answer("DeepSeek", "", Back, "DeepSeek", "sk-1")
        page.edit_model()
        self.assertEqual((page.model, page.key), (preset, "sk-1"))
        # Same service: an empty answer keeps the key. Another service never gets it.
        self.answer("DeepSeek", "")
        page.edit_model()
        self.assertEqual(page.key, "sk-1")
        self.answer("其他", "example.com", "http://127.0.0.1:8080/v1/chat/completions", "", "local", "")
        page.edit_model()
        self.assertEqual((page.model["base_url"], page.model["model"], page.key),
                         ("http://127.0.0.1:8080/v1", "local", "none"))
        self.assertNotIn("extra", page.model)
        self.assertEqual(g1_setup.try_model.call_args.args[1], "none")

    def test_new_key_keeps_parameters_tuned_by_hand(self):
        self.saved()
        for url, questions in (("https://api.deepseek.com", ["DeepSeek"]), ("http://10.1.2.9/v1", ["其他", "", ""])):
            page = self.page()
            page.check()
            page.model = {"base_url": url, "model": "m", "context_window": 9000, "api_key_env": "OTHER"}
            page.key = "sk-1"
            self.answer("大模型", *questions, "sk-2", "保存并启动")
            self.assertEqual(page.run(), 0)
            robot = tomllib.loads((self.site / "draft/robot.toml").read_text())
            model = robot["planner"]["model"]
            self.assertEqual((model["base_url"], model["context_window"]), (url, 9000))
            self.assertEqual(read_env(self.site / "secrets.env")["OTHER"], "sk-2")

    def test_every_service_keeps_its_own_key(self):
        self.saved()
        robot, secrets = self.site / "draft/robot.toml", self.site / "secrets.env"

        def pair(text):
            model = tomllib.loads(text)["planner"]["model"]
            return model["base_url"], read_env(secrets)[model["api_key_env"]]

        installed = robot.read_text()
        # The configuration in use, or one that a rollback returns to, never gets the key of the new service.
        page = self.page(install_services=Mock(side_effect=[ValueError("没有网络"), None]))
        self.answer("大模型", "其他", "https://user@api.example.com:8443/v1", "m", "sk-2", "保存并启动", "保存并启动")
        self.assertEqual(page.run(), 0)
        self.assertEqual(pair(installed), ("https://api.deepseek.com", "sk-1"))
        self.assertEqual(pair(robot.read_text()), ("https://user@api.example.com:8443/v1", "sk-2"))
        name = tomllib.loads(robot.read_text())["planner"]["model"]["api_key_env"]
        self.assertRegex(name, r"^LLM_API_KEY_API_EXAMPLE_COM_8443_[0-9A-F]{8}$")
        # Services behind one gateway differ only in the path.
        gateway = [g1_setup.key_name(url) for url in (
            "https://api.example.com/a/v1", "https://api.example.com/b/v1", "http://api.example.com/a/v1")]
        self.assertEqual(len(set(gateway)), 3)
        # A name chosen by hand may belong to any service, so another service does not reuse it.
        robot.write_text(robot.read_text().replace(name, "LLM_API_KEY"))
        secrets.write_text("LLM_API_KEY=sk-3\n")
        installed = robot.read_text()
        page = self.page()
        page.check()
        self.answer("大模型", "DeepSeek", "sk-4", "保存并启动")
        self.assertEqual(page.run(), 0)
        self.assertEqual(pair(installed), ("https://user@api.example.com:8443/v1", "sk-3"))
        self.assertEqual(pair(robot.read_text()), ("https://api.deepseek.com", "sk-4"))

    def test_model_that_fails_can_be_corrected_or_kept(self):
        page = self.page(try_model=Mock(side_effect=["API Key 不对", "", "连不上", "连不上"]))
        self.answer("DeepSeek", "bad", "重新输入", "sk-2")
        page.edit_model()
        self.assertEqual((page.key, self.row(page, "大模型").mark), ("sk-2", "✓"))
        self.answer("DeepSeek", "sk-3", "换一个", "DeepSeek", "sk-4", "先用这个")
        page.edit_model()
        row = self.row(page, "大模型")
        self.assertEqual((page.key, row.mark, row.detail), ("sk-4", "!", "连不上"))

    def test_model_tables_are_replaced_without_touching_the_rest(self):
        robot = (ROOT / "robot.toml").read_text()
        preset = tomllib.loads((ROOT / "deepseek.toml").read_text())["planner"]["model"]
        with_preset = g1_setup.with_model(robot, preset)
        other = g1_setup.with_model(with_preset, {"base_url": "http://x/v1", "model": "m"})
        self.assertEqual(tomllib.loads(with_preset)["planner"]["model"], preset)
        self.assertEqual(tomllib.loads(other)["planner"]["model"], {"base_url": "http://x/v1", "model": "m"})
        self.assertEqual(tomllib.loads(g1_setup.with_model(other, None)), tomllib.loads(robot))
        spaced = other.replace("[planner.model]", "[ planner . model ]")
        self.assertEqual(tomllib.loads(g1_setup.with_model(spaced, preset))["planner"]["model"], preset)

    def test_a_model_without_an_address_is_shown_as_incomplete(self):
        (self.site / "draft").mkdir()
        (self.site / "draft/robot.toml").write_text('[planner.model]\nmodel = "m"\n')
        page = self.page()
        page.check()
        self.assertEqual((page.model, self.row(page, "大模型").mark), (None, "✗"))

    def test_autostart_that_was_refused_is_tried_again(self):
        self.saved()
        page = self.page()
        self.command.return_value = subprocess.CompletedProcess([], 1)
        self.answer("开机自动运行", "保存并启动", "保存并启动")
        page.autostart = False
        self.assertEqual(page.run(), 0)
        self.assertFalse(page.lingering)

    def test_model_is_tried_with_a_real_request(self):
        seen = []

        class Service(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, self.headers["Authorization"], body["stream"], bool(body["tools"])))
                self.send_response({"good": 200, "gone": 404, "proxy": 503}.get(body["model"], 401))
                self.end_headers()
                self.wfile.write(b"<!doctype html>\n<html>")

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/v1"
        with patch.dict(os.environ, {"NO_PROXY": "127.0.0.1"}):
            for name, reason in (("good", ""), ("gone", "地址或模型名不对"), ("other", "API Key 不对"),
                                 ("proxy", "HTTP 503 （检查地址和代理设置）")):
                self.assertEqual(g1_setup.try_model({"base_url": url, "model": name}, "sk"), reason)
            self.assertIn("中文", g1_setup.try_model({"base_url": url, "model": "good"}, "密钥"))
            self.assertIn("连不上", g1_setup.try_model({"base_url": "http://127.0.0.1:1/v1", "model": "good"}, "sk"))
        self.assertEqual(seen[0], ("/v1/chat/completions", "Bearer sk", True, True))

    def test_navigation_file_keeps_changes_made_by_hand(self):
        office, lab = self.maps("office.db", "lab.db")
        self.page()
        g1_setup.write_navigation(self.site, self.root, office)
        path = self.site / "nav.toml"
        nav = nav_config.load(path, self.site)
        self.assertIn(f"database_path:={office}", nav["start"][2])
        self.assertIn(f"connection_file:={self.site / 'connection.json'}", nav["start"][1])
        self.assertEqual(places.read(self.site / "places.toml")["policy"], "stand")
        path.write_text(path.read_text().replace("domain = 73", "domain = 12") + "wait = 90\n")
        text = path.read_text()
        g1_setup.write_navigation(self.site, self.root, office)
        self.assertEqual(path.read_text(), text)
        g1_setup.write_navigation(self.site, self.root, lab)
        self.assertEqual(path.read_text(), text.replace("office.db", "lab.db"))
        self.assertEqual((self.site / "nav.toml.bak").read_text(), text)

    def test_unusable_file_is_replaced_and_its_map_kept(self):
        office, = self.maps("office.db")
        old = f'database = "{office}"\nunknown_key = "/x.json"\n'
        (self.site / "nav.toml").write_text(old)
        page = self.page()
        row = self.row(page, "导航地图")
        self.assertEqual((row.mark, row.text), ("✓", "office.db"))
        self.assertIn("unknown_key", row.detail)
        self.assertEqual((self.site / "nav.toml").read_text(), old)
        g1_setup.write_navigation(self.site, self.root, page.map)
        self.assertEqual(nav_config.load(self.site / "nav.toml", self.site)["database"], office)
        self.assertEqual((self.site / "nav.toml.bak").read_text(), old)

    def test_file_without_a_map_can_be_repaired_on_the_page(self):
        office, = self.maps("office.db")
        path = self.site / "nav.toml"
        self.page()
        path.write_text("domain = 73\n")
        page = self.page()
        self.assertEqual(self.row(page, "导航地图").text, "还没有选，不能导航")
        self.answer("office.db")
        page.edit_map()
        self.assertIn("缺少 database", self.row(page, "导航地图").detail)
        g1_setup.write_navigation(self.site, self.root, page.map)
        self.assertEqual(nav_config.load(path, self.site)["database"], office)
        self.assertEqual((self.site / "nav.toml.bak").read_text(), "domain = 73\n")

    def test_map_is_replaced_however_its_key_is_written_or_not_at_all(self):
        office, lab = self.maps("office.db", "lab.db")
        self.page()
        path = self.site / "nav.toml"
        for key in ("database", '"database"', "'database'"):
            path.write_text(f'domain = 73\n{key} = "{office}"  # office\n')
            g1_setup.write_navigation(self.site, self.root, lab)
            self.assertEqual(nav_config.load(path, self.site)["database"], lab)
        text = f'"data\\u0062ase" = "{office}"\n'
        path.write_text(text)
        with self.assertRaisesRegex(ValueError, "手动把 database 改成"):
            g1_setup.write_navigation(self.site, self.root, lab)
        self.assertEqual(path.read_text(), text)

    def test_another_map_resets_the_place_file_that_navigation_uses(self):
        office, lab = self.maps("office.db", "lab.db")
        self.page()
        g1_setup.write_navigation(self.site, self.root, office)
        path, unused, points = self.site / "nav.toml", self.site / "places.toml", self.site / "own/office.toml"
        places.add_place(unused, "旧地点", 1., 2., 0., "rtabmap:1@1.0@2026-01-01 00:00:00")
        kept = unused.read_text()
        path.write_text(path.read_text() + f'places = "{points}"\n')
        g1_setup.write_navigation(self.site, self.root, office)
        self.assertEqual(places.read(points)["places"], {})
        for name in ("会议室", "前台"):
            places.add_place(points, name, 1., 2., 0., "rtabmap:1@1.0@2026-01-01 00:00:00")
        marked = points.read_text()
        page = self.page()
        self.assertEqual(page.marked, 2)
        self.answer("lab.db", "重新标地点")
        page.edit_map()
        self.assertIn("office.toml.bak", self.row(page, "导航地图").detail)
        g1_setup.write_navigation(self.site, self.root, page.map, page.reset_places)
        self.assertEqual(places.read(points)["places"], {})
        self.assertEqual((points.parent / "office.toml.bak").read_text(), marked)
        self.assertEqual(unused.read_text(), kept)

    def test_another_map_does_not_silently_keep_the_places(self):
        office, lab = self.maps("office.db", "lab.db")
        self.page()
        g1_setup.write_navigation(self.site, self.root, office)
        points = self.site / "places.toml"
        places.add_place(points, "会议室", 1., 2., 0., "rtabmap:1@1.0@2026-01-01 00:00:00")
        marked = points.read_text()
        page = self.page()
        # A mistyped path is asked for again. The map in use is named in the list.
        self.answer("输入别的路径", str(self.root / "missing.db"), "正在用")
        page.edit_map()
        self.assertIn("✗ 读不了地图", self.output.getvalue())
        self.assertFalse(page.changed())
        self.answer("lab.db", Back, "lab.db", "地点还能用")
        page.edit_map()
        self.assertEqual((page.map, page.reset_places), (lab, False))
        self.answer("lab.db", "重新标地点")
        page.edit_map()
        self.assertIn("清空地点", self.row(page, "导航地图").detail)
        g1_setup.write_navigation(self.site, self.root, page.map, page.reset_places)
        self.assertEqual(places.read(points)["places"], {})
        self.assertEqual(places.read(points)["policy"], "stand")
        self.assertEqual((self.site / "places.toml.bak").read_text(), marked)
        # A file that cannot be written anew stays, with the settings in it.
        points.write_text(marked.replace("[places]", "unknown = 1\n[places]"))
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "unknown"):
                g1_setup.write_navigation(self.site, self.root, page.map, True)
        self.assertIn("会议室", points.read_text())
        # Places without a nav.toml belong to an unknown map.
        (self.site / "nav.toml").unlink()
        points.write_text(marked)
        page = self.page()
        self.answer("office.db", "重新标地点")
        page.edit_map()
        self.assertTrue(page.reset_places)

    def test_known_card_is_filled_in_and_measured_settings_stay(self):
        page, path = self.page(sound_card=lambda: None), self.site / "draft/voicekit.json"
        self.assertEqual(self.row(page, "声卡").mark, "✗")
        g1_site.init(self.site)
        for card in (None, ("usb-Other-00", "1")):
            g1_setup.draft_voice(self.site, card)
            self.assertEqual(json.loads(path.read_text())["audio"]["capture_channels"], 1)
        self.assertEqual(self.row(self.page(sound_card=lambda: ("usb-Other-00", "1")), "声卡").mark, "!")
        g1_setup.draft_voice(self.site, (SPV, "0"))
        voice = json.loads(path.read_text())
        self.assertEqual((voice["audio"]["capture_channels"], voice["audio"]["speech_channel"]), (4, 2))
        voice["audio"]["delay_ms"] = 9
        path.write_text(json.dumps(voice))
        g1_setup.draft_voice(self.site, (SPV, "0"))
        self.assertEqual(json.loads(path.read_text())["audio"]["delay_ms"], 9)
        page = self.page(sound_card=lambda: None)
        self.assertEqual(self.row(page, "声卡"),
                         g1_setup.Row("!", "沿用已有的设置", "没有找到 USB 声卡，或者插了不止一个"))

    def test_services_are_reported_as_they_are(self):
        def report(*rows):
            def status(_):
                print("\n".join(rows))
                return not any(row.startswith("✗") for row in rows)
            return patch("g1_ctl.status", status)

        with patch.object(g1_setup.time, "sleep"), patch("g1_ctl.lingering", return_value=True):
            with report("✓ 配置：x", "✓ 当前会话：{}"):
                g1_setup.wait_voice(self.site, timeout=0)
            with report("✗ VoiceKit 套接字：x（未运行）", "- 当前会话：未运行"), \
                    self.assertRaisesRegex(ValueError, "VoiceKit"):
                g1_setup.wait_voice(self.site, timeout=0)
            with report("- 服务 g1-agent.service：activating", "- 当前会话：未运行"), \
                    self.assertRaisesRegex(ValueError, "对话程序没有起来"):
                g1_setup.wait_voice(self.site, timeout=0)

    def test_missing_navigation_software_is_named(self):
        with patch.object(g1_setup, "ROS", self.root / "ros"), patch.object(g1_setup, "SDK", self.root), \
                patch.object(g1_setup, "FASTLIO", self.root / "fastlio"), \
                patch.object(Path, "home", return_value=self.root):
            problems = "\n".join(g1_setup.navigation_problems(self.root))
            for word in ("ROS 2", "FAST-LIO", "humanoid", "~/spacemit_robot"):
                self.assertIn(word, problems)
            (self.root / "spacemit_robot").symlink_to(self.root)
            for path in ("fastlio", "share/humanoid", "ros/humble/setup.bash",
                         *(f"ros/humble/share/{name}" for name in g1_setup.ROS_PACKAGES)):
                (self.root / path).mkdir(parents=True)
            self.assertEqual(g1_setup.navigation_problems(self.root), [])
            (self.root / "ros/humble/share/imu_complementary_filter").rmdir()
            self.assertEqual(g1_setup.navigation_problems(self.root),
                             ["缺少 ROS 包，执行 sudo apt install ros-humble-imu-complementary-filter"])

    def test_commands_name_what_navigation_needs_after_setup_left_it_out(self):
        import g1_ctl

        (self.site / "current").mkdir(parents=True)
        self.site.chmod(0o700)
        for command in (["nav", "up"], ["nav", "status"], ["nav", "down"], ["place", "list"], ["place", "add", "前台"]):
            for problems, text in ((["缺少 ROS 2"], "缺少 ROS 2"), ([], g1_setup.NO_MAP)):
                with patch.object(g1_setup, "staging"), \
                        patch.object(g1_setup, "navigation_problems", return_value=problems), \
                        self.assertRaisesRegex(ValueError, "不影响语音动作") as caught:
                    g1_ctl.main([command[0], "--site", str(self.site), *command[1:]])
                self.assertIn(text, str(caught.exception))

    def test_command_link_never_replaces_another_program(self):
        link = self.root / ".local/bin/g1-agent"
        g1_setup.set_command_link(self.root, False)
        self.assertFalse(link.is_symlink())
        g1_setup.set_command_link(self.root, True)
        self.assertEqual(link.readlink(), self.root / "bin/g1-agent")
        g1_setup.set_command_link(self.root, False)
        self.assertFalse(link.is_symlink())
        link.write_text("mine")
        page = self.page()
        page.edit_link()
        self.assertIn("不会改动", self.row(page, "新终端直接能用").detail)
        for wanted in (True, False):
            g1_setup.set_command_link(self.root, wanted)
        self.assertEqual(link.read_text(), "mine")

    def test_a_relative_site_is_made_absolute(self):
        # It ends up in systemd units, and commands run from other directories.
        env = dict(os.environ, G1_AGENT_SITE="./site", PYTHONPATH=str(ROOT))
        code = "import g1_ctl, g1_setup; print(g1_ctl.SITE); print(g1_setup.SITE)"
        result = subprocess.run([sys.executable, "-c", code], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual([Path(line) for line in result.stdout.splitlines()], [self.root.resolve() / "site"] * 2,
                         result.stderr)

    def test_launcher_runs_setup_before_anything_is_installed(self):
        # An installed copy without a build around it, so that setup stops at its first check.
        script, here = self.root / "bin/g1-agent", self.root / "share/humanoid_unitree_g1/omni_agent"
        for source, target in ((ROOT.parent.parent / "scripts/g1-agent", script),
                               *((ROOT / name, here / name) for name in ("g1_ctl.py", "g1_setup.py"))):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, target)
        shutil.copytree(ROOT / "g1_runtime", here / "g1_runtime")
        env = dict(os.environ, G1_AGENT_SITE=str(self.site), HOME=str(self.root))
        result = subprocess.run([script, "setup"], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("voicekitd", result.stderr)
        env["G1_AGENT_PYTHON"] = "/bin/echo"  # a newer Python next to the one of the system
        result = subprocess.run([script, "setup"], env=env, capture_output=True, text=True)
        self.assertIn("g1_setup.py", result.stdout)
        env["G1_AGENT_PYTHON"] = "/bin/false"
        result = subprocess.run([script, "nav", "up"], env=env, capture_output=True, text=True)
        self.assertIn("请先执行 g1-agent setup", result.stderr)


if __name__ == "__main__":
    unittest.main()
