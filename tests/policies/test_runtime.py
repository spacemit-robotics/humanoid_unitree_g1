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


def unused_ports(count):
    """Pick unused TCP ports below the ephemeral range.

    Their owners bind them seconds later; a port from the ephemeral range could be taken
    by an outgoing connection in the meantime.
    """
    ports = []
    # Consecutive test processes should not start probing the same block.
    candidate = (os.getpid() * 31) % 10000
    for _ in range(10000):
        candidate = (candidate + 1) % 10000
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 20000 + candidate))
            except OSError:
                continue
        ports.append(20000 + candidate)
        if len(ports) == count:
            return ports
    raise RuntimeError("No free ports for private simulation")


def isolate_endpoints(config):
    """Keep both ends of every local simulation stream on the same private port."""
    bindings = []

    def collect(node):
        if isinstance(node, list):
            for item in node:
                collect(item)
        elif isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, str) and value.startswith(("tcp://127.0.0.1:", "tcp://*:")):
                    bindings.append((node, key, value.rsplit(":", 1)[1]))
                else:
                    collect(value)

    collect(config)
    originals = sorted({port for _, _, port in bindings})
    operator, preview, *ports = unused_ports(len(originals) + 2)
    config["operator_service"]["port"] = operator
    config["operator_service"]["camera_preview"]["port"] = preview
    remap = dict(zip(originals, ports))
    for node, key, port in bindings:
        node[key] = f"tcp://127.0.0.1:{remap[port]}"


def main(argv=None):
    """Generate a private simulation configuration and exercise the operator API."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--viewer", action="store_true")
    parser.add_argument("--policy-trace", action="store_true", help="Record model inputs and applied targets")
    parser.add_argument("--initial", help="Initial mode; defaults to the machine configuration")
    parser.add_argument("--scene", help="Scene option (e.g. kitchen or lml=TASK) or XML name in resources/xml")
    parser.add_argument("--transition-duration", type=float, help="Override live handoff duration for comparison")
    parser.add_argument("--idle-policy", help="Override action-mode standby policy in the test copy")
    parser.add_argument("--no-lock-memory", action="store_true",
                        help="Disable thread memory locking in the test copy (hosts with a low RLIMIT_MEMLOCK)")
    machine = Path(__file__).resolve().parents[2]
    brains = parser.add_mutually_exclusive_group()
    brains.add_argument("--vla-replay", type=Path,
                        help="Start vla_runtime replaying the action chunks of this NPZ file")
    brains.add_argument("--pico-replay", type=Path,
                        help="Start pico_runtime replaying the headset recording of this JSONL file")
    parser.add_argument("--vla-replay-latency", type=float, default=400.0,
                        help="Inference time reported for every replayed chunk, in milliseconds")
    parser.add_argument("--policies", nargs="*", default=["stand", "walk_mjlab", "walk_rlgym", "walk_mjlab"])
    args = parser.parse_args(argv)
    if args.vla_replay and not args.vla_replay.is_file():
        parser.error("--vla-replay must name an existing NPZ file")
    if args.pico_replay and not args.pico_replay.is_file():
        parser.error("--pico-replay must name an existing JSONL file")
    sdk = machine.parents[2]
    build = sdk / "output/build/g1_policy_tests"
    subprocess.run(["cmake", "-S", str(Path(__file__).parent), "-B", str(build)], check=True)
    subprocess.run(["cmake", "--build", str(build), "-j4"], check=True)
    output = sdk / "output" / f"g1_policy_sim_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}"
    output.mkdir(exist_ok=False)
    config = yaml.safe_load(Path(os.environ.get("G1_CONFIG", machine / "config/g1.yaml")).read_text())
    args.initial = args.initial or config["rl_policy"]["onnx_infer"]["default_policy"]
    available = config["rl_policy"]["onnx_infer"]["policy_names"]
    if args.initial not in available:
        parser.error("Select a configured initial policy")
    # Catalog actions that a planner carries out start as slowly as the planner itself.
    planner_actions = {f"action:{name}" for catalog in config.values()
                       if isinstance(catalog, dict) and "action_names" in catalog
                       for name, action in catalog["actions"].items() if "planner" in action}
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
        elif step.startswith("planner:") or step in planner_actions:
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
    scenes = ("stairs", "office", "locomanilab", "parkour", "dex3", "kitchen")
    scene_option = args.scene and (args.scene in scenes or args.scene.startswith("lml="))
    if args.scene and not scene_option:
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
    isolate_endpoints(config)
    config_path = output / "sim.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    connection = output / "state/humanoid-operator/g1/connection.json"
    environment = dict(os.environ, SDK_ROOT=str(sdk), G1_CONFIG=str(config_path),
                       XDG_STATE_HOME=str(output / "state"),
                       G1_PICO_AUTOSTART="no")  # Only the recording may move the robot.
    print(f"Simulation logs: {output}", flush=True)
    launcher = [str(sdk / "output/staging/bin/run_g1.sh"), "--sim", "--no-tui"]
    if scene_option:
        launcher.append(f"--{args.scene}")
    brain_command = None
    if args.vla_replay:
        brain_command = ["run_vla_g1.sh", "--replay", str(args.vla_replay.resolve()),
                         "--replay-latency", str(args.vla_replay_latency)]
    elif args.pico_replay:
        brain_command = ["run_pico_g1.sh", "--replay", str(args.pico_replay.resolve())]
    brain = None
    brain_log_name = "pico.log" if args.pico_replay else "vla.log"
    with (output / "launcher.log").open("wb") as log, (output / brain_log_name).open("wb") as brain_log:
        process = subprocess.Popen(  # noqa: S603
            launcher, env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline = time.monotonic() + 65
            while not connection.exists():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Simulation did not start; inspect launcher.log")
                time.sleep(0.1)
            if brain_command:
                brain = subprocess.Popen(  # noqa: S603
                    [str(sdk / "output/staging/bin" / brain_command[0]), *brain_command[1:]],
                    env=environment, stdout=brain_log, stderr=subprocess.STDOUT)
            subprocess.run(  # noqa: S603
                [str(build / "test_switch_client"), str(config_path), str(connection), *args.policies],
                env=environment, check=True,
                timeout=60 + (config["hmi"]["request_timeout"] + 10) * len(args.policies) + extra_time)
            # The process may still run, or have ended with 0 after the last recorded frame.
            if brain and brain.poll():
                raise RuntimeError(f"The replay process failed; inspect {brain_log_name}")
        finally:
            if brain and brain.poll() is None:
                brain.send_signal(signal.SIGINT)
                try:
                    brain.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    brain.kill()
                    brain.wait()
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
