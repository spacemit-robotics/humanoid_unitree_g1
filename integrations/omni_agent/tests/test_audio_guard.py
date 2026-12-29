# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Exercise the USB audio service with replaceable nodes and a dummy daemon."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import g1_site
from g1_runtime import audio_guard


class AudioGuard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.site = Path(temp.name)
        self.card = self.site / "controlC0"
        self.card.touch()
        self.device = self.site / "usb-SPV"
        self.device.symlink_to(self.card)
        self.ready = self.site / "ready"
        self.command = [
            sys.executable, "-I", audio_guard.__file__, self.device, self.card, sys.executable, "-c",
            "import os, time, pathlib; pathlib.Path('ready').write_text(str(os.getpid())); time.sleep(12)",
        ]

    def start(self):
        process = subprocess.Popen(self.command, cwd=self.site)
        self.addCleanup(process.wait, timeout=5)
        self.addCleanup(process.terminate)
        for _ in range(200):
            if self.ready.exists() and self.ready.stat().st_size:
                return process, int(self.ready.read_text())
            time.sleep(0.02)
        self.fail("dummy daemon did not start")

    def test_replug_same_card_number_and_normal_stop(self):
        process, pid = self.start()
        replacement = self.site / "replacement"
        replacement.touch()
        replacement.replace(self.card)
        self.assertNotEqual(process.wait(timeout=5), 0)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.ready.unlink()
        process, pid = self.start()
        process.terminate()
        self.assertEqual(process.wait(timeout=5), 0)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_missing_or_different_card_never_starts(self):
        self.device.unlink()
        for target in (None, self.site / "controlC1"):
            if target:
                target.touch()
                self.device.symlink_to(target)
            result = subprocess.run(self.command, cwd=self.site, timeout=5, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.ready.exists())

    def test_loss_while_running(self):
        process, _ = self.start()
        self.card.unlink()
        self.assertNotEqual(process.wait(timeout=5), 0)

    def test_optional_drop_in_preserves_site_units(self):
        args = self.site, "/usr/bin/voicekitd", "remote"
        units = g1_site.units(*args, ("usb-SPV", "0"))
        guard = units.pop("g1-usb-audio.conf")
        self.assertEqual(units, g1_site.units(*args))
        # Every character that udev keeps in a device name.
        name = "usb-A:b=c@d#e+f.g_h-00"
        self.assertIn(name, g1_site.units(*args, (name, "1"))["g1-usb-audio.conf"])
        self.assertIn("ExecStart=\nExecStart=", guard)
        self.assertIn(" -I ", guard)
        self.assertIn("audio_guard.py /dev/snd/by-id/usb-SPV /dev/snd/controlC0 /usr/bin/voicekitd --config", guard)
        for device in (("usb-../a", "0"), ("usb-foo%h", "1"), ("usb-SPV", "0\nExecStart=bad")):
            with self.assertRaises(ValueError):
                g1_site.units(*args, device)
