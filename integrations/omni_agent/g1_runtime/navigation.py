# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Navigation session. Only the body/1 lease holder can own a goal and its velocity output."""

import asyncio
from dataclasses import dataclass, replace
import logging
import math
import time
import uuid

import aiohttp

from .body import Body, now
from .catalog import ACTIONS, descriptor
from .compat import tomllib
from .operator import Rejected

CAPABILITY = "navigate_place"
# Upper-body clips played standing still. Dances, kicks and walking clips stay in the voice session.
GESTURES = ("wave", "wave_chest", "handshake", "clap", "kiss", "greeting")
GRANT_WAIT_S = 2.  # time allowed for the joints to become quiet enough for a voice grant
HANDBACK_S = 2.  # time allowed for the service to finish a gesture's handover
VOICE_REFRESH_S = .2  # the service ends a voice session that stays silent for one second
COMMAND_AGE = .15  # longest validity of one forwarded non-zero command
MIN_COMMAND = .05  # shortest validity of a forwarded command; less is sent as zero
MAX_DURATION = 180
MAX_PLACES = 100
ARRIVAL_WAIT_S = .5  # time allowed for one observation sampled after the handover to arrive
TERMINAL = {"succeeded", "canceled", "aborted", "rejected"}
ZERO = (0., 0., 0.)
REQUIRED = {"policy", "map_id", "places", "limits"}
OPTIONAL = {"min_angular_velocity", "allow_reverse", "velocity_ttl_s", "dead_reckoning_m",
            "arrival_tolerance_m", "cancel_timeout_s", "max_pose_variance"}


def vector(values):
    return (isinstance(values, (tuple, list)) and len(values) == 3
            and all(type(x) in (float, int) and math.isfinite(x) for x in values))


def number(value, low, high):
    return type(value) in (float, int) and math.isfinite(value) and low <= value <= high


@dataclass(frozen=True)
class Settings:
    policy: str
    map_id: str
    places: dict[str, tuple[float, float, float]]
    limits: tuple[float, float, float]
    min_angular_velocity: float = .3  # lift non-zero turns to the walking policy's minimum (rad/s)
    allow_reverse: bool = False
    velocity_ttl_s: float = .5  # a Nav2 sample older than this is dropped (seconds)
    dead_reckoning_m: float = 5.  # odometry distance allowed after the last accepted localization
    arrival_tolerance_m: float = .3
    cancel_timeout_s: float = 2.
    max_pose_variance: float = 1.  # upper bound for x, y and yaw variance of a localization pose

    @classmethod
    def load(cls, path):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        places = data.get("places")
        limits = data.get("limits")
        if (data.keys() - OPTIONAL != REQUIRED
                or not all(isinstance(data[k], str) and data[k].strip() for k in ("policy", "map_id"))
                or not isinstance(places, dict)
                or not all(name.strip() == name and 0 < len(name) <= 48 and name.isprintable()
                           and vector(point) for name, point in places.items())
                or not vector(limits) or min(limits) < 0 or not limits[0] or not limits[2]):
            raise ValueError("请配置行走策略、地图标识、三轴限幅和有效的命名地点")
        if len(places) > MAX_PLACES:
            raise ValueError(f"最多 {MAX_PLACES} 个地点，现在有 {len(places)} 个")
        extra = dict(
            min_angular_velocity=(data.get("min_angular_velocity", .3), 0., limits[2]),
            allow_reverse=(data.get("allow_reverse", False), None, None),
            velocity_ttl_s=(data.get("velocity_ttl_s", .5), 2 * MIN_COMMAND, 2.),
            dead_reckoning_m=(data.get("dead_reckoning_m", 5.), 1e-3, 100.),
            arrival_tolerance_m=(data.get("arrival_tolerance_m", .3), 1e-3, 2.),
            cancel_timeout_s=(data.get("cancel_timeout_s", 2.), 1e-3, 30.),
            max_pose_variance=(data.get("max_pose_variance", 1.), 1e-6, 1e3),
        )
        for key, (value, low, high) in extra.items():
            ok = type(value) is bool if key == "allow_reverse" else number(value, low, high)
            if not ok:
                allowed = "true 或 false" if key == "allow_reverse" else f"{low:g} 到 {high:g}"
                raise ValueError(f"导航配置 {key} 无效，须为 {allowed}")
        return cls(data["policy"], data["map_id"], {p: tuple(v) for p, v in places.items()}, tuple(limits),
                   **{key: (value if key == "allow_reverse" else float(value))
                      for key, (value, _, _) in extra.items()})


