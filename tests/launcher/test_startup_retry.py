#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Exercise startup retries with fake processes; never open hardware devices."""

import os
import platform
import re
import shutil
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import yaml

PACKAGE = Path(__file__).resolve().parents[2]
FAKE_RUNTIME = r'''#!/usr/bin/env python3
import fcntl
import os
from pathlib import Path
import signal
import sys
import time

root = Path(os.environ["SDK_ROOT"])
name = Path(sys.argv[0]).name
case = os.environ["TEST_CASE"]
signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
if name == "pgrep":
    sys.exit(1)
if name == "hmi_tui":
    teleop = root / "teleop"
    phase = (teleop.read_text() or "WARMING") if teleop.exists() else "READY"
    print("robot=g1 state=POWER_OFF online=1 planner=pico_teleop:" + phase)
    sys.exit(0)
if name == "run_driver_g1.sh":
    count_file = root / "attempts"
    count = int(count_file.read_text()) + 1 if count_file.exists() else 1
    count_file.write_text(str(count))
    if case == "startup_fatal":
        sys.exit(1)
    if case == "always_unavailable" or (case == "retry" and count == 1):
        sys.exit(75)
    (root / "hardware.ready").touch()
    if case == "runtime_failure":
        while not (root / "fail_runtime").exists():
            time.sleep(0.02)
        sys.exit(75)
elif name == "run_control_g1.sh":
    ready_fd = int(os.environ["HUMANOID_STARTUP_READY_FD"])
    fcntl.fcntl(ready_fd, fcntl.F_SETFL, fcntl.fcntl(ready_fd, fcntl.F_GETFL) | os.O_NONBLOCK)
    while not (root / "hardware.ready").exists():
        time.sleep(0.02)
    print("[control][INFO] driver state stream ready", flush=True)
    if case == "delayed_ready":
        while not (root / "allow_ready").exists():
            time.sleep(0.02)
    os.write(ready_fd, b"ready\n")
elif name == "run_hmi_g1.sh" and case == "hmi_failure":
    sys.exit(1)
elif name == "run_pico_g1.sh":
    with (root / "pico.started").open("a") as started:
        started.write(" ".join(sys.argv[1:]) + "\n")
    if case == "pico_failure":
        sys.exit(1)
elif name == "hmi_gamepad":
    (root / "gamepad.started").touch()
    sys.exit(24)
elif name == "operator_audio":
    (root / "audio.started").touch()
    sys.exit(23)
while True:
    time.sleep(0.1)
'''


