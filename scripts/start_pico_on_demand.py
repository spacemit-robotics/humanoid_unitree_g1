#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Start pico_runtime once the operator starts the PICO planner.

It keeps running afterwards, so the headset stays connected for the next run. It ends with this process.
A pico_runtime that was started by hand is left alone, and when it ends during a run, nothing takes its place
before the operator starts the planner again. This process only reads the status.
"""
import argparse
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import time

import yaml

BIN = Path(__file__).resolve().parent
# It is WARMING until the first pose arrives. READY means that a run has ended.
WAITING = re.compile(r" planner=pico_teleop:(LOADING|WARMING|GENERATING|RUNNING)(\s|$)")
RETRY_S = 5.0


def pose_address(config):
    """Address that pico_runtime binds, or None without it. Another robot or test here uses a different one."""
    settings = yaml.safe_load(Path(config).read_text(encoding="utf-8"))
    if "pico_runtime" not in settings:
        return None
    host, port = settings["pico_runtime"]["action_endpoint"].removeprefix("tcp://").rsplit(":", 1)
    return "" if host == "*" else host, int(port)


def in_use(address):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(address)
        except OSError:
            return True
    return False


def selected(connection):
    """Phase of the running planner, "" if it does not run, or None if the status is not available."""
    try:
        status = subprocess.run([str(BIN / "hmi_tui"), "--connection", connection, "--status"],  # noqa: S603
                                capture_output=True, check=False, text=True, timeout=3)
    except subprocess.TimeoutExpired:
        return None
    if status.returncode != 0:
        return None
    running = WAITING.search(status.stdout)
    return running[1] if running else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", required=True)
    connection = parser.parse_args().connection
    address = pose_address(os.environ["G1_CONFIG"])
    if address is None:
        return
    arguments = shlex.split(os.environ.get("G1_PICO_ARGS", ""))
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(0))
    os.nice(10)
    pico = None
    retry_at = 0.0
    by_hand = None  # Who sends the poses of this run; None between runs.
    following = False
    try:
        while True:
            if pico is not None and pico.poll() is not None:
                print(f"pico_runtime 已退出（{pico.returncode}）", flush=True)
                pico = None
                retry_at = time.monotonic() + RETRY_S
            phase = selected(connection)
            # Waiting again after RUNNING is a new run, even if the end of the last one was not seen.
            if phase == "" or (following and phase in ("LOADING", "WARMING")):
                by_hand = None
            if phase is not None:
                following = phase == "RUNNING"
            if phase and not by_hand and pico is None and time.monotonic() >= retry_at:
                by_hand = in_use(address)
                if not by_hand:
                    print("已选择遥操，启动 pico_runtime", flush=True)
                    pico = subprocess.Popen([str(BIN / "run_pico_g1.sh"), *arguments],  # noqa: S603
                                            stdin=subprocess.DEVNULL)
            time.sleep(0.5)
    finally:
        if pico is not None and pico.poll() is None:
            pico.send_signal(signal.SIGINT)
            try:
                pico.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pico.kill()


if __name__ == "__main__":
    main()
