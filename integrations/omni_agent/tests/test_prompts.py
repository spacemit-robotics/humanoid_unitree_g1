# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Terminal questions driven by real key presses on a pseudo terminal."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import pty
import select
import struct
import subprocess
import sys
import termios
import time
import unittest

from g1_runtime.prompts import width

ROOT = Path(__file__).resolve().parent.parent
# The pseudo terminal becomes the controlling one, so that Ctrl+C arrives as a signal.
CHILD = """import fcntl, signal, termios
signal.signal(signal.SIGINT, signal.default_int_handler)  # ignored when the tests run in the background
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
from g1_runtime.prompts import *
try:
    print("=", repr({}))
except Back:
    print("= back")
except KeyboardInterrupt:
    print("= interrupted, echo", bool(termios.tcgetattr(0)[3] & termios.ECHO))
"""
UP, DOWN, ENTER, ESC, ERASE, CLEAR, INTERRUPT = "\x1b[A", "\x1b[B", "\r", "\x1b", "\x7f", "\x15", "\x03"


def ask(code, *keys, term="xterm", size=(40, 80)):
    """Run a question in a child, press the next key when the screen is quiet, and return the output."""
    parent, child = pty.openpty()
    fcntl.ioctl(child, termios.TIOCSWINSZ, struct.pack("HHHH", *size, 0, 0))
    env = {**os.environ, "TERM": term, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("COLUMNS", None)
    env.pop("LINES", None)
    process = subprocess.Popen([sys.executable, "-c", CHILD.format(code)], cwd=ROOT, env=env, stdin=child,
                               stdout=child, stderr=child, start_new_session=True)
    os.close(child)
    output, waiting, end = b"", list(keys), time.monotonic() + 15
    while time.monotonic() < end:
        if select.select([parent], [], [], .15)[0]:
            try:
                data = os.read(parent, 65536)
            except OSError:
                break
            if not data:
                break
            output += data
        elif waiting and output:
            os.write(parent, waiting.pop(0).encode())
        elif process.poll() is not None:
            break
    process.kill()
    process.wait()
    os.close(parent)
    return output.decode("utf-8", "replace")


class Prompts(unittest.TestCase):
    ROWS = "[('甲', '第一个'), ('', ''), ('乙', '第二个'), ('丙', '')]"

    def check(self, code, cases, **options):
        """Run one child per list of keys, side by side, and compare the results."""
        with ThreadPoolExecutor(4) as pool:
            outputs = list(pool.map(lambda keys: ask(code, *keys, **options), cases))
        for (keys, result), output in zip(cases.items(), outputs):
            self.assertIn("= " + result, output, keys)
        return outputs

    def test_arrow_keys_pick_and_escape_goes_back(self):
        outputs = self.check(f"select('选哪个', {self.ROWS})", {
            (ENTER,): "0", (DOWN, ENTER): "2", (UP, ENTER): "3", (DOWN, DOWN, DOWN, ENTER): "0",
            ("\x1bOB", "x", ENTER): "2", (ESC,): "back", ("q",): "back", (INTERRUPT,): "interrupted, echo True"})
        # The explanation follows the cursor.
        self.assertLess(outputs[1].index("第一个"), outputs[1].index("第二个"))

    def test_lines_never_wrap_on_a_narrow_screen(self):
        rows = [("很长的一行" * 20, "说明" * 60), ("乙", "")]
        output = ask(f"select('标题' * 40, {rows!r})", DOWN, ENTER, size=(40, 44))
        self.assertIn("= 1", output)
        for line in output.replace("\r", "").split("\n"):
            for code in ("\x1b[36m", "\x1b[2m", "\x1b[0m", "\x1b[J"):
                line = line.replace(code, "")
            if not line.startswith("\x1b"):
                self.assertLess(width(line), 44, line)

    def test_line_editing_and_default(self):
        self.check("text('登录名', 'bianbu')", {
            (ENTER,): "'bianbu'", ("机器x", ERASE, "人", ENTER): "'机器人'", ("abc", CLEAR, "d", ENTER): "'d'",
            ("abc", ESC): "back", ("abc", INTERRUPT): "interrupted, echo True"})

    def test_secrets_are_not_shown(self):
        output = ask("len(text('密码', secret=True))", "hunter2", ENTER)
        self.assertIn("= 7", output)
        self.assertIn("•" * 7, output)
        self.assertNotIn("hunter2", output)

    def test_numbers_are_asked_without_a_capable_terminal(self):
        question = f"select('选哪个', {self.ROWS}, 2)"
        outputs = self.check(question, {("\n",): "2", ("9\n", "1\n"): "0", ("0\n",): "back", ("０\n",): "back"},
                             term="dumb")
        self.assertIn("  2  乙", outputs[0])
        # A window that is too low for the list falls back as well.
        self.check(question, {("1\n",): "0"}, size=(10, 80))
        self.check("text('登录名', 'bianbu')", {("x\n",): "'x'"}, term="dumb")


if __name__ == "__main__":
    unittest.main()
