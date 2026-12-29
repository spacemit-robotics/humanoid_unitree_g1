# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Run the official strict profile with the installed Omni Agent wheel."""

from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(find_spec("omni_agent"), "requires the SDK Omni Agent wheel")
class Contract(unittest.TestCase):
    def test_body(self):
        self.check_profile("conformance.toml", 29)

    def test_navigation(self):
        self.check_profile("conformance_navigation.toml", 32)

    def check_profile(self, name, passed):
        tests = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            base = Path(tmp)
            profile = (tests / name).read_text()
            (base / "profile.toml").write_text(profile.replace('"python3"', json.dumps(sys.executable)))
            paths = [tests, tests.parent, *(Path(p).resolve() for p in sys.path if p)]
            result = subprocess.run(
                [sys.executable, "-m", "omni_agent", "conformance", "body", "--strict",
                 "--profile", "profile.toml", "--log-dir", "logs", "--json", "report.json"],
                env=dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, paths))),
                cwd=base, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240,
            )
            self.assertEqual(result.returncode, 0, result.stdout)
            report = json.loads((base / "report.json").read_text())
            self.assertEqual(sum(r["outcome"] == "pass" for r in report), passed)
