#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Local G1 navigation client. Can be imported without ROS."""

import argparse
import json
import os
from pathlib import Path
import socket


def default_socket():
    root = os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".ros"
    return str(Path(root) / "g1-navigation.sock")


def request(op, *, socket_path=None, **args):
    """Send one command. A transport timeout does not imply the goal was rejected."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(2.0)
        conn.connect(socket_path or default_socket())
        conn.sendall((json.dumps(dict(op=op, **args)) + "\n").encode())
        with conn.makefile("rb") as stream:
            return json.loads(stream.readline())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket-path", default=default_socket())
    commands = parser.add_subparsers(dest="op", required=True)
    for op in ("list_places", "get_navigation_health"):
        commands.add_parser(op)
    for op in ("navigate_to_place", "get_navigation_status", "cancel_navigation"):
        command = commands.add_parser(op)
        command.add_argument("task_id")
        if op == "navigate_to_place":
            command.add_argument("place")
    try:
        result = request(**vars(parser.parse_args()))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
