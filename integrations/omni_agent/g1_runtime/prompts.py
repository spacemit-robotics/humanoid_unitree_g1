# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Terminal questions for g1-agent setup: arrow keys, Enter, and Esc to go back.

Uses the standard library only, because setup runs before anything is installed. Without a capable terminal
the same questions are asked line by line with numbers.
"""

import contextlib
import getpass
import os
import select as _select
import shutil
import sys
import termios
import tty
import unicodedata

KEYS = {b"\x1b[A": "up", b"\x1bOA": "up", b"\x1b[B": "down", b"\x1bOB": "down", b"\x1b": "esc", b"\x04": "esc",
        b"\r": "enter", b"\n": "enter", b"\x7f": "erase", b"\x08": "erase", b"\x15": "clear"}
CYAN, DIM, PLAIN = "\x1b[36m", "\x1b[2m", "\x1b[0m"


class Back(Exception):
    """The user left the question without an answer."""


def width(text):
    """Columns a text takes. Characters of ambiguous width count as wide, so that lines never wrap."""
    return sum(0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WFA" else 1
               for char in text)


def pad(text, columns):
    return text + " " * (columns - width(text))


def wrap(text, columns):
    """Split a text into lines that fit, wide characters included."""
    lines = []
    for part in text.splitlines():
        line = ""
        for char in part:
            if width(line + char) > columns:
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    return lines


def _clip(text, columns):
    return (wrap(text, columns) or [""])[0]


def _interactive(height):
    size = shutil.get_terminal_size()
    return (sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM", "dumb") != "dumb"
            and size.lines > height and size.columns >= 40)


def _read_key(fd):
    data = os.read(fd, 1)
    if not data:
        raise EOFError
    if data == b"\x1b":
        # Arrow keys arrive as Esc and more bytes right behind it. A lone Esc is the key itself.
        while len(data) < 8 and _select.select([fd], [], [], .1)[0]:
            data += os.read(fd, 1)
            if len(data) > 2 and 0x40 <= data[-1] <= 0x7e:
                break
        return KEYS.get(data, "")
    if data in KEYS:
        return KEYS[data]
    for _ in range((data[0] >= 0xc0) + (data[0] >= 0xe0) + (data[0] >= 0xf0)):
        data += os.read(fd, 1)
    char = data.decode("utf-8", "replace")
    return char if char.isprintable() else ""


@contextlib.contextmanager
def _keys():
    """Read single keys. Anything typed before the question is dropped, and the terminal is always restored."""
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    try:
        yield lambda: _read_key(fd)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, before)


def _write(text):
    sys.stdout.write(text)
    sys.stdout.flush()


def _block(title, rows, index, columns, height, hint):
    lines = [*wrap(title, columns), DIM + _clip(hint, columns) + PLAIN, ""]
    for number, (label, _) in enumerate(rows):
        if number == index:
            lines.append(CYAN + _clip("❯ " + label, columns) + PLAIN)
        else:
            lines.append(_clip("  " + label, columns) if label else "")
    # Only the row under the cursor explains itself, below the list and in full.
    detail = wrap(rows[index][1], columns - 2)[:max(0, height - len(lines) - 3)]
    return lines + ([""] if detail else []) + [f"{DIM}  {line}{PLAIN}" for line in detail]


def clear():
    """Start on an empty screen. What was on it stays in the scrollback."""
    if _interactive(0):
        _write("\n" * shutil.get_terminal_size().lines + "\x1b[H\x1b[J")


def select(title, rows, index=0, hint="↑↓ 选择   回车确定   Esc 返回"):
    """Let the user pick one of rows, a list of (label, detail). A row without a label is a gap."""
    choices = [number for number, (label, _) in enumerate(rows) if label]
    index = index if index in choices else choices[0]
    if not _interactive(len(rows) + 12):
        return _select_by_number(title, rows, choices, index)
    shown = 0
    with _keys() as key:
        try:
            while True:
                size = shutil.get_terminal_size()
                lines = _block(title, rows, index, size.columns - 1, size.lines, hint)
                _write((f"\x1b[{shown}A" if shown else "") + "\r\x1b[J" + "\n".join(lines) + "\n")
                shown = len(lines)
                pressed = key()
                if pressed in ("up", "down"):
                    index = choices[(choices.index(index) + (1 if pressed == "down" else -1)) % len(choices)]
                elif pressed == "enter":
                    return index
                elif pressed in ("esc", "q"):
                    raise Back
        finally:
            _write(f"\x1b[{shown}A\r\x1b[J" if shown else "")


def _select_by_number(title, rows, choices, index):
    print("\n" + title)
    for number, choice in enumerate(choices, 1):
        label, detail = rows[choice]
        print(f"  {number}  {label}" + "".join(f"\n       {line}" for line in detail.splitlines()))
    while True:
        answer = input(f"输入数字，0 返回 [{choices.index(index) + 1}]: ").strip()
        if not answer:
            return index
        if answer.isdecimal() and int(answer) == 0:  # also the full-width digit of a Chinese keyboard
            raise Back
        if answer.isdecimal() and int(answer) <= len(choices):
            return choices[int(answer) - 1]


def text(question, default="", secret=False):
    """Ask for one line. An empty answer means the default, which is shown."""
    if not _interactive(6):
        prompt = question + (f" [{default}]" if default else "") + ": "
        return (getpass.getpass(prompt) if secret else input(prompt)).strip() or default
    print(question)
    typed = ""
    with _keys() as key:
        try:
            while True:
                columns = shutil.get_terminal_size().columns - 4
                line = "•" * len(typed) if secret else typed
                while width(line) > columns:
                    line = line[1:]
                rest = "" if typed else DIM + _clip(default or "回车确定，Esc 返回", columns) + PLAIN + "\r\x1b[2C"
                _write(f"\r\x1b[K{CYAN}❯{PLAIN} {line}{rest}")
                pressed = key()
                if pressed == "enter":
                    _write(f"\r\x1b[K{CYAN}❯{PLAIN} {line or _clip(default, columns)}")
                    return typed.strip() or default
                if pressed == "esc":
                    raise Back
                if pressed == "erase":
                    typed = typed[:-1]
                elif pressed == "clear":
                    typed = ""
                elif len(pressed) == 1:
                    typed += pressed
        finally:
            _write("\n")
