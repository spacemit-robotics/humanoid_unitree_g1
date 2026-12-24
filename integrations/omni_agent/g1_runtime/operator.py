# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Single-writer G1 operator connection. No state, policy, velocity or planner commands."""

import asyncio
import json
import math
import time

import aiohttp


class Rejected(Exception):
    """An explicit refusal. A timeout instead tears down the session without replay."""


class MotionNotReady(Rejected):
    """The operator explicitly refused a policy change or playback before accepting it."""


class Operator:
    def __init__(self, ws, environment):
        self.ws = ws
        self.environment = environment
        self.activity = None
        self.sequence = 0
        self.updated = 0.0
        self.status = {}
        self.catalog = {}
        self.feedback = None
        self.feedback_at = 0.0
        self.monitoring = False
        self.registered = False
        self.quiet_since = None

    def observe(self, data):
        frame = data["stream_id"], data["sequence"]
        old = self.feedback
        self.feedback = data
        if old and frame == (old["stream_id"], old["sequence"]):
            if self.feedback_issue():
                self.quiet_since = None
            return
        now = time.monotonic()
        if not old or old["stream_id"] != frame[0] or old["sequence"] > frame[1] or now - self.feedback_at > 0.5:
            self.quiet_since = None
        self.feedback_at = now
        sample = self.measurements()
        if not sample or sample["max_joint_speed_rad_s"] > 0.5 or sample["gyro_rad_s"] > 0.2:
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = now

    @property
    def settled(self):
        # Voice handover only. Count advancing sensor frames, never time spent waiting on the socket.
        return not self.monitoring or (
            self.quiet_since is not None and self.feedback_at - self.quiet_since >= 0.2 and not self.feedback_issue()
        )

    def feedback_issue(self):
        if not self.monitoring:
            return ""
        f = self.feedback
        if not f or not f["available"] or not f["fresh"] or time.monotonic() - self.feedback_at > 0.5:
            return "关节或 IMU 反馈过期"
        for key, size in (("joint_positions", 29), ("joint_velocities", 29),
                          ("orientation", 4), ("angular_velocity", 3)):
            values = f.get(key)
            if not isinstance(values, list) or len(values) != size or not all(
                type(x) in (int, float) and math.isfinite(x) for x in values
            ):
                return "关节或 IMU 反馈无效"
        if not 0.9 <= math.hypot(*f["orientation"]) <= 1.1:
            return "IMU 姿态无效"
        return ""

    def measurements(self):
        if not self.monitoring or self.feedback_issue():
            return None
        f = self.feedback
        return dict(sequence=f["sequence"], stream_id=f["stream_id"],
                    max_joint_speed_rad_s=max(map(abs, f["joint_velocities"])),
                    gyro_rad_s=math.hypot(*f["angular_velocity"]))

    def targets(self, policy):
        """Prioritize native playback, then one advertised same-group transition."""
        policies = {p["name"]: p for p in self.catalog["policies"]}
        origin = policies.get(policy, {})
        group = origin.get("switch_group")
        if policy in ("sonic", "supermimic_mode", "bfm_zero"):
            yield policy
        for target in origin.get("voice_action_policies", []):
            if (target in ("sonic", "supermimic_mode", "bfm_zero") and target != policy
                    and group and policies.get(target, {}).get("switch_group") == group):
                yield target

    async def register(self):
        policies = [p["name"] for p in self.catalog["policies"] if any(self.targets(p["name"]))]
        await self.request("voice_register", policies=policies)
        self.registered = True
        await self.refresh()

    async def grant(self):
        # Only the local CLI can open this short-lived human operator connection.
        # The restricted motion credential cannot authorize itself.
        connection = json.loads(self.connection_file.read_text(encoding="utf-8"))
        async with asyncio.timeout(1.2), self.session.ws_connect(self.address) as ws:
            human = Operator(ws, self.environment)
            await human.request("hello", name="terminal", token=connection["token"])
            await human.request("voice_grant", revision=self.status["automation"]["revision"])

    async def request(self, op, **args):
        if op == "acquire":
            args["revision"] = self.status["automation"]["revision"]
        self.sequence += 1
        async with asyncio.timeout(0.4):
            await self.ws.send_json(dict(v=1, id=self.sequence, op=op, args=args))
            while True:
                msg = await self.ws.receive_json()
                if msg.get("v") != 1:
                    raise ConnectionError("operator protocol version")
                if msg.get("event") == "robot_feedback":
                    self.observe(msg["data"])
                    continue
                if msg.get("event") in ("status", "catalog"):
                    # Drain pushed snapshots. Use the response to our own status
                    # request as the freshness barrier, never a buffered heartbeat.
                    if msg["event"] == "catalog":
                        self.catalog = msg["data"]
                    continue
                if msg.get("id") != self.sequence:
                    raise ConnectionError("operator request mismatch")
                if msg["ok"] is not True:
                    if op in ("interaction", "policy") and msg["code"] == "not_ready":
                        raise MotionNotReady(f"{op}: {msg['code']} ({msg.get('message', '')})")
                    raise Rejected(f"{op}: {msg['code']}")
                return msg["data"]

    async def refresh(self):
        # Same writer, request ID and deadline as the ordinary heartbeat.
        events = self.activity.take() if self.registered and self.activity else []
        data = await self.request("status", **({"voice_events": events} if events else {}))
        self.status = data["status"]
        if self.registered and not self.status["automation"]["registered"]:
            raise Rejected("语音会话已失效，须重新连接")
        self.updated = time.monotonic()

    @property
    def in_prerequisite(self):
        s = self.status
        auth = s.get("automation", {})
        return (self.registered and s["owns_control"] and auth.get("source") == "voice" and auth.get("grant")
                and auth.get("voice_prerequisite") == s["policy"] and s["request"]["operation"] == "policy"
                and s["request"]["phase"] == "accepted")

    def issue(self, *, require_voice_policy=True):
        s = self.status
        if s.get("automation", {}).get("returning"):
            return "正在平滑收回"
        if self.catalog.get("robot") != "g1" or self.catalog.get("environment") != self.environment:
            return "请检查 G1 及仿真或实机环境"
        if s.get("environment") != self.environment or s.get("trajectory_enabled") is not False:
            return "环境或控制类型不匹配"
        if not s.get("online") or not s.get("hmi_connected") or time.monotonic() - self.updated > 0.5:
            return "运控状态过期"
        if s["fault"]["active"] or s["fault"]["latched"]:
            return "请在遥控端检查故障"
        if s["state"] != "RL" or (require_voice_policy and not self.in_prerequisite
                                  and not any(self.targets(s["policy"]))):
            return "请先进入支持语音动作的运控"
        if s["planner"]["phase"] != "IDLE":
            return "请先停止步态规划器"
        if s.get("motion_rearm_required") or any(
            not -0.001 <= s[field][axis] <= 0.001
            for field in ("target_velocity", "command_velocity", "velocity")
            for axis in ("vx", "vy", "wz")
        ):
            return "请先停稳并确认速度归零"
        return self.feedback_issue()

    def _idle(self, *, require_voice_policy):
        return (
            not self.issue(require_voice_policy=require_voice_policy)
            and self.status["request"]["phase"] != "accepted"
            and self.status["interaction"]["phase"] in ("IDLE", "FINISHED", "REJECTED")
        )

    @property
    def idle(self):
        return self._idle(require_voice_policy=True)

    @property
    def returned(self):
        # Manual takeover can leave the robot on a policy with no voice actions.
        return self._idle(require_voice_policy=False)

    @property
    def stopped(self):
        return self.returned and self.settled

    def actions(self, name=None):
        for policy in self.catalog["policies"]:
            if policy["name"] == (name or self.status["policy"]):
                return {a["key"] for a in policy["actions"]}.intersection(policy.get("voice_actions", []))
        return set()


async def connect(session: aiohttp.ClientSession, path, environment):
    connection = json.loads(path.read_text(encoding="utf-8"))
    address = connection["endpoint"].rstrip("/") + "/api/v1/ws"
    ws = await session.ws_connect(address, max_msg_size=1024 * 1024)
    operator = Operator(ws, environment)
    operator.connection_file = path
    operator.address = address
    operator.session = session
    if not connection.get("voice_token"):
        raise Rejected("请更新并启用操作服务的 managed_motion")
    data = await operator.request("hello", name="voice", token=connection["voice_token"])
    operator.catalog = data["catalog"]
    if operator.catalog.get("robot") != "g1" or operator.catalog.get("environment") != environment:
        raise Rejected("请检查 G1 及仿真或实机环境")
    await operator.request("subscribe_robot_feedback", enabled=True)
    operator.monitoring = True
    for _ in range(20):
        await operator.refresh()
        if operator.status.get("environment") != environment:
            raise Rejected("运控环境不匹配")
        if operator.settled:
            break
        await asyncio.sleep(0.05)
    return operator
