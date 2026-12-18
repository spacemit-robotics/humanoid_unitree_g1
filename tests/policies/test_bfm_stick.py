#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Check the BFM-Zero gait planner, release-to-stop and return to catalog in MuJoCo."""

import csv
import math

import test_runtime
from test_bfm_zero import check_standby


def check_straight(samples):
    """Measure drift relative to the start pose during eight seconds of forward input."""
    if len(samples) < 2:
        raise RuntimeError("Missing straight walking trace")
    first = samples[0]
    yaw = float(first["yaw"])
    start = float(first["wall_time_s"])
    previous = 0.
    forward = lateral = turn = peak = 0.
    for row in samples:
        elapsed = float(row["wall_time_s"]) - start
        if elapsed > 8:
            break
        if not 0 <= elapsed - previous <= .1:
            raise RuntimeError("Discontinuous straight walking trace")
        previous = elapsed
        dx = float(row["x"]) - float(first["x"])
        dy = float(row["y"]) - float(first["y"])
        forward = dx * math.cos(yaw) + dy * math.sin(yaw)
        lateral = dy * math.cos(yaw) - dx * math.sin(yaw)
        turn = math.remainder(float(row["yaw"]) - yaw, 2 * math.pi)
        peak = max(peak, abs(lateral))
        if not (math.isfinite(forward) and abs(lateral) <= .45 and abs(turn) <= math.radians(22)):
            raise RuntimeError(f"Forward drift {lateral:.3f} m, yaw {math.degrees(turn):.1f} degrees")
    if previous < 7.9 or forward < 3.0:
        raise RuntimeError("Incomplete or too short straight walk")
    print(f"Forward {forward:.3f} m, lateral {lateral:.3f} m (peak {peak:.3f}), yaw {math.degrees(turn):.1f}°")
    if abs(lateral) > min(.35, .10 * forward) or abs(turn) > math.radians(15):
        raise RuntimeError("Excessive final drift or heading error")


def check_steps(path):
    """Check upright tracking and the final half second of each released stick."""
    steps = {}
    with path.open() as stream:
        for row in csv.DictReader(stream):
            index = int(row["step"])
            if 1 <= index <= 4 or index == 7:
                steps.setdefault(index, []).append(row)
    for index in range(1, 5):
        samples = steps.get(index, [])
        if len(samples) < 2 or any(row["mode"] != "bfm_zero" or not float(row["z"]) > 0.5 for row in samples):
            raise RuntimeError(f"Missing or non-upright BFM motion at step {index}")
        if index == 1:
            check_straight(samples)
        end = samples[-1]
        tail = [row for row in samples if float(end["wall_time_s"]) - float(row["wall_time_s"]) <= 0.5]
        if len(tail) < 10:
            raise RuntimeError(f"Insufficient stop samples at step {index}")
        for row in tail:
            if index == 1:
                settled = math.remainder(float(row["yaw"]) - float(samples[0]["yaw"]), 2 * math.pi)
                if not abs(settled) <= math.radians(10):
                    raise RuntimeError("Heading did not settle after straight walking")
            distance = math.hypot(float(row["x"]) - float(end["x"]), float(row["y"]) - float(end["y"]))
            delta = math.remainder(float(row["yaw"]) - float(end["yaw"]), 2 * math.pi)
            if not (distance < 0.1 and abs(delta) < 0.2):
                raise RuntimeError(f"Stick release did not settle at step {index}")
    check_standby(steps.get(7, []))  # The timed arm goal has finished without a cancel command.


def main():
    """The switch client checks displacement direction and planner lifecycle."""
    output = test_runtime.main([
        "--no-lock-memory", "--initial", "bfm_zero", "--policies", "planner:bfm_stick",
        "stick:1,0,0,8", "stick:0,0.75,0,3", "stick:0,0,0.7,3", "stick:-0.75,0,0,3",
        "planner_stop", "action:dance1_subject3_4024", "finished", "stand"])
    check_steps(output / "simulation_state.csv")
    print("PASS BFM-Zero gait directions, stops, catalog and handoff")


if __name__ == "__main__":
    main()
