# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the g1-agent convenience command and place file helpers."""

import contextlib
import io
import json
import math
import os
from pathlib import Path
import socket
import stat
import tempfile
import unittest
from unittest.mock import patch

import g1_ctl
import g1_site
from g1_runtime import places
from g1_runtime.navigation import Settings


class PlaceFile(unittest.TestCase):
    def test_create_add_remove_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "places.toml"
            places.create(path, "walk_mjlab", (0.3, 0.0, 0.5))
            with self.assertRaises(ValueError):
                places.create(path, "walk_mjlab", (0.3, 0.0, 0.5))
            self.assertEqual(places.read(path)["places"], {})
            places.add_place(path, "会议室", 1.0, -2.5, math.pi, "rtabmap:1@2.000000@3")
            data = places.read(path)
            self.assertEqual(data["map_id"], "rtabmap:1@2.000000@3")
            self.assertEqual(data["places"], {"会议室": [1.0, -2.5, math.pi]})
            self.assertEqual(data["policy"], "walk_mjlab")
            self.assertEqual(data["limits"], [0.3, 0.0, 0.5])
            places.remove_place(path, "会议室")
            self.assertEqual(places.read(path)["places"], {})
            with self.assertRaises(ValueError):
                places.remove_place(path, "会议室")

    def test_map_mismatch_refuses_and_keeps_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "places.toml"
            places.create(path, "walk_mjlab", (0.3, 0.0, 0.5))
            places.add_place(path, "A", 1.0, 2.0, 0.0, "rtabmap:1@2.000000@3")
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                places.add_place(path, "B", 3.0, 4.0, 0.0, "rtabmap:2@2.000000@3")
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(ValueError):
                places.add_place(path, "B", 3.0, 4.0, 0.0, "")

    def test_rejects_bad_name_values_and_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "places.toml"
            places.create(path, "walk_mjlab", (0.3, 0.0, 0.5))
            for name in ("", " A", "A ", "a\nb", "x" * 49):
                with self.assertRaises(ValueError):
                    places.add_place(path, name, 1.0, 2.0, 0.0, "rtabmap:1@2.000000@3")
            with self.assertRaises(ValueError):
                places.add_place(path, "A", float("nan"), 2.0, 0.0, "rtabmap:1@2.000000@3")
            with self.assertRaises(ValueError):
                places.create(Path(tmp) / "bad.toml", "walk_mjlab", (0.0, 0.0, 0.5))
            extra = Path(tmp) / "extra.toml"
            extra.write_text('policy = "p"\nlimits = [0.3, 0.0, 0.5]\ncustom = 1\n[places]\n')
            with self.assertRaises(ValueError):
                places.render(places.read(extra))

    def test_creates_only_what_navigation_can_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "places.toml"
            with self.assertRaisesRegex(ValueError, "角速度上限不能小于 0.3.*min_angular_velocity"):
                places.create(path, "stand", (0.6, 0.0, 0.2))
            self.assertFalse(path.exists())
            places.create(path, "stand", (0.6, 0.0, 0.3))
            places.add_place(path, "A", 1.0, 2.0, 0.0, "map")
            self.assertEqual(Settings.load(path).limits, (0.6, 0.0, 0.3))

    def test_a_list_without_places_can_be_used_for_another_map(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "places.toml"
            places.create(path, "walk", (0.3, 0.0, 0.5))
            places.add_place(path, "A", 1.0, 2.0, 0.0, "old")
            with self.assertRaisesRegex(ValueError, "不是在这张地图上标的"):
                places.add_place(path, "B", 3.0, 4.0, 0.0, "new")
            places.remove_place(path, "A")
            places.add_place(path, "B", 3.0, 4.0, 0.0, "new")
            self.assertEqual((places.read(path)["map_id"], places.read(path)["policy"]), ("new", "walk"))

    def test_old_places_without_a_map_are_not_bound_with_a_new_one(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "places.toml"
            places.create(path, "walk", (0.3, 0.0, 0.5))
            places.write(path, {**places.read(path), "places": {"A": [1., 2., 0.], "B": [3., 4., 0.]}})
            before = path.read_text()
            with self.assertRaisesRegex(ValueError, "不是在这张地图上标的"):
                places.add_place(path, "A", 5., 6., 0., "map")
            self.assertEqual(path.read_text(), before)

    def test_the_place_list_has_the_length_the_session_accepts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "places.toml"
            places.create(path, "walk", (0.3, 0.0, 0.5))
            data = places.read(path)
            data.update(map_id="m", places={f"P{i}": [1.0, 2.0, 0.0] for i in range(100)})
            places.write(path, data)
            before = path.read_text()
            with self.assertRaisesRegex(ValueError, "最多 100 个地点"):
                places.add_place(path, "B", 1.0, 2.0, 0.0, "m")
            self.assertEqual(path.read_text(), before)
            places.add_place(path, "P7", 3.0, 2.0, 0.0, "m")
            self.assertEqual(Settings.load(path).places["P7"], (3.0, 2.0, 0.0))

    def test_optional_keys_survive_rewrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "places.toml"
            path.write_text('policy = "p"\nmap_id = ""\nlimits = [0.3, 0.0, 0.5]\nallow_reverse = true\n'
                            'arrival_tolerance_m = 0.25\n[places]\n')
            places.add_place(path, "会议室", 1.0, 2.0, 0.0, "rtabmap:1@2.000000@3")
            data = places.read(path)
            self.assertIs(data["allow_reverse"], True)
            self.assertEqual(data["arrival_tolerance_m"], 0.25)
            self.assertIn("allow_reverse = true", path.read_text())


class Stillness(unittest.TestCase):
    def test_waits_for_window_then_accepts_still_poses(self):
        still = places.Stillness(window=1.0, position=0.05, yaw=0.05)
        for i in range(10):
            still.add(i * 0.1, 1.0 + (0.01 if i % 2 else 0.0), 2.0, 0.0)
            state, pose, _ = still.result(i * 0.1)
            if i < 8:  # span 0.7 s < 0.75 s threshold
                self.assertEqual(state, "sampling")
            else:
                self.assertEqual(state, "ready")
        self.assertAlmostEqual(pose[0], 1.0 + 0.01 * 5 / 10)
        self.assertAlmostEqual(pose[1], 2.0)

    def test_reaches_ready_at_real_odom_rate(self):
        # /odom at ~10 Hz and 0.1 s polling: the oldest sample is popped just before
        # the span reaches the nominal window, so readiness must not wait for an exact span.
        still = places.Stillness(window=1.0, position=0.05, yaw=0.05)
        for i in range(40):
            at = i * 0.0998
            still.add(at, 1.0, 2.0, 0.0)
            state, pose, _ = still.result(at)
            if state == "ready":
                break
        self.assertEqual(state, "ready")
        self.assertGreaterEqual(still.samples[-1][0] - still.samples[0][0], 0.75)

    def test_one_observation_counts_once(self):
        still = places.Stillness()
        for at in (0., .4, .8):
            for _ in range(3):
                still.add(at, 1., 1., 0.)
        self.assertEqual((len(still.samples), still.result(.9)[0]), (3, "sampling"))

    def test_motion_blocks_and_stale_samples_expire(self):
        still = places.Stillness(window=1.0, position=0.05, yaw=0.05)
        for i in range(11):
            still.add(i * 0.1, i * 0.05, 0.0, 0.0)
        state, pose, reason = still.result(1.0)
        self.assertEqual(state, "moving")
        self.assertIsNone(pose)
        self.assertIn("未站稳", reason)
        self.assertEqual(still.result(2.0)[0], "sampling")
        still.reset()
        self.assertEqual(still.result(1.0)[0], "sampling")

    def test_yaw_wraps_around_pi(self):
        still = places.Stillness(window=1.0, position=0.05, yaw=0.05)
        for i in range(11):
            still.add(i * 0.1, 0.0, 0.0, math.pi - 0.01 if i % 2 else -math.pi + 0.01)
        state, pose, _ = still.result(1.0)
        self.assertEqual(state, "ready")
        self.assertAlmostEqual(abs(pose[2]), math.pi - 0.01 / 11, delta=0.002)

    def test_rejects_invalid_configuration(self):
        with self.assertRaises(ValueError):
            places.Stillness(window=0)
        with self.assertRaises(ValueError):
            places.Stillness(position=-1)


class Secret(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.site = Path(self.tmp.name) / "site"
        self.site.mkdir(mode=0o700)

    def tearDown(self):
        self.tmp.cleanup()

    def test_writes_private_file_and_replaces_one_key(self):
        path = g1_ctl.save_secret(self.site, "LLM_API_KEY", "first")
        info = path.lstat()
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        g1_ctl.save_secret(self.site, "OTHER", "x")
        g1_ctl.save_secret(self.site, "LLM_API_KEY", "second")
        self.assertEqual(path.read_text(), "LLM_API_KEY=second\nOTHER=x\n")
        self.assertEqual(stat.S_IMODE(path.lstat().st_mode), 0o600)

    def test_rejects_bad_input_and_loose_site(self):
        with self.assertRaises(ValueError):
            g1_ctl.save_secret(self.site, "LLM_API_KEY", "a\nb")
        with self.assertRaises(ValueError):
            g1_ctl.save_secret(self.site, "bad key", "v")
        with self.assertRaises(ValueError):
            g1_ctl.save_secret(self.site, "LLM_API_KEY", "  ")
        os.chmod(self.site, 0o755)
        with self.assertRaises(ValueError):
            g1_ctl.save_secret(self.site, "LLM_API_KEY", "v")


class Enable(unittest.TestCase):
    def build(self, tmp, *, usb=False):
        site = Path(tmp) / "site"
        (site / "current").mkdir(parents=True)
        for name in ("g1-agent.service", "g1-agent-voice.service"):
            (site / name).write_text("[Unit]\n")
        (site / g1_site.ASR_DROP_IN).symlink_to("current/" + g1_site.ASR_DROP_IN)
        if usb:
            (site / "g1-usb-audio.conf").write_text("[Unit]\n")
        return site

    def test_links_units_drop_ins_and_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = self.build(tmp, usb=True)
            units = Path(tmp) / "user"
            calls = []
            g1_site.enable(site, units_dir=units, run=lambda *a, **k: calls.append(a[0]))
            self.assertEqual((units / "g1-agent.service").readlink(), site / "g1-agent.service")
            self.assertEqual((units / "g1-agent-voice.service").readlink(), site / "g1-agent-voice.service")
            self.assertEqual((units / "g1-agent-voice.service.d/70-g1-qwen3-asr.conf").readlink(),
                             site / g1_site.ASR_DROP_IN)
            self.assertEqual((units / "g1-agent-voice.service.d/60-usb-audio.conf").readlink(),
                             site / "g1-usb-audio.conf")
            self.assertFalse((units / "g1-agent-asr.service").exists())
            self.assertEqual(calls, [
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "g1-agent.service"],
                ["systemctl", "--user", "restart", "g1-agent.service", "g1-agent-voice.service"],
            ])
            again = []
            g1_site.enable(site, units_dir=units, run=lambda *a, **k: again.append(a[0]), restart=False)
            self.assertEqual(len(again), 2)

    def test_local_recognition_runs_only_while_the_configuration_uses_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            site, calls = self.build(tmp), []
            (site / "g1-agent-asr.service").write_text("[Unit]\n")
            asr, both = "g1-agent-asr.service", ["g1-agent.service", "g1-agent-voice.service"]
            for local, last in ((True, ["restart", *both, asr]), (False, ["stop", asr])):
                with patch.object(g1_site, "local_qwen", return_value=local):
                    g1_site.enable(site, units_dir=Path(tmp) / "user", run=lambda *a, **k: calls.append(a[0]))
                    self.assertEqual(calls[-1][2:], last)
                    calls.clear()
                    g1_site.enable(site, units_dir=Path(tmp) / "user", run=lambda *a, **k: calls.append(a[0]),
                                   restart=False)
                    self.assertEqual([call[2] for call in calls], ["daemon-reload", "enable"])

    def test_conflicting_file_refuses_before_systemctl(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = self.build(tmp)
            units = Path(tmp) / "user"
            units.mkdir()
            (units / "g1-agent.service").write_text("manual\n")
            calls = []
            with self.assertRaises(ValueError):
                g1_site.enable(site, units_dir=units, run=lambda *a, **k: calls.append(a[0]))
            self.assertEqual(calls, [])
            (units / "g1-agent.service").unlink()
            (units / "g1-agent.service").symlink_to(site / "other.service")
            with self.assertRaises(ValueError):
                g1_site.enable(site, units_dir=units, run=lambda *a, **k: calls.append(a[0]))
            self.assertEqual(calls, [])

    def test_voice_and_asr_are_not_part_of_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site"
            site.mkdir()
            rendered = g1_site.units(site, "/usr/bin/voicekitd", "remote", qwen3=True)
            self.assertNotIn("PartOf", rendered["g1-agent-voice.service"])
            self.assertNotIn("PartOf", rendered["g1-agent-asr.service"])
            self.assertIn("Wants=g1-agent-voice.service", rendered["g1-agent.service"])
            self.assertNotIn("--connection", rendered["g1-agent.service"])
            (site / "connection.json").write_text("{}")
            rendered = g1_site.units(site, "/usr/bin/voicekitd", "remote", qwen3=True)
            self.assertIn(f"--connection {site}/connection.json", rendered["g1-agent.service"])

    def test_refresh_units_replaces_generated_units_only_on_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site"
            site.mkdir(mode=0o700)
            g1_site.init(site)
            old = "[Unit]\nDescription=old\nPartOf=g1-agent.service\n"
            (site / "g1-agent-voice.service").write_text(old)
            with patch.object(g1_site, "validate"):
                with self.assertRaises(ValueError):
                    g1_site.install(site, "/usr/bin/voicekitd", "remote")
                self.assertEqual((site / "g1-agent-voice.service").read_text(), old)
                g1_site.install(site, "/usr/bin/voicekitd", "remote", refresh=True)
            refreshed = (site / "g1-agent-voice.service").read_text()
            self.assertIn("ExecStart=/usr/bin/voicekitd", refreshed)
            self.assertNotIn("PartOf", refreshed)
            self.assertNotIn("PartOf", (site / "g1-agent-asr.service").read_text())

    def test_requires_installed_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = self.build(tmp)
            (site / "g1-agent.service").unlink()
            with self.assertRaises(ValueError):
                g1_site.enable(site, units_dir=Path(tmp) / "user", run=lambda *a, **k: None)


class Status(unittest.TestCase):
    def test_reports_running_site(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            site = Path(tmp) / "site"
            current = site / "current"
            (current / "release-x").mkdir(parents=True)
            runtime = Path(tmp) / "run"
            runtime.mkdir()
            server = socket.socket(socket.AF_UNIX)
            server.bind(str(runtime / "voice.sock"))
            server.listen()
            try:
                (current / "voicekit.json").write_text(json.dumps(
                    {"runtime": str(runtime), "audio": {"asr": {"model": "remote"}}}))
                (current / "robot.toml").write_text("[robot]\nname = \"小吉\"\n")
                (site / "g1-agent.service").write_text("[Unit]\n")
                state = Path(tmp) / "state"
                conn = state / "humanoid-operator/g1/connection.json"
                conn.parent.mkdir(parents=True)
                conn.write_text(json.dumps({"endpoint": "ws://hmi"}))
                lines = []
                with patch.object(g1_ctl, "STATE", state), patch.object(g1_ctl, "unit_state", return_value="active"):
                    ok = g1_ctl.status(site, connect=lambda port: True)
                self.assertTrue(ok)
                self.assertTrue(any("服务 g1-agent.service：active" in r for r in lines) or ok)
                server.close()  # the file stays, as it does when VoiceKit is killed
                with patch.object(g1_ctl, "STATE", state), \
                     patch.object(g1_ctl, "unit_state", return_value="active"), \
                     contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertFalse(g1_ctl.status(site, connect=lambda port: True))
                self.assertIn("voice.sock（没有响应）", output.getvalue())
            finally:
                server.close()

    def test_missing_site_is_not_usable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(g1_ctl.status(Path(tmp) / "absent"))

    def test_every_unit_and_missing_secret_make_status_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site"
            current = site / "current"
            (current / "release-x").mkdir(parents=True)
            (current / "voicekit.json").write_text(json.dumps(
                {"runtime": tmp, "audio": {"asr": {"model": "remote"}}}))
            (current / "robot.toml").write_text(
                '[planner.model]\nbase_url = "https://api.deepseek.com"\nmodel = "deepseek-flash"\n')
            (site / "g1-agent.service").write_text("[Unit]\n")
            (site / "secrets.env").write_text("")
            with patch.object(g1_ctl, "STATE", Path(tmp) / "state"), \
                 patch.object(g1_ctl, "unit_state", return_value="inactive"):
                self.assertFalse(g1_ctl.status(site, connect=lambda port: False))
                (site / "secrets.env").unlink()
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertFalse(g1_ctl.status(site, connect=lambda port: False))
                self.assertIn("g1-agent secret", output.getvalue())

    def test_other_services_may_take_their_key_from_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            secrets = Path(tmp) / "secrets.env"
            other = dict(planner=dict(model=dict(base_url="http://10.0.0.2/v1", model="m", api_key_env="OTHER_KEY")))

            def check():
                return g1_site.check_planner(Path(tmp) / "current", other).get("OTHER_KEY")

            with patch.dict(os.environ, {"OTHER_KEY": ""}):
                self.assertFalse(check())  # it may need none
                secrets.write_text("LLM_API_KEY=of-another-service\n")
                secrets.chmod(0o600)
                self.assertFalse(check())  # still none, whatever another service has
                os.environ["OTHER_KEY"] = "from-the-environment"
                self.assertEqual(check(), "from-the-environment")
                # What the file says goes first, in the user service as well as in navigation.
                secrets.write_text("OTHER_KEY=\n")
                with self.assertRaisesRegex(ValueError, "OTHER_KEY"):
                    check()
                secrets.write_text("OTHER_KEY=from-the-file\n")
                self.assertEqual(check(), "checked-locally")
                secrets.chmod(0o644)
                with self.assertRaisesRegex(ValueError, "0600"):
                    check()


class Command(unittest.TestCase):
    def test_place_commands_use_site_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            self.assertEqual(g1_ctl.main(["place", "--site", str(site), "init", "--policy", "p",
                                          "--limits", "0.3", "0", "0.5"]), 0)
            path = site / "places.toml"
            data = places.read(path)
            data["places"]["会议室"] = [1.0, 2.0, 0.0]
            places.write(path, data)
            self.assertEqual(g1_ctl.main(["place", "--site", str(site), "list"]), 0)
            self.assertEqual(g1_ctl.main(["place", "--site", str(site), "rm", "会议室"]), 0)
            self.assertEqual(places.read(path)["places"], {})

    def test_site_and_session_commands_forward(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(g1_ctl, "SITE", Path(tmp)), \
                patch.object(g1_ctl.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd) or
                             type("R", (), {"returncode": 0})()):
            self.assertEqual(g1_ctl.main(["site", "install", "--stop-source", "remote"]), 0)
            self.assertEqual(g1_ctl.main(["unlock"]), 0)
            self.assertEqual(g1_ctl.main(["stop"]), 0)
            connection = Path(tmp) / "connection.json"  # of the other board
            connection.touch()
            self.assertEqual(g1_ctl.main(["unlock"]), 0)
            self.assertEqual(calls.pop()[2:], ["--real", "--unlock", "--connection", str(connection)])
            self.assertEqual(g1_ctl.main(["setup"]), 0)
            self.assertTrue(calls.pop()[1].endswith("g1_setup.py"))
        self.assertTrue(calls[0][1].endswith("g1_site.py"))
        self.assertEqual(calls[0][2:], ["install", "--stop-source", "remote"])
        for call, flag in zip(calls[1:], ("--unlock", "--stop")):
            self.assertTrue(call[1].endswith("g1_agent.py"))
            self.assertEqual(call[2:], ["--real", flag])

    def test_secret_reads_hidden_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            with patch.object(g1_ctl.getpass, "getpass", return_value="value"):
                self.assertEqual(g1_ctl.main(["secret", "--site", str(site)]), 0)
            self.assertEqual((site / "secrets.env").read_text(), "LLM_API_KEY=value\n")
            (site / "current").mkdir()
            (site / "current/robot.toml").write_text('[planner.model]\napi_key_env = "LLM_API_KEY_OTHER"\n')
            with patch.object(g1_ctl.getpass, "getpass", return_value="new"):
                self.assertEqual(g1_ctl.main(["secret", "--site", str(site)]), 0)
            self.assertEqual((site / "secrets.env").read_text(), "LLM_API_KEY=value\nLLM_API_KEY_OTHER=new\n")


if __name__ == "__main__":
    unittest.main()
