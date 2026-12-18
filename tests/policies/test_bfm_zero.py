#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Exercise BFM goal reaching in a private MuJoCo run and check the measured poses."""
import argparse
import csv
import math
from datetime import datetime
from pathlib import Path

import test_runtime
import yaml


def check_standby(rows):
    """Check the last settled samples, so a brief upright transition cannot pass."""
    if len(rows) < 30:
        raise RuntimeError("Missing BFM-Zero standby samples")
    for row in rows[-30:]:
        arms_down = all(abs(float(row[f"{side}_shoulder_roll_joint"])) < .45
                        and .4 < float(row[f"{side}_elbow_joint"]) < 1.25 for side in ("left", "right"))
        up = math.cos(float(row["roll"])) * math.cos(float(row["pitch"]))
        if not (row["mode"] == "bfm_zero" and float(row["z"]) > .62 and up > math.cos(.35) and arms_down):
            raise RuntimeError(f"Expected upright BFM-Zero with relaxed arms at {row['device_time_s']} s")


def main():
    """Use the normal machine configuration and operator API."""
    parser = argparse.ArgumentParser(description=__doc__)
    machine = Path(__file__).resolve().parents[2]
    actions = yaml.safe_load((machine / "config/g1.yaml").read_text())["bfm_zero_actions"]["actions"]
    # Only these poses have the low-pelvis phase checked by this regression.
    goals = {k: k for k in ("ground_goal", "walk3_subject3_9044", "fallAndGetUp1_subject4_3350",
                            "fallAndGetUp1_subject4_2230", "fallAndGetUp1_subject4_2193")}
    goals.update({actions[k]["display_name"].split("（")[0]: k for k in list(goals)})
    parser.add_argument("--goal", default="ground_goal", choices=goals, help="地面姿态的中文名或动作 ID")
    parser.add_argument("--viewer", action="store_true")
    args = parser.parse_args()
    goal = goals[args.goal]
    output = test_runtime.main((["--viewer"] if args.viewer else []) + [
        "--no-lock-memory", "--initial", "bfm_zero", "--policies", f"action:{goal}",
        "wait:4", "cancel", "wait:7"])
    with (output / "simulation_state.csv").open() as stream:
        samples = list(csv.DictReader(stream))
    hmi_log, = (output / "logs").glob("g1_hmi_*/events.log")
    events = hmi_log.read_text().splitlines()

    def event_time(text):
        line, = [line for line in events if text in line]
        return datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S.%f").timestamp()

    start, cancel = event_time(" interaction session="), event_time(" cancel session=")
    stop = event_time(" target=POWER_OFF")
    check_standby([row for row in samples if float(row["wall_time_s"]) < start])
    low = 0
    seen_ground = False
    for row in samples:
        timestamp = float(row["wall_time_s"])
        tilt = math.acos(max(-1., min(1., math.cos(float(row["roll"])) * math.cos(float(row["pitch"])))))
        height = float(row["z"])
        low_pose = (height < .38 and tilt > .65) if goal == "ground_goal" else height < .55
        low = low + 1 if start <= timestamp < cancel and low_pose else 0
        seen_ground |= low >= 30
    if not seen_ground:
        raise RuntimeError("No measured ground pose")
    check_standby([row for row in samples if cancel <= float(row["wall_time_s"]) < stop])
    print(f"PASS natural standby -> {args.goal} -> natural standby")


if __name__ == "__main__":
    main()
