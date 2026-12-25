#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Exercise continuous G1 operation in a single scene. Supply a stable SONIC v1.1 replay."""

import argparse
import csv
import re
from itertools import groupby
from pathlib import Path

import test_runtime


def rows(path):
    """Read a driver or control trace."""
    with path.open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def check_hands(control):
    """Check attachment in standby, during consecutive commands and across two visits."""
    hands = rows(control / "control_aux_joint.csv")
    targets = [key for key in hands[0] if key.endswith(".target_position")]
    if len(targets) != 14:
        raise RuntimeError("Expected 14 Dex3 targets")
    driver = next(control.parent.glob("g1_launch*/driver.log")).read_text(encoding="utf-8")
    events = re.findall(r"\[MuJoCo\] tool (attached|detached) nu=(\d+) robot_mass=([\d.]+) t=([\d.]+)", driver)
    expected = [("detached", 29)] + [("attached", 43), ("detached", 29)] * 2
    if [(state, int(nu)) for state, nu, _, _ in events] != expected:
        raise RuntimeError(f"Expected two physical tool exchanges, got {events}")
    mass = [float(event[2]) for event in events]
    if not (mass[0] == mass[2] == mass[4] < mass[1] == mass[3]):
        raise RuntimeError(f"Unexpected robot mass during tool exchange: {mass}")
    times = [float(event[3]) for event in events]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise RuntimeError(f"Non-monotonic tool events: {times}")
    # The bare model has no auxiliary feedback, so it produces no hand rows.
    samples = [float(row["device_time_s"]) for row in hands]
    for start, end in ((times[1], times[2]), (times[3], times[4])):
        if not any(start <= t <= end and all(row[key] for key in targets) for t, row in zip(samples, hands)):
            raise RuntimeError("Missing Dex3 targets while attached")
    if any(t < times[1] or times[2] < t < times[3] or t > times[4] for t in samples):
        raise RuntimeError("Unexpected Dex3 feedback from the bare model")
    # A standing replay does not move the drawer. Closing it should return to standby without a chunk.
    hmi = next(control.parent.glob("g1_hmi*/events.log")).read_text(encoding="utf-8")
    if hmi.count("simulation goal close_drawer reached") != 1 or "simulation goal open_drawer reached" in hmi:
        raise RuntimeError("Expected automatic standby only for the already closed drawer")
    chunks = rows(control / "control_brain.csv")
    commands = [key for key, _ in groupby(chunks, key=lambda row: row["instruction_sequence"])]
    if len(commands) != 4 or len(set(commands)) != 4:
        raise RuntimeError("Expected four independent commands, without stale chunks or unsolicited actions")
    print(f"PASS two visits with Dex3 and {len(chunks)} accepted chunks across four instructions")


def main():
    """Use the same operation requests as the web controls."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--scene", choices=("locomanilab",), default="locomanilab")
    args = parser.parse_args()
    steps = [
        "sonic_v1_1", "idle", "action:wave_chest", "finished",
        "planner:gr00t", "wait:9",  # Including planner settle, longer than the first-chunk timeout.
        "planner:gr00t:open_drawer", "wait:2", "planner:gr00t:close_drawer",
        "wait:1", "planner:gr00t:open_drawer", "wait:1", "planner:gr00t:", "wait:2", "planner:gr00t:open_drawer",
        "wait:2", "planner_stop", "idle",
        "planner:bfm_stick", "stick:-0.20,0,0,1.2", "planner_stop", "idle",
        "planner:gr00t", "planner:gr00t:open_drawer", "wait:2", "planner_stop", "idle", "stand",
    ]
    output = test_runtime.main(["--initial", "stand", "--scene", args.scene, "--no-lock-memory",
                                "--vla-replay", str(args.replay), "--policies", *steps])
    check_hands(next((output / "logs").glob("g1_control*")))
    states = rows(output / "simulation_state.csv")
    if any(float(b["device_time_s"]) < float(a["device_time_s"]) for a, b in zip(states, states[1:])):
        raise RuntimeError("Simulation clock reset")
    before = next(row for row in states if row["step"] == str(steps.index("planner:bfm_stick")))
    reentry = steps.index("planner:gr00t:open_drawer", steps.index("planner:bfm_stick"))
    after = next(row for row in states if row["step"] == str(reentry))
    if float(after["x"]) >= float(before["x"]) - 0.15:
        raise RuntimeError("Expected to retain the backwards movement on re-entry")
    print(f"PASS continuous time and position across {len(states)} simulation samples")


if __name__ == "__main__":
    main()
