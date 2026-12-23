#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Exercise continuous G1 operation in a single scene. Supply a stable SONIC v1.1 replay."""

import argparse
import csv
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
    counts = (sum(bool(row[key]) for key in targets) for row in hands)
    if [count for count, _ in groupby(counts)] != [0, 14, 0, 14, 0]:
        raise RuntimeError("Hands must only attach on entry and detach on exit")
    chunks = rows(control / "control_latent_stream.csv")
    commands = [key for key, _ in groupby(chunks, key=lambda row: row["instruction_sequence"])]
    if len(commands) != 4 or len(set(commands)) != 4:
        raise RuntimeError("Expected four independent commands, without stale chunks or unsolicited actions")
    print(f"PASS two visits with Dex3 and {len(chunks)} accepted chunks across four instructions")


def main():
    """Use the same operation requests as the web controls."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--scene", choices=("kitchen", "office-manipulation"), default="kitchen")
    args = parser.parse_args()
    steps = [
        "sonic_v1_1", "idle", "action:wave_chest", "finished",
        "planner:gr00t", "wait:9",  # Including planner settle, longer than the first-chunk timeout.
        "planner:gr00t:open_fridge", "wait:2", "planner:gr00t:close the fridge door in front of you",
        "wait:1", "planner:gr00t:", "wait:2", "planner:gr00t:close the fridge door in front of you",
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
    after = next(row for row in states if row["step"] == str(steps.index("planner:gr00t:open_drawer")))
    if float(after["x"]) >= float(before["x"]) - 0.15:
        raise RuntimeError("Expected to retain the backwards movement on re-entry")
    print(f"PASS continuous time and position across {len(states)} simulation samples")


if __name__ == "__main__":
    main()
