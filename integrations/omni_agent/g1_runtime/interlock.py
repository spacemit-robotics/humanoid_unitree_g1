# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Fail closed on restart even if recording the last stop failed."""

import asyncio
import json
import os
import tempfile
import threading
from pathlib import Path

from .operator import Rejected


def sync_directory(root):
    fd = os.open(root, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def take_permit(root):
    permit = root / "unlocked"
    if not permit.exists() or permit.read_bytes() != b"ready\n":
        raise Rejected("首次启动、停止或异常退出后，请检查机器人并单独执行 --unlock")
    permit.unlink()
    sync_directory(root)


class StopRecord:
    """Write independently of motion cleanup. The record itself never grants a permit."""

    def __init__(self, root):
        self.root = root
        self.saved = threading.Event()

    def save(self, latch):
        try:
            with tempfile.TemporaryDirectory(dir=self.root) as folder:
                path = Path(folder) / "stop.json"
                with path.open("x") as output:
                    json.dump(latch, output)
                    output.flush()
                    os.fsync(output.fileno())
                path.replace(self.root / "last-stop.json")
                sync_directory(self.root)
                self.saved.set()
        except OSError:
            # A failed write is reported to the requester. No permit survives the startup barrier.
            return

    def start(self, latch):
        try:
            threading.Thread(target=self.save, args=(latch,), daemon=True).start()
        except (RuntimeError, OSError):
            # Resource exhaustion must not interrupt a controlled cancellation.
            return

    async def confirmed(self):
        for _ in range(20):
            if self.saved.is_set():
                return True
            await asyncio.sleep(0.01)
        return self.saved.is_set()
