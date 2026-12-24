# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Offline G1 activity and service profile regressions."""

from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import g1_agent
import g1_site
from g1_runtime.activity import Activity, publish
from g1_runtime.body import Body
from g1_runtime.catalog import descriptor
from g1_runtime.operator import Operator
from test_voice_actions import SimulatedHmi


class SiteProfiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.site = Path(directory.name)
        self.draft = self.site / "draft"
        g1_site.init(self.site)

    def test_preserve_then_upgrade_legacy_site(self):
        audio = self.draft / "voicekit.json"
        voice = json.loads(audio.read_text())
        voice["audio"].update(asr={"model": "sensevoice"}, input_device=7, wake_aliases=["小金小金"])
        audio.write_text(json.dumps(voice))
        g1_site.init(self.site)
        self.assertEqual(json.loads(audio.read_text()), voice)
        with patch.object(g1_site, "validate"):
            g1_site.install(self.site, "/opt/bin/voicekitd", "remote")
            self.assertFalse((self.site / "g1-agent-asr.service").exists())
            g1_site.init(self.site, qwen3=True, deepseek=True)
            g1_site.init(self.site, qwen3=True, deepseek=True)
            self.assertEqual(json.loads((self.site / "current/voicekit.json").read_text()), voice)
            g1_site.install(self.site, "/opt/bin/voicekitd", "remote", ("usb-SPV", "0"))
        voice["audio"].update(asr=g1_site.QWEN, wake_aliases=["小金小金", "小晋小晋"])
        self.assertEqual(json.loads(audio.read_text()), voice)
        model = tomllib.loads((self.draft / "robot.toml").read_text())["planner"]["model"]
        self.assertEqual(model["model"], "deepseek-flash")
        self.assertFalse(model["vision"])
        self.assertEqual(model["extra"]["planning"]["thinking"]["type"], "disabled")
        self.assertFalse((self.site / "previous/qwen3-asr.json").exists())
        profile = json.loads((self.site / "current/qwen3-asr.json").read_text())
        self.assertEqual((profile["backend"], profile["a100_cores"]), ("gguf", [4, 5]))
        unit = (self.site / "g1-agent-asr.service").read_text()
        self.assertIn("Type=notify", unit)
        self.assertIn("ExecStart=/opt/bin/spacemit-asr-qwen3 --config", unit)
        self.assertIn("UnsetEnvironment=LLM_API_KEY", unit)
        self.assertIn("After=g1-agent-asr.service", (self.site / "g1-qwen3-asr.conf").read_text())
        self.assertTrue((self.site / "g1-usb-audio.conf").is_file())

    def test_no_silent_model_replacement(self):
        robot = self.draft / "robot.toml"
        robot.write_text('[planner.model]\nmodel="custom"\n')
        with self.assertRaises(ValueError):
            g1_site.init(self.site, deepseek=True)
        self.assertEqual(tomllib.loads(robot.read_text())["planner"]["model"]["model"], "custom")

    @unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
    def test_private_key_and_model_checks(self):
        g1_site.init(self.site, deepseek=True)
        with self.assertRaises(FileNotFoundError):
            g1_site.validate(self.draft, "/opt/bin/voicekitd", "remote")
        secret = self.site / "secrets.env"
        secret.write_text("LLM_API_KEY=test-only\n")
        secret.chmod(0o644)
        with self.assertRaises(ValueError):
            g1_site.validate(self.draft, "/opt/bin/voicekitd", "remote")
        secret.chmod(0o600)
        with patch.object(g1_site, "wake_ack"), patch.object(g1_site.subprocess, "run") as run:
            for prepare in (True, False):
                g1_site.validate(self.draft, "/opt/bin/voicekitd", "remote", prepare)
                calls = run.call_args_list
                self.assertNotEqual(calls[0].kwargs["env"]["LLM_API_KEY"], "test-only")
                self.assertEqual(calls[2].args[0], [
                    Path("/opt/bin/spacemit-asr-qwen3"), "--backend", "gguf", "--a100-cores", "4,5",
                    "--prepare" if prepare else "--check",
                ])
                run.reset_mock()


