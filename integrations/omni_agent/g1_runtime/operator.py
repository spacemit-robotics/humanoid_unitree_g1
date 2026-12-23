# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Single-writer G1 operator connection. No state, policy, velocity or planner commands."""

import asyncio
import json
import time

import aiohttp


class Rejected(Exception):
    """An explicit refusal. A timeout instead tears down the session without replay."""


class Operator:
    def __init__(self, ws, environment):
        self.ws = ws
        self.environment = environment
        self.sequence = 0
        self.updated = 0.0
        self.status = {}
        self.catalog = {}

    async def request(self, op, **args):
        self.sequence += 1
        async with asyncio.timeout(0.4):
            await self.ws.send_json(dict(v=1, id=self.sequence, op=op, args=args))
            while True:
                msg = await self.ws.receive_json()
                if msg.get("v") != 1:
                    raise ConnectionError("operator protocol version")
                if msg.get("event") in ("status", "catalog"):
                    # Drain pushed snapshots. Use the response to our own status
                    # request as the freshness barrier, never a buffered heartbeat.
                    if msg["event"] == "catalog":
                        self.catalog = msg["data"]
                    continue
                if msg.get("id") != self.sequence:
                    raise ConnectionError("operator request mismatch")
                if msg["ok"] is not True:
                    raise Rejected(f"{op}: {msg['code']}")
                return msg["data"]

    async def refresh(self):
        data = await self.request("status")
        self.status = data["status"]
        self.updated = time.monotonic()

    def issue(self):
        s = self.status
        if self.catalog.get("robot") != "g1" or self.catalog.get("environment") != self.environment:
            return "请检查 G1 及仿真或实机环境"
        if s.get("environment") != self.environment or s.get("trajectory_enabled") is not False:
            return "环境或控制类型不匹配"
        if not s.get("online") or not s.get("hmi_connected") or time.monotonic() - self.updated > 0.5:
            return "运控状态过期"
        if s["fault"]["active"] or s["fault"]["latched"]:
            return "请在遥控端检查故障"
        if s["state"] != "RL" or s["policy"] not in ("sonic", "supermimic_mode"):
            return "请先进入 SONIC 或 SuperMimic 运控"
        if s["planner"]["phase"] != "IDLE":
            return "请先停止步态规划器"
        if s.get("motion_rearm_required") or any(
            not -0.001 <= s[field][axis] <= 0.001
            for field in ("target_velocity", "command_velocity", "velocity")
            for axis in ("vx", "vy", "wz")
        ):
            return "请先停稳并确认速度归零"
        return ""

    @property
    def idle(self):
        return (
            not self.issue()
            and self.status["request"]["phase"] != "accepted"
            and self.status["interaction"]["phase"] in ("IDLE", "FINISHED", "REJECTED")
        )

    def actions(self):
        for policy in self.catalog["policies"]:
            if policy["name"] == self.status["policy"]:
                return {a["key"] for a in policy["actions"]}
        return set()


async def connect(session: aiohttp.ClientSession, path, environment):
    connection = json.loads(path.read_text(encoding="utf-8"))
    address = connection["endpoint"].rstrip("/") + "/api/v1/ws"
    ws = await session.ws_connect(address, max_msg_size=1024 * 1024)
    operator = Operator(ws, environment)
    data = await operator.request("hello", name="voice", token=connection["token"])
    operator.catalog = data["catalog"]
    await operator.refresh()
    if not operator.idle or operator.status["owner"]:
        raise Rejected(operator.issue() or "请等待动作结束，释放遥控权后再启动语音")
    return operator
