# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Keep VoiceKit on the configured USB card across Linux device re-enumeration."""

import os
import signal
import subprocess
import sys
from pathlib import Path


def supervise(device, card, command):
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # Hold the original inode without opening ALSA. Even a fast unplug/replug
    # at the same card number must retire the old PCM streams.
    fd = os.open(device, os.O_PATH | os.O_CLOEXEC)
    try:
        original = os.fstat(fd)

        def present():
            return os.path.samestat(original, card.stat()) and os.path.samestat(original, device.stat())

        if not present():
            raise RuntimeError(f"{device} is not {card}")
        child = subprocess.Popen(command)
        try:
            while not stopping:
                if not present():
                    raise RuntimeError(f"USB audio card replaced: {device}")
                try:
                    result = child.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    continue
                # A clean daemon exit on device loss also needs a retry.
                return 0 if stopping else (result or 1)
            return 0
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        sys.exit(supervise(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]))
    except (OSError, RuntimeError) as error:
        sys.exit(f"G1 VoiceKit unavailable, waiting for systemd retry: {error}")
