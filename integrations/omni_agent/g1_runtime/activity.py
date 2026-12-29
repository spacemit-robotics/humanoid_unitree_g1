# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Bounded, best-effort diagnostics. No sockets exposed to other processes."""

import socket

from .catalog import ACTIONS

PHASES = {
    "accepted": "已受理", "running": "播放中", "canceling": "正在收回",
    "succeeded": "已结束", "failed": "执行失败", "canceled": "已取消",
}
TRIP_PHASES = {**PHASES, "running": "行进中", "canceling": "正在停下", "succeeded": "已到达"}


class Activity:
    """Pass only the sender to Core. Full buffers must never block speech or motion."""

    def __init__(self, body):
        self.body = body
        self.last_action = None
        self.reader, self.writer = socket.socketpair(type=socket.SOCK_DGRAM)
        self.reader.setblocking(False)
        self.writer.setblocking(False)

    def close(self):
        self.reader.close()
        self.writer.close()

    def take(self):
        events = []
        for _ in range(7):
            try:
                data = self.reader.recv(512)
            except OSError:
                break
            kind, _, text = data.decode("utf-8", "replace").partition(" ")
            events.append(dict(kind=kind, text=text))
        # Show acknowledged body progress separately from a proposed intent.
        record = next(reversed(self.body.actions.values()), None)
        if record:
            state = record["state"]
            target = self.body.switch_to if self.body.active else None
            marker = record["action_key"], state, target
            if marker != self.last_action:
                self.last_action = marker
                action = ACTIONS.get(record["capability_id"])
                title = action["title"] if action else f"前往{record['args']['place']}"
                phase = (PHASES if action else TRIP_PHASES).get(state, "状态待确认")
                if target and state != "canceling":
                    phase = f"切换至 {target}"
                if record["halted"] is False:
                    phase += "，未确认停止"
                events.append(dict(kind="action", text=f"{title} · {phase}"))
        return events


def publish(sender, kind, text):
    line = " ".join(str(text).replace("\x7f", " ").split())
    line = "".join(c for c in line if ord(c) >= 32)
    if len(line) > 120:
        line = line[:119] + "…"
    try:
        sender.send(f"{kind} {line}".encode("utf-8", "replace"))
    except OSError:
        pass  # Congestion or an exiting parent must not change a decision.
