# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""bodytest/1 fixture. No network, connection file, or real driver."""

import asyncio
import json
import sys
import time
from pathlib import Path

from g1_runtime.interlock import StopRecord, take_permit
from g1_runtime.body import Body
from g1_runtime.operator import Rejected
from g1_runtime.server import Server
from test_voice_actions import SimulatedHmi

SUPPORTS = [
    "driver.mark", "driver.since", "storage.stall", "control.set", "capability.set", "effects.set",
    "driver.fail_safe_stop", "sources.list", "source.hang",
]


class TestRecord(StopRecord):
    stall = False

    def save(self, latch):
        if self.stall:
            self.saved.wait(5)
        super().save(latch)


class Driver(SimulatedHmi):
    supports = SUPPORTS
    nodes = []

    def __init__(self):
        super().__init__()
        self.keys = self.catalog["policies"][0]["actions"]
        self.keys.append({"key": "blow_kiss"})
        self.fail = self.hang = False
        self.end = 0
        self.record = TestRecord(Path.cwd())

    async def request(self, op, **args):
        reply = await super().request(op, **args)
        if op == "interaction":
            self.end = time.monotonic() + (4 if self.next_action == "clap_short" else 0.3)
            self.ack("PLAYING")
        if op == "cancel":
            self.end = float("inf")
            if self.fail:
                self.status["request"]["phase"] = "rejected"
            elif not self.hang:
                self.ack("BLEND_OUT")
                self.end = time.monotonic() + 0.06
        return reply

    async def refresh(self):
        await super().refresh()
        if self.end and time.monotonic() >= self.end:
            self.status["interaction"]["phase"] = "FINISHED"
            self.end = 0

    def inject(self, op, args):
        if op == "driver.mark":
            return {"mark": len(self.calls)}
        if op == "driver.since":
            return {"commands": [
                dict(kind="discrete", name=name, values=values, moving=name == "interaction")
                for name, values in self.calls[args["mark"]:]
            ]}
        if op == "control.set":
            self.status.update(owner="" if args["owned"] else "web#2", owns_control=False)
            self.status["interaction"]["phase"] = "FINISHED"
        elif op == "capability.set":
            key = {"key": "wave_high"}
            if args["available"]:
                self.keys.append(key)
            else:
                self.keys.remove(key)
        elif op == "effects.set":
            # The fake has no physical sensors. Only open-loop evidence is available.
            assert args["mode"] == "open_loop"
        elif op == "storage.stall":
            self.record.stall = args["stall"]
        elif op == "sources.list":
            return {"sources": ["interaction"]}
        elif op == "source.hang":
            self.hang = args["hang"]
        elif op == "driver.fail_safe_stop":
            self.fail = args["fail"]
        else:
            raise ValueError(op)
        return {}

    async def test_port(self, reader, writer):
        try:
            Server.write(writer, type="hello", seq=0, stamp_ns=time.monotonic_ns(), clock_domain="monotonic",
                         data=dict(protocol=1, contract="bodytest/1", supports=self.supports, nodes=self.nodes))
            while line := await reader.readline():
                cmd = json.loads(line)
                data = self.inject(cmd["name"], cmd["args"])
                Server.write(writer, type="reply", id=cmd["id"], ok=True, code="ok", message="", data=data)
                await writer.drain()
        finally:
            writer.close()


class NavigationDriver(Driver):
    supports = SUPPORTS + ["node.publish"]
    nodes = ["nav2"]

    def __init__(self):
        from navigation_fixture import fixture

        super().__init__()
        self.body, self.op, self.nav = fixture(self.record)
        self.open_loop = False
        self.publishing = None

    async def publish(self, rate_hz, duration_s):
        for _ in range(int(duration_s * rate_hz)):
            self.nav.move(.25, 0., 0.)
            await self.body.forward()
            await asyncio.sleep(1 / rate_hz)

    def inject(self, op, args):
        if op == "driver.mark":
            return {"mark": len(self.op.calls)}
        if op == "driver.since":
            return {"commands": [
                dict(kind="continuous", name=name, values=v, moving=any(v[k] for k in ("vx", "vy", "wz")))
                for name, v in self.op.calls[args["mark"]:] if name == "velocity"
            ]}
        if op == "control.set":
            self.op.transfer("none" if args["owned"] else "manual")
        elif op == "capability.set":
            self.nav.problem = "" if args["available"] else args["reason"]
        elif op == "effects.set":
            self.open_loop = args["mode"] == "open_loop"
        elif op == "sources.list":
            return {"sources": ["nav2"]}
        elif op == "source.hang":
            self.nav.auto_cancel = not args["hang"]
        elif op == "driver.fail_safe_stop":
            self.op.fail_zero = args["fail"]
        elif op == "node.publish":
            self.publishing = asyncio.create_task(self.publish(**args))
        else:
            return super().inject(op, args)
        return {}

    def tick(self):
        if self.nav.state != "running":
            return
        self.nav.move(.25, 0., 0.)
        target = self.nav.starts[-1][1]
        if target[0] == 1 and time.monotonic() - self.body.started > .3:
            self.nav.state = "succeeded"
            self.nav.xy = None if self.open_loop else target[:2]


async def serve():
    navigation = sys.argv[1:] == ["navigation"]
    hmi = NavigationDriver() if navigation else Driver()
    body = hmi.body if navigation else Body(hmi, record=hmi.record)
    try:
        take_permit(Path.cwd())
        if navigation:
            await body.arm_navigation()
    except Rejected:
        if not navigation:
            body.latch_stop("restart")
    server = await asyncio.start_unix_server(Server(body).serve, path="body.sock")
    test = await asyncio.start_unix_server(hmi.test_port, path="test.sock")
    async with server, test:
        while True:
            if navigation:
                hmi.tick()
            await body.poll()
            await asyncio.sleep(0.02)


if __name__ == "__main__":
    if sys.argv[1:] == ["reset"]:
        Path("unlocked").write_bytes(b"ready\n")
    else:
        asyncio.run(serve())
