#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check the configuration that the PICO launcher hands to pico_runtime."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

LAUNCHER = Path(__file__).resolve().parents[2] / "scripts/run_pico_g1.sh"
FAKE_RUNTIME = r'''#!/usr/bin/env python3
import json
import sys

print(json.dumps(sys.argv[1:]))
'''


class PicoLauncherTest(unittest.TestCase):
    """Use the real launcher with a runtime that only reports its arguments."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="g1_pico_launcher_")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.state = self.root / "state/humanoid-operator/g1"
        runtime = self.root / "output/staging/bin/pico_runtime"
        runtime.parent.mkdir(parents=True)
        runtime.write_text(FAKE_RUNTIME, encoding="utf-8")
        runtime.chmod(0o755)

    def write(self, name, **settings):
        config = self.root / name
        config.parent.mkdir(exist_ok=True)
        config.write_text(yaml.safe_dump(settings), encoding="utf-8")
        return config

    def launch(self, config, *arguments):
        return subprocess.run(  # noqa: S603
            ["bash", str(LAUNCHER), *arguments],
            env=dict(os.environ, SDK_ROOT=str(self.root), G1_CONFIG=str(config),
                     XDG_STATE_HOME=str(self.root / "state")),
            capture_output=True, check=False, text=True, timeout=10)

    def start(self, config, *arguments):
        result = self.launch(config, *arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        copy, *passed = json.loads(result.stdout)
        self.assertEqual(passed, list(arguments))
        return Path(copy)

    def test_copy_names_pico_and_keeps_the_other_settings(self):
        config = self.write(
            "config/g1.yaml", brain_runtime={"source": "gr00t", "planner": "gr00t"},
            logging={"directory": "../log", "artifacts": ["model.onnx"]}, note="遥操")
        before = config.read_bytes()
        copy = self.start(config, "--replay", "a b.jsonl")
        self.assertEqual(yaml.safe_load(copy.read_text(encoding="utf-8")), {
            "brain_runtime": {"source": "pico", "planner": "pico_teleop"},
            "logging": {"directory": str(self.root / "log"),
                        "artifacts": [str(self.root / "config/model.onnx")]},
            "note": "遥操"})
        self.assertEqual(config.read_bytes(), before)

    def test_direct_connection_arguments_are_forwarded(self):
        self.start(self.write("g1.yaml"), "--listen", "192.0.2.1", "--peer", "192.0.2.2",
                   "--device", "PA7")

    def test_configurations_do_not_share_a_copy(self):
        copies = {name: self.start(self.write(name, note=name)) for name in ("a.yaml", "b.yaml")}
        for name, copy in copies.items():
            self.assertEqual(yaml.safe_load(copy.read_text(encoding="utf-8"))["note"], name)

    def test_restart_leaves_the_file_that_is_being_read(self):
        with self.start(self.write("g1.yaml", note="first")).open(encoding="utf-8") as reading:
            copy = self.start(self.write("g1.yaml", note="second"))
            self.assertEqual(yaml.safe_load(reading)["note"], "first")
        self.assertEqual(yaml.safe_load(copy.read_text(encoding="utf-8"))["note"], "second")
        self.assertEqual(list(self.state.iterdir()), [copy])

    def test_missing_configuration_starts_nothing(self):
        result = self.launch(self.root / "missing.yaml")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