class StartupTest(unittest.TestCase):
    """Only pre-command-loop driver failures may retry within the time budget."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="g1_startup_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        binary = self.root / "output/staging/bin"
        binary.mkdir(parents=True)
        shutil.copyfile(PACKAGE.parent / "humanoid_common/scripts/humanoid_logs.py",
                        binary / "humanoid_logs.py")
        for name in ("run_driver_g1.sh", "run_control_g1.sh", "run_hmi_g1.sh", "hmi_tui", "pgrep",
                     "operator_audio", "hmi_gamepad"):
            path = binary / name
            path.write_text(FAKE_RUNTIME, encoding="utf-8")
            path.chmod(0o755)
        for name in ("driver_runtime", "control_runtime", "hmi_runtime"):
            (binary / name).symlink_to("/bin/true")
        self.config = self.root / "test.yaml"
        self.config.write_text("robot_base:\n  name: g1\nlogging:\n  directory: logs\n",
                               encoding="utf-8")
        self.log_path = self.root / "launcher.log"
        self.log = self.log_path.open("w", encoding="utf-8")
        self.addCleanup(self.log.close)
        self.process = None
        self.addCleanup(self.stop)

    def start(self, case, timeout=12, mode="--real"):
        environment = dict(os.environ, SDK_ROOT=str(self.root), G1_CONFIG=str(self.config),
                           XDG_STATE_HOME=str(self.root / "state"), TEST_CASE=case,
                           G1_STARTUP_TIMEOUT_S=str(timeout),
                           PATH=str(self.root / "output/staging/bin") + os.pathsep + os.environ["PATH"])
        self.process = subprocess.Popen(  # noqa: S603
            ["bash", str(PACKAGE / "scripts/run_g1.sh"), mode, "--no-tui"],
            env=environment, stdin=subprocess.DEVNULL, stdout=self.log,
            stderr=subprocess.STDOUT, start_new_session=True)

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            self.process.wait(timeout=10)

    def wait_for(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        self.fail(self.log_path.read_text(encoding="utf-8"))

    def ready(self):
        return "三个核心进程已就绪" in self.log_path.read_text(encoding="utf-8")

    def attempts(self):
        return int((self.root / "attempts").read_text(encoding="utf-8"))

    def test_k3_default_control(self):
        config = PACKAGE / "config/g1.yaml"
        binary = self.root / "output/staging/bin"
        (binary / "control_runtime").unlink()
        (binary / "control_runtime").write_text('#!/bin/bash\necho "$1 $OMP_NUM_THREADS $GOMP_CPU_AFFINITY"\n')
        (binary / "control_runtime").chmod(0o755)
        (binary / "uname").write_text("#!/bin/bash\necho riscv64\n")
        (binary / "uname").chmod(0o755)
        environment = {"PATH": f"{binary}:{os.environ['PATH']}", "SDK_ROOT": str(self.root),
                       "G1_CONFIG": str(config)}
        result = subprocess.check_output(  # noqa: S603
            ["bash", str(PACKAGE / "scripts/run_control_g1.sh")], env=environment, text=True)
        self.assertEqual(result.strip(), f"{config} 2 7 4")

    @unittest.skipUnless(platform.machine() == "x86_64", "PC simulation only")
    def test_pc_simulation_keeps_the_hardware_config(self):
        config = yaml.safe_load((PACKAGE / "config/g1.yaml").read_text())
        config["logging"]["directory"] = "logs"
        self.config.write_text(yaml.safe_dump(config))
        original = self.config.read_bytes()
        self.assertFalse((self.root / "state").exists())
        self.start("pc_sim", mode="--sim")
        self.wait_for(self.ready)
        simulated = yaml.safe_load((self.root / "state/humanoid-operator/g1/g1-sim.yaml").read_text())
        bfm = simulated["rl_policy"]["onnx_infer"]["policies"]["bfm_zero"]
        self.assertEqual(bfm["model_path"], "policy/bfm_zero/FBcprAuxModel.onnx")
        self.assertEqual(bfm["runtime"]["threads"], 2)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(simulated["whole_body"]["config_file"], str(self.root / "g1_hardware.yaml"))

    def test_initialization_failure_retries(self):
        self.start("retry")
        self.wait_for(self.ready)
        self.assertEqual(self.attempts(), 2)
        self.assertIsNone(self.process.poll())

    def test_online_is_not_hardware_ready(self):
        self.start("delayed_ready")
        self.wait_for(lambda: (self.root / "hardware.ready").exists())
        time.sleep(0.5)
        self.assertFalse(self.ready())
        self.assertFalse((self.root / "audio.started").exists())
        self.assertFalse((self.root / "gamepad.started").exists())
        fdinfo = Path(f"/proc/{self.process.pid}/fdinfo/8").read_text()
        flags = int(re.search(r"flags:\s+([0-7]+)", fdinfo).group(1), 8)
        self.assertFalse(flags & os.O_NONBLOCK, "Child must not change launcher's read flags")
        self.assertNotIn("read:", self.log_path.read_text(encoding="utf-8"))
        (self.root / "allow_ready").touch()
        self.wait_for(self.ready)
        self.wait_for(lambda: (self.root / "audio.started").exists())
        self.wait_for(lambda: (self.root / "gamepad.started").exists())
        time.sleep(0.3)
        self.assertIsNone(self.process.poll(), "Optional client failure must not terminate core processes")

    def install_pico(self):
        """Install the starter and return the file that a started process writes."""
        binary = self.root / "output/staging/bin"
        shutil.copy(PACKAGE / "scripts/start_pico_on_demand.py", binary)
        (binary / "pico_runtime").symlink_to("/bin/true")
        fake = binary / "run_pico_g1.sh"
        fake.write_text(FAKE_RUNTIME, encoding="utf-8")
        fake.chmod(0o755)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        with self.config.open("a", encoding="utf-8") as config:
            config.write(f'pico_runtime:\n  action_endpoint: "tcp://127.0.0.1:{self.port}"\n')
        return self.root / "pico.started"

    def test_pico_started_by_hand_is_not_replaced_during_the_run(self):
        started = self.install_pico()
        with socket.socket() as manual:
            manual.bind(("127.0.0.1", self.port))
            manual.listen()
            self.start("teleop")
            self.wait_for(self.ready)
            (self.root / "teleop").touch()
            time.sleep(2)
        time.sleep(2)
        self.assertFalse(started.exists())
        (self.root / "teleop").unlink()
        time.sleep(1.5)
        (self.root / "teleop").touch()
        self.wait_for(started.exists)

    def test_new_run_is_noticed_without_its_pause(self):
        started = self.install_pico()
        teleop = self.root / "teleop"
        with socket.socket() as manual:
            manual.bind(("127.0.0.1", self.port))
            manual.listen()
            teleop.write_text("RUNNING")
            self.start("teleop")
            self.wait_for(self.ready)
            time.sleep(2)
        self.assertFalse(started.exists())
        (self.root / "next").write_text("WARMING")
        (self.root / "next").replace(teleop)
        self.wait_for(started.exists)

    def test_retry_leaves_the_port_to_a_manual_start(self):
        started = self.install_pico()
        (self.root / "teleop").touch()
        self.start("pico_failure")
        self.wait_for(started.exists)
        with socket.socket() as manual:
            manual.bind(("127.0.0.1", self.port))
            manual.listen()
            time.sleep(7)
        self.assertEqual(started.read_text(), "\n")

    def test_automatic_start_can_be_switched_off(self):
        started = self.install_pico()
        (self.root / "teleop").touch()
        with mock.patch.dict(os.environ, G1_PICO_AUTOSTART="no"):
            self.start("teleop")
        self.wait_for(self.ready)
        time.sleep(2)
        self.assertFalse(started.exists())

    def test_configuration_without_pico_starts_no_helper(self):
        result = subprocess.run(  # noqa: S603
            [str(PACKAGE / "scripts/start_pico_on_demand.py"), "--connection", "unused"],
            env=dict(os.environ, G1_CONFIG=str(self.config)), capture_output=True, check=False, text=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_selecting_the_teleoperation_starts_pico_once(self):
        binary = self.root / "output/staging/bin"
        started = self.install_pico()
        with mock.patch.dict(os.environ, G1_PICO_ARGS="--listen 192.0.2.1 --peer 192.0.2.2"):
            self.start("teleop")
        self.wait_for(self.ready)
        time.sleep(1.5)
        self.assertFalse(started.exists())
        (self.root / "teleop").touch()
        self.wait_for(started.exists)
        (self.root / "teleop").unlink()
        time.sleep(1)
        (self.root / "teleop").touch()
        time.sleep(1.5)
        self.assertEqual(started.read_text(), "--listen 192.0.2.1 --peer 192.0.2.2\n")
        begin = time.monotonic()
        self.stop()
        self.assertLess(time.monotonic() - begin, 3)
        left = subprocess.run(["/usr/bin/pgrep", "-f", str(binary)],  # noqa: S603
                              capture_output=True, check=False, text=True)
        self.assertEqual(left.stdout, "")

    def test_runtime_failure_never_retries(self):
        self.start("runtime_failure")
        self.wait_for(self.ready)
        (self.root / "fail_runtime").touch()
        self.assertEqual(self.process.wait(timeout=10), 1)
        self.assertEqual(self.attempts(), 1)

    def test_permanent_unavailable_is_bounded(self):
        self.start("always_unavailable", timeout=5)
        self.assertEqual(self.process.wait(timeout=10), 1)
        self.assertGreaterEqual(self.attempts(), 2)
        self.assertFalse(self.ready())

    def test_normal_startup_error_never_retries(self):
        self.start("startup_fatal")
        self.assertEqual(self.process.wait(timeout=10), 1)
        self.assertEqual(self.attempts(), 1)

    def test_hmi_failure_never_retries(self):
        self.start("hmi_failure")
        self.assertEqual(self.process.wait(timeout=10), 1)
        self.assertEqual(self.attempts(), 1)

    def test_interrupt_cancels_pending_retry(self):
        self.start("always_unavailable")
        self.wait_for(lambda: "2 秒后重试" in self.log_path.read_text(encoding="utf-8"))
        self.stop()
        self.assertEqual(self.process.returncode, 130)
        self.assertEqual(self.attempts(), 1)


if __name__ == "__main__":
    unittest.main()