class Monitor(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.body = Body(SimulatedHmi())
        self.addCleanup(self.body.close)
        self.monitor = Activity(self.body)
        self.addCleanup(self.monitor.close)

    @unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
    async def test_wake_transcription_route_and_reply(self):
        from g1_core import build_core
        from robot_brain.catalog import from_body

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(text=False, voice_socket=root / "voice.sock", planner=None, stop_source=None)
            (root / "robot.toml").write_text(g1_agent.configuration(args))
            brain = build_core(root, self.monitor.writer)
            cap = from_body(descriptor("handshake"))
            brain.catalog.items[cap.id] = cap
            voice = brain.senses.voice
            await voice._on_hello({"state": {"role": "controller", "hearing": True}})
            await voice._on_event("asr.final", dict(wake_id=0, text="路人谈话"))
            self.assertEqual(self.monitor.take(), [])
            await voice._on_event("wake", dict(wake_id=8, source="kws"))
            await voice._on_event("listening.start", dict(wake_id=8))
            await voice._on_event("listening.end", dict(wake_id=8, enqueued=True))
            await voice._on_event("asr.final", dict(wake_id=7, text="过时结果"))
            await voice._on_event("asr.final", dict(wake_id=8, raw_text="小晋小晋，握手。", text="握手。"))
            brain.fast.dismisses("握手。")
            self.assertEqual(brain.fast.decide("握手。").kind, "act")
            brain.senses.speak("好的")
            events = self.monitor.take()
            self.assertEqual([e["kind"] for e in events], ["stage"] * 3 + ["raw", "heard", "intent", "reply"])
            self.assertEqual(events[4]["text"], "握手。")
            self.assertIn("握手", events[5]["text"])
            self.assertEqual(events[-1]["text"], "好的")
            await voice._on_event("asr.final", dict(wake_id=8, dropped=True, error="private error"))
            self.assertEqual(self.monitor.take(), [dict(kind="stage", text="识别失败")])
            self.assertEqual(brain.fast.decide("跳个舞").kind, "slow")
            self.assertIn("慢脑离线", self.monitor.take()[0]["text"])
            await voice._on_event("hearing", dict(ok=False))
            self.assertEqual(self.monitor.take()[-1]["text"], "收音中断")
            voice._reset()
            self.assertEqual(self.monitor.take(), [dict(kind="clear", text="")])
            self.monitor.reader.close()
            self.assertEqual(brain.fast.decide("停下").kind, "stop")

    async def test_one_heartbeat_bounded_data_and_real_action_lifecycle(self):
        operator = Operator(None, "sim")
        operator.activity = self.monitor
        operator.registered = True
        operator.request = AsyncMock(return_value={"status": {"automation": {"registered": True}}})
        publish(self.monitor.writer, "heard", "握手" * 400)
        await operator.refresh()
        self.assertEqual(operator.request.call_count, 1)
        call = operator.request.call_args
        self.assertEqual(call.args, ("status",))
        self.assertLessEqual(len(call.kwargs["voice_events"][0]["text"].encode()), 480)
        await operator.refresh()
        operator.request.assert_called_with("status")
        peer = object()
        lease = await self.body.command(peer, "lease.acquire", {})
        await self.body.command(peer, "action.submit", dict(
            action_key="wave-1", epoch=lease["epoch"], args={}, capability_id="wave"))
        self.assertIn("已受理", self.monitor.take()[0]["text"])
        self.body.phase("running")
        self.assertIn("播放中", self.monitor.take()[0]["text"])
        self.assertEqual(self.monitor.take(), [])
        self.body.finish("failed", "timeout", halted=False)
        self.assertIn("未确认停止", self.monitor.take()[0]["text"])
        for _ in range(2000):
            publish(self.monitor.writer, "stage", "已唤醒")
        self.assertLessEqual(len(self.monitor.take()), 8)
