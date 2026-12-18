#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Run the real three-process stack in isolated MuJoCo simulation, without opening devices."""

import argparse
from datetime import datetime
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import time

import yaml


def main(argv=None):
    """Generate a private simulation configuration and exercise the operator API."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--viewer", action="store_true")
    parser.add_argument("--policy-trace", action="store_true", help="Record model inputs and applied targets")
    parser.add_argument("--initial", help="Initial mode; defaults to the machine configuration")
    parser.add_argument("--scene", help="Select an XML scene from the machine's resources/xml directory")
    parser.add_argument("--transition-duration", type=float, help="Override live handoff duration for comparison")
    parser.add_argument("--idle-policy", help="Override action-mode standby policy in the test copy")
    parser.add_argument("--no-lock-memory", action="store_true",
                        help="Disable thread memory locking in the test copy (hosts with a low RLIMIT_MEMLOCK)")
    parser.add_argument("--policies", nargs="*", default=["stand", "walk_mjlab", "walk_rlgym", "walk_mjlab"])
    args = parser.parse_args(argv)
    machine = Path(__file__).resolve().parents[2]
    sdk = machine.parents[2]
    profile = os.environ.get("G1_BFM_ZERO_K3")
    if profile and os.environ.get("G1_CONFIG"):
        parser.error("G1_BFM_ZERO_K3 and G1_CONFIG are mutually exclusive")
    source = Path(profile) / "g1.yaml" if profile else Path(os.environ.get("G1_CONFIG") or machine / "config/g1.yaml")
    config = yaml.safe_load(source.read_text())
    build = sdk / "output/build/g1_policy_tests"
    subprocess.run(["cmake", "-S", str(Path(__file__).parent), "-B", str(build)], check=True)
    subprocess.run(["cmake", "--build", str(build), "-j4"], check=True)
    output = sdk / "output" / f"g1_policy_sim_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}"
    output.mkdir(exist_ok=False)
    args.initial = args.initial or config["rl_policy"]["onnx_infer"]["default_policy"]
    available = config["rl_policy"]["onnx_infer"]["policy_names"]
    if args.initial not in available:
        parser.error("Select a configured initial policy")
    extra_time = 0
    for step in args.policies:
        if step.startswith(("velocity:", "stick:", "drive:")):
            try:
                values = [float(value) for value in step.split(":", 1)[1].split(",")]
            except ValueError:
                parser.error("Velocity values must be finite numbers")
            if len(values) != 4 or not all(math.isfinite(value) for value in values) or not 0 < values[3] <= 60:
                parser.error("Velocity must be vx,vy,wz,seconds (0 < seconds <= 60)")
            extra_time += values[3] + 3
        elif step.startswith("wait:"):
            seconds = float(step[5:])
            if not 0 <= seconds <= 300:
                parser.error("Wait must be between 0 and 300 seconds")
            extra_time += seconds
        elif step.startswith("planner:"):
            extra_time += 183  # Background model load and warm-up, then a settle period.
        elif step == "planner_stop":
            extra_time += 33
        elif (step not in available
              and step not in ("reference", "cancel", "idle", "finished", "preset:fast", "preset:slow")
              and not step.startswith("action:")):
            parser.error("Steps must be modes, reference, action:ID, cancel, idle, finished, wait:SECONDS, "
                         "velocity, planner:ID or planner_stop")
    config["robot_base"]["robot_dir"] = str(machine)
    config["driver"]["backend"] = "mujoco"
    config["simulation"]["mujoco"]["viewer"] = args.viewer
    if args.scene:
        if (Path(args.scene).name != args.scene or not args.scene.endswith(".xml")
                or not (machine / "resources/xml" / args.scene).is_file()):
            parser.error("Select a scene from resources/xml")
        config["simulation"]["mujoco"]["scene_xml"] = args.scene
    config["rl_policy"]["onnx_infer"]["default_policy"] = args.initial
    if args.idle_policy:
        definitions = config["rl_policy"]["onnx_infer"]["policies"]
        if args.idle_policy not in definitions or "policy_actions" in definitions[args.idle_policy]:
            parser.error("Standby override must name an ordinary policy")
        for policy in definitions.values():
            if "policy_actions" in policy:
                policy["policy_actions"]["idle_policy"] = args.idle_policy
    if args.transition_duration is not None:
        if args.transition_duration < 0:
            parser.error("Transition duration must be nonnegative")
        for policy in config["rl_policy"]["onnx_infer"]["policies"].values():
            policy["policy_switch"] = {"transition_duration": args.transition_duration}
    if args.no_lock_memory:
        for thread in config["robot_base"]["threads"].values():
            thread["lock_memory"] = False
    config["transport"]["type"] = "shm"
    config["transport"]["shm"]["prefix"] = f"g1_policy_test_{os.getpid()}_{time.time_ns():x}"
    config["logging"]["directory"] = str(output / "logs")
    config["logging"]["blackbox"]["enabled"] = False
    config["logging"]["telemetry"]["policy_enabled"] = args.policy_trace
    config["operator_gamepad"]["enabled"] = False
    config["audio_prompts"]["enabled"] = False
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        config["operator_service"]["port"] = probe.getsockname()[1]
    environment = dict(os.environ, SDK_ROOT=str(sdk), XDG_STATE_HOME=str(output / "state"))
    if profile:
        # Keep the SDK launcher's K3 path, including its control-only OpenMP settings.
        for name in ("tiled.onnx", "libonnxruntime_spacemit_cpu_ops.so"):
            (output / name).symlink_to((source.parent / name).resolve(strict=True))
        config_path = output / "g1.yaml"
        environment["G1_BFM_ZERO_K3"] = str(output)
    else:
        config_path = output / "sim.yaml"
        environment["G1_CONFIG"] = str(config_path)
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    connection = output / "state/humanoid-operator/g1/connection.json"
    print(f"Simulation logs: {output}", flush=True)
    with (output / "launcher.log").open("wb") as log:
        process = subprocess.Popen(  # noqa: S603
            [str(sdk / "output/staging/bin/run_g1.sh"), "--sim", "--no-tui"],
            env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline = time.monotonic() + 65
            while not connection.exists():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Simulation did not start; inspect launcher.log")
                time.sleep(0.1)
            subprocess.run(  # noqa: S603
                [str(build / "test_switch_client"), str(config_path), str(connection), *args.policies],
                env=environment, check=True,
                timeout=60 + (config["hmi"]["request_timeout"] + 10) * len(args.policies) + extra_time)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
    return output


if __name__ == "__main__":
    main()