def shape(axes, limits, *, min_angular_velocity=0., allow_reverse=False):
    """Clamp a Nav2 sample and apply the walking policy's minimum turn rate and reverse ban."""
    vx, vy, wz = (max(-limit, min(limit, value)) for value, limit in zip(axes, limits))
    if vx < 0. and not allow_reverse:
        vx = 0.
    if wz and abs(wz) < min_angular_velocity:
        wz = math.copysign(min_angular_velocity, wz)
    return vx, vy, wz


@dataclass(frozen=True)
class Velocity:
    goal: str
    at: float
    axes: tuple[float, float, float]


@dataclass(frozen=True)
class Snapshot:
    at: float
    problem: str = ""
    map_id: str = ""
    pose: tuple[float, float, float] | None = None  # map x, y, monotonic observation time
    foreign: bool = False
    goal: str | None = None
    state: str = "idle"
    sample: Velocity | None = None
    pose_ns: int = 0  # source stamp of the pose observation (ROS clock nanoseconds)
    valid_until: float = -math.inf  # monotonic time odometry, map -> odom or the map confirmation expires
    outages: int = 0  # how often the localization had to start over
    intrusions: int = 0  # how often a goal of somebody else appeared

    @property
    def pending(self):
        return self.state != "idle" and self.state not in TERMINAL

    def issue(self, map_id, goal=None):
        now = time.monotonic()
        if not 0 <= now - self.at <= .5:
            return "导航节点反馈过期"
        if self.foreign:
            return "检测到其他导航目标"
        if self.problem:
            return self.problem
        if self.map_id != map_id:
            return "地点与当前地图不匹配"
        if not vector(self.pose) or not self.pose[2] <= now <= self.valid_until:
            return "定位不可用或已过期"
        if self.pending and (goal is None or self.goal != goal):
            return "存在未结束的导航目标"
        return ""

    @property
    def basis(self):
        """What an authorization relies on. It ends when this changes, however briefly the cause lasted."""
        return self.outages, self.intrusions

    def lapsed(self, basis):
        """Why an authorization given on this basis has ended, or ""."""
        outages, intrusions = basis
        return ("定位中断过" if self.outages != outages
                else "检测到其他导航目标" if self.intrusions != intrusions else "")


def unverified(name):
    return dict(effects=[dict(effect=descriptor(name)["expected_effects"][0], verdict="unverified", evidence=[])])


class Gesture(Body):
    """One gesture on the voice role. The lease and the authorization of the navigation session govern it.

    A clip that already plays may outlast a lapsed authorization. It moves only the arms and then returns to the
    walking policy, whereas a canceled one leaves the robot in its own policy until somebody switches back.
    """

    def __init__(self, session, operator, **options):
        self.navigation = session
        self.played = False
        super().__init__(operator, **options)

    async def _play(self, name):
        self.played = True
        await super()._play(name)

    def expire(self):
        # Checked here before every step, because the session may be waiting for its own connection.
        self.navigation.expire()
        if not self.played:
            self.navigation.check_basis()
        if self.active and self.navigation.cancel_code:
            self.cancel(self.navigation.cancel_code)


class NavigationBody(Body):
    """An exclusive operator role. A voice grant cannot start a navigation session.

    A registered voice session may run beside it. It carries the records shown on the phone and, when
    gestures are enabled, plays them under the same operator authorization: each gesture gets a voice
    grant of its own, because the service never lets a grant and a trip coexist, and hands control
    back on the walking policy.
    """

    output_name = "navigation_output"

    def __init__(self, operator, source, settings, *, record=None, voice=None, gestures=False, disabled=None):
        self.nav = source
        self.cfg = settings
        self.voice = voice  # Operator of the voice role, or None
        self.gestures = GESTURES if voice and gestures else ()
        self.performing = None  # task of the running gesture
        self.gesture = None  # its voice body
        self.revision = 0
        self.basis = (0, 0)  # of the snapshot that the operator authorized
        self.goal = None
        self.closing = self.braking = False
        self.output_failed = False
        self.handover_ns = None  # (handover marker, ROS clock time when control returned)
        super().__init__(operator, disabled=disabled, authorized=False, record=record)
        # No persisted grant survives restart, including a lost stop record.
        self.latch = self.startup_lock = dict(latched=True, reason="navigation_startup", since=now())

    @property
    def stop_requested(self):
        return self.latch is not None and self.latch is not self.startup_lock

    @property
    def allowed(self):
        return {CAPABILITY, *(name for name in self.gestures if self.key(name))}

    def action_policy(self, name):
        return next((p for p in self.op.targets(self.cfg.policy) if p in ACTIONS[name]), None)

    @property
    def manual(self):
        # Our own gesture holds control through the voice role. That is not a takeover.
        return super().manual and not (self.performing and self.op.status["automation"]["source"] == "voice")

    def valid_args(self, name, args):
        if name != CAPABILITY:
            return super().valid_args(name, args)
        return (isinstance(args, dict) and args.keys() == {"place"}
                and isinstance(args["place"], str) and args["place"] in self.cfg.places)

    def problem(self, snap=None):
        return ("" if self.cfg.places else "还没有标过地点") or (
            snap or self.nav.snapshot()).issue(self.cfg.map_id, self.goal)

    def available(self, name):
        return not self.problem() if name == CAPABILITY else super().available(name)

    def capabilities(self):
        why = self.problem()
        places = dict(enum=list(self.cfg.places)) if self.cfg.places else {}  # an empty enum is not a valid schema
        schema = dict(type="object", required=["place"], additionalProperties=False,
                      properties=dict(place=dict(type="string", **places)))
        cap = dict(capability_id=CAPABILITY, standard_id="motion.navigate_place", title="前往指定地点",
                   description="前往当前地图中已标定的地点", version="1", kind="motion",
                   input_schema=schema, risk_class="normal", resumable=False,
                   max_duration_s=MAX_DURATION, expected_effects=["place_reached"], available=not why)
        if why:
            cap["unavailable_reason"] = why
        return [cap, *super().capabilities()]

    def issue(self):
        if self.gesture:
            return self.gesture.issue()
        s = self.op.status
        if s["policy"] != self.cfg.policy:
            return "当前不是行走策略，要在遥控端切回"
        auth = s.get("automation", {})
        if (not auth.get("revision") or auth.get("navigation_paused", True)
                or auth.get("voice") not in ("offline", "chat") or auth.get("grant") != 0
                or not self.op.interaction_idle):
            return "导航未获许可"
        return self.op.issue(require_voice_policy=False, navigating=bool(self.active))

    @property
    def resting(self):
        # Navigation hands control back on neutral velocity commands, not on joint stillness:
        # a standing humanoid keeps moving its joints and IMU.
        return self.op.neutral

    def reset_rest(self):
        self.op.neutral_since = None

    def _handover_stopped(self, *, min_wait_s=0.):
        stopped = super()._handover_stopped(min_wait_s=min_wait_s)
        if self.handover is None:
            self.handover_ns = None
        elif self.handover_ns is None or self.handover_ns[0] != self.handover[0]:
            # Arrival evidence must be sampled after control returned, not just delivered after.
            self.handover_ns = (self.handover[0], self.nav.now_ns())
        return stopped

    def stop_failures(self):
        failures = super().stop_failures()
        snap = self.nav.snapshot()
        if snap.foreign or snap.pending:
            failures.append("nav2_goal")
        return failures

    def state(self):
        state = super().state()
        if why := self.problem():
            state.update(motion_ready=False, blockers=[why])
        elif not self.authorized and not state["issues"]:
            state.update(blockers=[self.ownership_reason()])
        return state

    def can_start(self):
        return self.halted and not self.issue() and self.resting and not self.op.status["owner"]

    def ownership_reason(self):
        # The brain reads this aloud when it refuses to move, so name the cause and the way out.
        if self.manual:
            return "遥控端正在控制，放开后还要重新授权导航"
        if self.withdrawn:
            return f"导航授权已收回：{self.withdrawn}，要操作员重新授权"
        return "还没有授权导航，要操作员授权"

    def check_basis(self):
        if self.authorized and (why := self.nav.snapshot().lapsed(self.basis)):
            self._interrupt(why)

    def _interrupt(self, why):
        if self.active:
            self.cancel("blocked")
        self.disarm(why)

    def _interruption(self):
        """Why navigation must stop although our authority revision still holds, or ""."""
        if self.closing:
            return ""
        return (self.issue() or ("检测到其他导航目标" if self.nav.snapshot().foreign else "")
                or (self.problem() if self.active else ""))

    async def authorize(self, enable):
        if enable:
            raise Rejected("语音动作授权不能开启导航")
        if not self.authorized:
            self.revoke()  # invalidate an authorization that is still being checked
        self.disarm("操作员撤回")

    async def arm_navigation(self):
        epoch = self.epoch
        async with self.control_lock:
            await self.op.refresh()
            if (self.epoch != epoch or self.stop_requested or self.active or self.authorized
                    or not self.can_start()):
                raise Rejected(self.issue() or "请确认未授权、已收稳并且没有其他控制方")
            snap = self.nav.snapshot()
            if why := self.problem(snap):
                raise Rejected(why)
            self.basis = snap.basis
            self.latch = None
            self.arm()
            self.revision = self.op.status["automation"]["revision"]
            self.braking = False

    async def reload_places(self, settings):
        """Take an edited place list. A running trip keeps its target, so refuse until it has ended."""
        async with self.control_lock:
            if self.active:
                raise Rejected("机器人正在前往地点")
            if replace(settings, places=self.cfg.places) != self.cfg:
                raise Rejected("地图、策略或限速也改了，须重新启动会话：先执行 g1-agent nav down，再 nav up")
            self.cfg = settings
            self.publish_status()

    async def command(self, peer, op, args):
        if op == "location.get":
            self.expire()
            snap = self.nav.snapshot()
            why = snap.issue(self.cfg.map_id, self.goal)
            if why:
                return dict(known=False, places=[], reason=why)
            ranks = [dict(place=name, distance_m=math.dist(snap.pose[:2], point[:2]))
                     for name, point in self.cfg.places.items()]
            return dict(known=True, places=sorted(ranks, key=lambda p: p["distance_m"]))
        return await super().command(peer, op, args)

    def cancel(self, code):
        if self.cancel_code:
            return
        super().cancel(code)
        if self.active["capability_id"] == CAPABILITY:
            self._close_gate()
        elif self.gesture and self.gesture.active:
            (self.gesture.latch_stop if self.latch else self.gesture.cancel)(code)

    def _close_gate(self):
        if not self.closing:
            self.closing = True
            self.cancel_deadline = time.monotonic() + self.cfg.cancel_timeout_s
            snap = self.nav.snapshot()
            if self.goal and not (snap.goal == self.goal and snap.state in TERMINAL):
                self.nav.cancel(self.goal)  # nonblocking, including while goal acceptance is pending

    def _owns(self):
        s = self.op.status
        auth = s["automation"]
        return s["owns_control"] and auth["source"] == "navigation" and auth["revision"] == self.revision

    def _same_authority(self):
        auth = self.op.status["automation"]
        if self.braking and not auth.get("braking"):
            # UpdateAuthority advances once more when our smooth release finishes.
            self.braking = False
            if self.op.returned and auth["source"] == "none" and not self.issue():
                self.revision += 1
        return self.revision == auth["revision"]

    async def forward(self):
        """Final check and send share a single event-loop turn. No raw Twist passthrough."""
        self.expire()
        if (not self.active or self.latch or not self.authorized or self.closing or not self.goal
                or self.active["epoch"] != self.epoch or self.holder is None or not self._owns()):
            return
        snap = self.nav.snapshot()
        sample = snap.sample
        now = time.monotonic()
        axes = ZERO
        ttl = min(COMMAND_AGE, self.cfg.velocity_ttl_s, self.deadline - now)
        if (sample and sample.goal == self.goal == snap.goal and snap.state == "running"
                and not self.issue() and not snap.issue(self.cfg.map_id, self.goal)
                and not snap.lapsed(self.basis) and vector(sample.axes)
                and 0 <= now - sample.at < self.cfg.velocity_ttl_s):
            ttl = min(ttl, self.cfg.velocity_ttl_s - (now - sample.at), snap.valid_until - now)
            if ttl >= MIN_COMMAND:
                axes = shape(sample.axes, self.cfg.limits, min_angular_velocity=self.cfg.min_angular_velocity,
                             allow_reverse=self.cfg.allow_reverse)
        await self.op.request("velocity", vx=axes[0], vy=axes[1], wz=axes[2],
                              valid_for_ms=int(max(MIN_COMMAND, ttl) * 1000))

    async def _begin(self):
        if not self.can_start() or self.op.status["automation"]["revision"] != self.revision:
            self.disarm()
            return
        await self.op.request("acquire")
        await self.op.refresh()
        self.expire()
        self.revision += 1  # operator_service increments revision on exclusive acquisition
        if (not self._owns() or not self.authorized or self.closing or self.issue()
                or not self.resting or not self.available(CAPABILITY)):
            self.disarm()
            return
        self.last_renew = time.monotonic()
        goal = uuid.uuid4().hex
        try:
            self.nav.start(goal, self.cfg.places[self.active["args"]["place"]], self.cfg.map_id, self.basis)
        except Rejected as why:
            self._interrupt(str(why))
            return
        self.goal = goal
        self.phase("running")

    async def _poll(self):
        try:
            await self.op.refresh()
            if self.voice and not self.performing:
                await self._keep_voice()
            self.expire()
            if self.authorized and not self.performing:
                if self.manual or not self._same_authority():
                    self.disarm()
                elif why := self.nav.snapshot().lapsed(self.basis) or self._interruption():
                    self._interrupt(why)
            if self.active:
                await self._drive()
        except (Rejected, OSError, asyncio.TimeoutError, aiohttp.ClientError) as exc:
            # A timed-out RPC may have succeeded. Never replay it or report a confirmed stop.
            logging.error("导航控制请求失败 %s", exc)
            self.latch_stop("control_lost")
            if self.performing:
                self._collect_gesture(lost=True)
            elif self.active:
                self._end("failed", "blocked", False)
        self.publish_status()

    async def _drive(self):
        if self.active["capability_id"] != CAPABILITY:
            self._drive_gesture()
            return
        try:
            if not self.closing:
                await self._advance_goal()
            if self.closing:
                await self._settle()
        except Rejected:
            # An explicit refusal may be a takeover. Check ownership before braking.
            await self.op.refresh()
            if self.manual:
                self.disarm()
            elif self.op.status["owns_control"] and not self.closing:
                self.latch_stop("control_lost")
            else:
                raise
            await self._settle()

    def close(self):
        if self.performing:
            self.performing.cancel()
        super().close()

    def _drive_gesture(self):
        if self.performing:
            self._collect_gesture()
            return
        name, key = self.active["capability_id"], self.active["action_key"]
        if self.cancel_code:
            self.complete("canceled", self.cancel_code, True, unverified(name))
        elif not self.can_start() or self.op.status["automation"]["revision"] != self.revision:
            self.complete("failed", "blocked", True, unverified(name))
        else:
            self.performing = asyncio.create_task(self._perform(name, key))

    def _collect_gesture(self, *, lost=False):
        """Take the finished gesture's receipt once navigation may own the walking policy again."""
        if not self.performing.done():
            return
        outcome, revision, why = self.performing.result()
        current = self.op.status["automation"]["revision"]
        if revision is not None and current < revision and not lost:
            return  # our snapshot is older than the handover
        self.performing = self.gesture = None
        self.complete(*outcome)
        if not outcome[2]:
            self.latch_stop("control_lost")
        elif current == revision:
            if self.authorized:
                self.revision = revision
        else:
            self.disarm(why)
        self.check_basis()  # in this turn, before another action can be accepted

    async def _keep_voice(self):
        """Keep the voice session alive. Only nav arm authorizes: a grant issued on the phone is withdrawn."""
        if self.op.status["automation"]["grant"]:
            await self.voice.refresh()
            revision = await self._withdraw_grant(self.revision)
            await self.op.refresh()
            if revision is not None:
                self.revision = revision
        elif time.monotonic() - self.voice.updated >= VOICE_REFRESH_S:
            await self.voice.refresh()

    async def _withdraw_grant(self, base):
        """End any voice grant issued since base. Return the revision after it, or None if control changed.

        A takeover withdraws the grant, so holding the one issued right after base rules a takeover out.
        """
        auth = self.voice.status["automation"]
        expected = base
        if auth["grant"]:
            expected = auth["revision"] + 1 if auth["grant"] == base + 1 else None
            await self.voice.request("voice_disarm")
            await self.voice.refresh()
            auth = self.voice.status["automation"]
        return expected if auth["revision"] == expected and auth["source"] == "none" else None

    async def _perform(self, name, key):
        """Return (receipt, authority revision navigation may continue from or None, why not)."""
        op, base, body, revision, why = self.voice, self.revision, None, None, ""
        outcome = ("failed", "blocked", True, unverified(name))
        try:
            await op.refresh()
            body = self.gesture = Gesture(self, op, disabled=self.disabled, authorized=False, home=self.cfg.policy)
            body.emit = lambda event, data: event == "action.state" and self.phase(data["state"])
            end = time.monotonic() + GRANT_WAIT_S
            while not (op.status["automation"].get("can_grant") and body.can_start()):
                if self.cancel_code or time.monotonic() >= end:
                    raise Rejected(op.issue() or "关节尚未静止")
                await asyncio.sleep(.05)
                await op.refresh()
            body.expire()
            if self.cancel_code or op.status["automation"]["revision"] != base:
                raise Rejected("授权前状态已变化")
            # The operator's navigation authorization covers these gestures, one grant for each.
            await body.authorize(True)
            if self.cancel_code:
                raise Rejected("动作已取消")
            if body.grant != base + 1:
                raise Rejected("授权期间换过控制方")  # a later grant was not given for this gesture
            peer = object()
            lease = await body.command(peer, "lease.acquire", {})
            await body.command(peer, "action.submit",
                               dict(action_key=key, epoch=lease["epoch"], capability_id=name, args={}))
            while body.active:
                await body.poll()
                await asyncio.sleep(.05)
            record = body.actions[key]
            outcome = tuple(record[field] for field in ("state", "code", "halted", "result"))
        except Exception as exc:  # any failure must become a receipt, never an unobserved task
            logging.warning("动作没有完成：%s", exc or type(exc).__name__)
            moving = body is not None and (body.active is not None or not body.halted)
            state, code = ("canceled", self.cancel_code) if self.cancel_code else ("failed", "blocked")
            outcome = ("failed" if moving else state, code, not moving, unverified(name))
        try:
            revision, why = await self._hand_back(base, body)
        except Exception as exc:
            logging.warning("动作结束后没有确认交还控制权：%s", exc or type(exc).__name__)
            why = "动作后未确认交还控制权"
        return outcome, revision, why

    async def _hand_back(self, base, body):
        """Return (revision navigation may continue from or None, why not) once the gesture has ended."""
        await self.voice.refresh()
        end = time.monotonic() + HANDBACK_S
        while self.voice.status["automation"]["returning"] and time.monotonic() < end:
            await asyncio.sleep(.05)
            await self.voice.refresh()
        revision = await self._withdraw_grant(base)
        why = body.withdrawn if body else ""
        if self.voice.status["policy"] != self.cfg.policy:
            return None, why or "动作中途停下，还没回到行走策略，要在遥控端切回"
        return revision, why

    async def _advance_goal(self):
        if not self.goal:
            await self._begin()
            return
        snap = self.nav.snapshot()
        if not self._owns():
            self.disarm()
        elif time.monotonic() - self.started >= MAX_DURATION:
            self.cancel("timeout")
        elif snap.goal != self.goal or snap.state == "lost":
            self.cancel("goal_lost")
        elif snap.state in TERMINAL:
            self._close_gate()
        elif snap.state == "sending" and time.monotonic() - self.started > 3:
            self.cancel("timeout")
        else:
            if time.monotonic() - self.last_renew > .2:
                await self.op.request("renew")
                self.last_renew = time.monotonic()
            await self.forward()

    async def _settle(self):
        # Never send even a zero to a human who took over. Never wait for Nav2 before releasing.
        if self.op.status["owns_control"]:
            try:
                await self.op.request("velocity", vx=0., vy=0., wz=0., valid_for_ms=100)
            except Rejected:
                await self.op.refresh()
                self.output_failed = not self.manual
        if self.op.status["owns_control"]:
            await self.op.request("release")
            await self.op.refresh()
            self.revision += 1
            self.braking = self.op.status["automation"].get("braking", False)
        if self.manual:
            self.disarm()
        snap = self.nav.snapshot()
        terminal = not self.goal or (snap.goal == self.goal and snap.state in TERMINAL)
        # A human may deliberately keep walking. Confirm only the sources of
        # this action; status.stopped still reflects actual motion feedback.
        if (terminal and not self.output_failed and self.manual and not self.latch
                and self.op.status["automation"]["source"] == "manual"):
            self._end("canceled", "ownership_lost", True)
            return
        settled = not self.op.status["owns_control"] and self._handover_stopped()
        if terminal and settled and not self.output_failed:
            if self.cancel_code:
                canceled = self.cancel_code in ("brain_cancel", "stop", "ownership_lost", "lease_expired", "agent_exit")
                self._end("canceled" if canceled else "failed", self.cancel_code, True)
            elif snap.state != "succeeded":
                self._end("failed", "navigation_failed", True)
            else:
                why = self._arrival_problem(snap)
                if why and time.monotonic() - self.handover[1] < ARRIVAL_WAIT_S:
                    return  # let one observation sampled after the handover cross normal transport delay
                if why:
                    logging.warning("导航到达位置无法确认 %s", why)
                    self._end("failed", "position_unknown", True)
                else:
                    target = self.cfg.places[self.active["args"]["place"]]
                    distance = math.dist(target[:2], snap.pose[:2])
                    if distance <= self.cfg.arrival_tolerance_m:
                        self._end("succeeded", "completed", True, distance)
                    else:
                        self._end("failed", "off_goal", True, distance)
        elif self.output_failed or time.monotonic() >= self.cancel_deadline:
            self.latch_stop("cancel_timeout")
            self._end("failed", "cancel_timeout", False)

    def _arrival_problem(self, snap):
        """Why this pose cannot verify arrival, or "" when it can."""
        if self.handover is None or self.handover_ns is None:
            return "尚未确认交权"
        if snap.pose is None or not snap.pose_ns:
            return "定位不可用"
        if snap.pose_ns <= self.handover_ns[1] or snap.pose[2] < self.handover[1]:
            return "交权后尚无新的定位观测"
        age = (self.nav.now_ns() - snap.pose_ns) / 1e9
        if not 0 <= age <= .5:
            return f"定位观测源时间不在有效窗口内（{age:+.2f} s）"
        return snap.issue(self.cfg.map_id, self.goal)

    def _end(self, state, code, halted, distance=None):
        effect = dict(effect="place_reached", verdict="unverified", evidence=[])
        if distance is not None:
            effect.update(verdict="verified" if distance <= self.cfg.arrival_tolerance_m else "contradicted",
                          target=dict(distance_to_goal_m=0.),
                          tolerance=dict(distance_to_goal_m=self.cfg.arrival_tolerance_m))
            effect["evidence"].append(dict(source="map", closed_loop=True, measured=dict(distance_to_goal_m=distance)))
        else:
            effect["evidence"].append(dict(source="nav2", closed_loop=False))
        self.goal = None
        self.closing = False
        self.complete(state, code, halted, dict(effects=[effect]))
