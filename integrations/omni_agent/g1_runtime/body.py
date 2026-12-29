# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""One body/1 motion at a time. Only poll() talks to operator_service."""

import asyncio
import json
import logging
import secrets
import sqlite3
import time
from datetime import datetime, timezone

from .catalog import ACTIONS, descriptor
from .operator import MotionNotReady, Rejected

TTL = 2.0
POLICY_BLEND_S = 0.5
ACTION_HISTORY = 32


def now():
    return datetime.now(timezone.utc).isoformat()


class Refusal(Exception):
    pass


class Body:
    output_name = "interaction"

    def __init__(self, operator, *, disabled=None, authorized=True, record=None, home=None):
        self.op = operator
        self.home = home  # policy to return to, under the same lease, after an action completes
        self.control_lock = asyncio.Lock()
        self.grant = 0
        self.policy = operator.status["policy"]
        self.disabled = disabled or {}
        self.boot = secrets.token_hex(12)
        self.epoch = secrets.token_hex(16)
        self.holder = None
        self.deadline = 0
        self.latch = None
        self.record = record
        self.authorized = authorized
        self.withdrawn = ""  # why the last authorization ended, until the operator arms again
        self.actions = {}
        self.retired = None
        self.active = None
        self.idle = asyncio.Event()
        self.idle.set()
        self.halted = True
        self.emit = lambda name, data: None
        self.caps = self.capabilities()
        self.last_state = None

    def action_policy(self, name):
        return next((p for p in self.op.targets(self.policy) if p in ACTIONS[name]), None)

    def key(self, name):
        return ACTIONS[name].get(self.action_policy(name))

    def available(self, name):
        return self.key(name) in self.op.actions(self.action_policy(name))

    def valid_args(self, name, args):
        return args == {}

    @property
    def allowed(self):
        return {name for name in ACTIONS if self.key(name)}

    @property
    def resting(self):
        """Whether the controller is believed to be at rest. Subclasses may widen this."""
        return self.op.settled

    def reset_rest(self):
        self.op.quiet_since = None

    def can_start(self):
        return (self.halted and self.op.idle and self.resting and not self.op.status["owner"]
                and self.op.status["policy"] == self.policy)

    def arm(self):
        if self.authorized or self.active or self.latch or not self.halted:
            raise Rejected("仍在执行、已授权或停止已锁存")
        if not self.can_start():
            raise Rejected(self.op.issue() or "请等待动作结束、策略稳定并释放遥控权")
        self.revoke()
        self.withdrawn = ""
        self.authorized = True
        self.changed()

    def disarm(self, why=""):
        if self.authorized:
            self.withdrawn = why or ("遥控端接管过" if self.manual else self.issue() or "控制权状态变化")
            logging.warning("撤回授权：%s", self.withdrawn)
            self.authorized = False
            self.revoke()
            if self.active:
                self.cancel("ownership_lost")
            self.changed()

    def capabilities(self):
        caps = []
        allowed = self.allowed
        for name in ACTIONS:
            if name in allowed:
                cap = descriptor(name)
                if name in self.disabled:
                    cap.update(available=False, unavailable_reason=self.disabled[name])
                elif not self.available(name):
                    cap.update(available=False, unavailable_reason="当前动作目录未开放")
                caps.append(cap)
        return caps

    @property
    def manual(self):
        return bool(self.op.status["owner"]) and not self.op.status["owns_control"]

    def ownership_reason(self):
        if self.op.status.get("automation", {}).get("source") == "navigation":
            return "导航控制中"
        return "人工遥控中" if self.manual else "仅对话，等待操作员授权"

    def issue(self):
        return self.op.issue()

    def stop_failures(self):
        return [] if not self.active and self.halted and self.op.returned and self.resting else [self.output_name]

    def state(self):
        issue = self.issue()
        owner = self.authorized and not self.latch and not self.manual
        ready = self.can_start() and not self.active and owner
        return dict(
            contract="body/1",
            robot_id="g1",
            boot=self.boot,
            epoch=self.epoch,
            lease=dict(held=self.holder is not None, remaining_s=max(0, self.deadline - time.monotonic())),
            latch=self.latch or dict(latched=False, reason=None, since=None),
            owned=owner,
            ownership_reason=None if owner else self.ownership_reason(),
            ready=not issue,
            issues=[issue] if issue else [],
            motion_ready=ready,
            blockers=[] if ready else [issue or ("等待收稳" if not self.resting else "动作未结束或未交权")],
            stopped=not self.stop_failures(),
            active_actions=[self.active["action_key"]] if self.active else [],
        )

    def changed(self):
        state = self.state()
        # Countdown alone isn't an event.
        marker = dict(state, lease=state["lease"]["held"])
        if marker != self.last_state:
            self.last_state = marker
            self.emit("state.changed", state)

    @property
    def stop_requested(self):
        return self.latch is not None

    def latch_stop(self, reason):
        if not self.stop_requested:
            self.latch = dict(latched=True, reason=reason, since=now())
            self.authorized = False
            self.revoke()
            if self.active:
                self.cancel(reason)
            self.changed()
            if self.record:
                self.record.start(self.latch)

    def revoke(self):
        self.holder = None
        self.deadline = 0
        self.epoch = secrets.token_hex(16)

    def disconnect(self, peer):
        if peer is self.holder:
            if self.active:
                self.latch_stop("lease_expired")
            else:
                self.revoke()
                self.changed()

    def expire(self):
        if self.holder is not None and time.monotonic() >= self.deadline:
            self.disconnect(self.holder)

    def _retire_oldest(self):
        # No action is running here. Keep exact boot-wide idempotency without
        # retaining every result and sensor sample in the resident process.
        if self.retired is None:
            db = sqlite3.connect("", isolation_level=None)  # Private, temporary, deleted on close.
            db.execute("PRAGMA cache_size = -128")
            db.execute("CREATE TABLE retired (key TEXT PRIMARY KEY, epoch, capability, state, args) WITHOUT ROWID")
            self.retired = db
        key = next(iter(self.actions))
        a = self.actions[key]
        values = (key, a["epoch"], a["capability_id"], a["state"], json.dumps(a["args"]))
        self.retired.execute("INSERT INTO retired VALUES (?, ?, ?, ?, ?)", values)
        del self.actions[key]

    def close(self):
        if self.retired is not None:
            self.retired.close()

    async def command(self, peer, op, args):
        self.expire()
        if op == "status":
            return self.state()
        if op == "stop":
            self.latch_stop("stop")
            failures = []
            try:
                await asyncio.wait_for(self.idle.wait(), 2.5)
            except asyncio.TimeoutError:
                failures.append("cancel")
            persisted = self.record is None or await self.record.confirmed()
            failures.extend(self.stop_failures())
            return dict(latched=True, persisted=persisted, stopped=not failures, epoch=self.epoch, failures=failures)
        if op == "actions.list":
            return dict(actions=list(self.actions.values()))
        if op == "action.get":
            record = self.actions.get(args.get("action_key"))
            if not record:
                raise Refusal("not_found")
            return record
        if op not in ("lease.acquire", "lease.renew", "lease.release", "action.submit", "action.cancel"):
            raise Refusal("unsupported")
        if self.latch or not self.authorized:
            raise Refusal("stop_latched" if self.latch else "blocked")
        if op == "lease.acquire":
            if self.manual:
                raise Refusal("blocked")
            if self.holder is not None:
                raise Refusal("lease_held")
            self.holder = peer
            self.deadline = time.monotonic() + TTL
            self.changed()
            return dict(epoch=self.epoch, ttl_s=TTL)
        if self.holder is not peer:
            raise Refusal("not_lease_holder")
        if op != "action.cancel" and args.get("epoch") != self.epoch:
            raise Refusal("stale_epoch")
        if op == "lease.renew":
            self.deadline = time.monotonic() + TTL
            return dict(remaining_s=TTL)
        if op == "lease.release":
            self.disconnect(peer)
            return {}
        key = args.get("action_key")
        if not isinstance(key, str) or not 0 < len(key) <= 128:
            raise Refusal("bad_request")
        record = self.actions.get(key)
        if record is None and self.retired is not None:
            try:
                query = "SELECT epoch, capability, state, args FROM retired WHERE key = ?"
                row = self.retired.execute(query, (key,)).fetchone()
            except sqlite3.Error as error:
                raise Refusal("blocked") from error
            if row:
                record = dict(epoch=row[0], capability_id=row[1], state=row[2], args=json.loads(row[3]))
        if op == "action.cancel":
            if not record:
                raise Refusal("not_found")
            if self.active is record:
                self.cancel("brain_cancel")
        elif record:
            if any(args.get(k) != record[k] for k in ("args", "epoch", "capability_id")):
                raise Refusal("action_key_reused")
        else:
            name = args.get("capability_id")
            if not isinstance(name, str) or name not in self.allowed:
                raise Refusal("unsupported_capability")
            if not self.valid_args(name, args.get("args")):
                raise Refusal("invalid_args")
            if self.active:
                raise Refusal("busy")
            if not self.can_start():
                raise Refusal("blocked")
            if name in self.disabled or not self.available(name):
                raise Refusal("unavailable")
            if len(self.actions) >= ACTION_HISTORY:
                try:
                    self._retire_oldest()
                except sqlite3.Error as error:
                    raise Refusal("blocked") from error
            record = dict(
                action_key=key,
                capability_id=name,
                epoch=self.epoch,
                args=dict(args["args"]),
                state="accepted",
                code=None,
                result=None,
                halted=None,
                accepted_at=now(),
                finished_at=None,
            )
            self.actions[key] = self.active = record
            self.idle.clear()
            self.cancel_code = None
            self.started = time.monotonic()
            self.request_id = None
            self.cancel_sent = False
            self.returned_at = None
            self.handover = None
            self.motion_id = None
            self.switch_to = None
            self.changed()
        return dict(action_key=key, state=record["state"])

    def phase(self, state):
        if self.active["state"] != state:
            self.active["state"] = state
            self.emit("action.state", dict(action_key=self.active["action_key"], state=state))

    def cancel(self, code):
        if self.cancel_code is None:
            self.cancel_code = code
            self.cancel_deadline = time.monotonic() + 2.5
            self.phase("canceling")

    def finish(self, state, code, halted=True):
        a = self.active
        # Playback feedback cannot establish that a physical pose was reached.
        effect = descriptor(a["capability_id"])["expected_effects"][0]
        result = dict(
            effects=[
                dict(
                    effect=effect,
                    verdict="unverified",
                    evidence=[dict(source="operator.interaction", closed_loop=False)],
                )
            ]
        )
        if measurement := self.op.measurements():
            result["effects"][0]["evidence"].append(
                dict(source="operator.robot_feedback", closed_loop=True, measured=measurement)
            )
        self.complete(state, code, halted, result)

    def complete(self, state, code, halted, result):
        a = self.active
        a.update(state=state, code=code, halted=halted, result=result, finished_at=now())
        self.active = None
        self.halted = halted
        self.idle.set()
        self.changed()
        self.emit("action.end", a.copy())

    async def authorize(self, enable):
        """Local CLI and web use the same grant. Never run two concurrent HMI receives."""
        async with self.control_lock:
            if not self.op.registered:
                if enable:
                    self.arm()
                else:
                    self.disarm()
                return
            if enable:
                if self.latch or self.active or not self.halted or not self.can_start():
                    raise Rejected("请在当前策略下站稳并交权后再授权")
                await self.op.grant()
            else:
                self.disarm()
                await self.op.request("voice_disarm")
            await self._poll()
            if enable and not self.authorized:
                raise Rejected("未确认运动授权")

    async def poll(self):
        async with self.control_lock:
            await self._poll()

    def _handover_stopped(self, *, min_wait_s=0.):
        # The service may have observed quiet frames before the controller finished.
        # Start our own window on the first terminal snapshot, including after --stop.
        if not self.op.returned:
            self.handover = None
            return False
        s = self.op.status
        marker = (s["policy"], s["interaction"]["sequence"])
        if self.handover is None or self.handover[0] != marker:
            self.handover = (marker, time.monotonic())
            self.reset_rest()
        wait_s = POLICY_BLEND_S if self.switch_to else min_wait_s
        return self.resting and time.monotonic() - self.handover[1] >= wait_s

    async def _poll(self):
        """Serialize HMI writes, while the independent stop connection can revoke at any await."""
        try:
            await self.op.refresh()
        except (OSError, Rejected):
            if self.latch and self.active:
                self.finish("failed", "blocked", halted=False)
                return
            raise
        self.expire()
        s = self.op.status
        grant = s["automation"]["grant"] if self.op.registered else self.grant
        new_grant = grant != self.grant
        if new_grant:
            self.disarm()
            self.grant = grant
        if not self.active and not self.halted and self._handover_stopped():
            self.halted = True
        matching_switch = (
            self.active and self.switch_to and s["owns_control"] and self.authorized
            and s["request"]["sequence"] == self.request_id and s["request"]["operation"] == "policy"
            and s["request"]["phase"] in ("accepted", "completed")
        )
        if matching_switch and s["policy"] == self.switch_to:
            self.policy = self.switch_to
        # Keep the original action catalog until the service reaches the destination.
        unexpected = s["policy"] != self.policy and not (matching_switch and self.op.in_prerequisite)
        why = ("遥控端接管过" if self.manual else "运控策略已切换" if unexpected else self.op.issue()
               or ("语音授权已收回" if self.op.registered and not grant else ""))
        if why:
            self.disarm(why)
        if (self.active and not s["owns_control"]
                and (not self.authorized or (self.switch_to and self.cancel_sent))):
            # After takeover or withdrawal the service owns recovery. Never send
            # another cancel or assume it has finished just because we lost control.
            settled = self._handover_stopped()
            if not settled and time.monotonic() < self.cancel_deadline:
                self.changed()
                return
            if not settled:
                self.disarm()
            self.finish("failed" if self.cancel_code == "timeout" else "canceled", self.cancel_code, settled)
        if not self.active:
            self.policy = s["policy"]
        if grant and not self.authorized:
            if new_grant and not self.latch and not self.active and self.halted and self.can_start():
                self.arm()
            else:
                await self.op.request("voice_disarm")
                # Disarm already starts the HMI return. Never advance or renew
                # based on the pre-disarm snapshot, including during --stop.
                return
        self.publish_status()
        if not self.active:
            return
        name = self.active["capability_id"]
        try:
            if self.request_id is None:
                await self._start(name)
            elif self.switch_to:
                await self._switch_progress(name)
            else:
                await self._advance(name)
        except (Rejected, OSError) as error:
            if self.op.registered and isinstance(error, Rejected) and self.active:
                # Takeover may race any RPC after our last status snapshot.
                await self.op.refresh()
                if not self.op.status["owns_control"] and not self.op.status["automation"]["grant"]:
                    self.disarm()
                    return
                if (isinstance(error, MotionNotReady) and self.op.status["owns_control"]
                        and self.grant and self.op.status["automation"]["grant"] == self.grant):
                    # A fresh controller sample can veto a switch or playback after our last snapshot.
                    # Withdraw this grant. The regular disarm path waits for release and quiet feedback.
                    logging.warning("Voice motion rejected, withdrawing grant: %s", error)
                    self.disarm()
                    await self.op.request("voice_disarm")
                    return
            if not self.latch:
                raise
            # Keep the stop channel alive long enough to deliver a negative receipt.
            self.finish("failed", "cancel_timeout" if self.cancel_sent else "blocked", halted=False)

    def publish_status(self):
        caps = self.capabilities()
        if caps != self.caps:
            self.caps = caps
            self.emit("capabilities.changed", dict(capabilities=caps))
        self.changed()

    async def _start(self, name):
        if self.cancel_code:
            self.finish("canceled", self.cancel_code)
            return
        if not self.can_start() or not self.available(name):
            self.finish("failed", "blocked")
            return
        try:
            await self.op.request("acquire")
        except Rejected:
            # Manual acquire can win the race after the last status read.
            self.disarm()
            self.finish("canceled", "ownership_lost", self.op.idle)
            return
        await self.op.refresh()
        self.expire()
        s = self.op.status
        if not s["owns_control"] or (self.op.registered and (not self.grant or s["automation"]["grant"] != self.grant)):
            self.disarm()
        if (
            not self.authorized
            or not self.op.idle
            or not self.op.settled
            or s["policy"] != self.policy
            or not self.available(name)
            or self.cancel_code
        ):
            if s["owns_control"]:
                await self.op.request("release")
            self.finish("canceled" if self.cancel_code else "failed", self.cancel_code or "blocked", self.op.stopped)
            return
        self.last_renew = time.monotonic()
        target = self.action_policy(name)
        if target != self.policy:
            await self._switch(target)
        else:
            await self._play(name)

    async def _play(self, name):
        self.previous = self.op.status["interaction"]["sequence"]
        reply = await self.op.request("interaction", action=self.key(name))
        self.request_id = reply["request"]["sequence"]

    async def _switch(self, target):
        reply = await self.op.request("policy", policy=target)
        self.request_id = reply["request"]["sequence"]
        self.switch_to = target
        self.switched_at = None

    async def _switch_progress(self, name):
        s = self.op.status
        req = s["request"]
        if not s["owns_control"]:
            raise Rejected("切换期间语音控制权失效")
        if time.monotonic() - self.started > descriptor(name)["max_duration_s"]:
            self.cancel("timeout")
        if self.cancel_code and time.monotonic() >= self.cancel_deadline:
            self.disarm()
            await self.op.request("voice_disarm" if self.op.registered else "release")
            self.finish("failed", "cancel_timeout", halted=False)
            return
        if (req["operation"] != "policy" or req["sequence"] != self.request_id
                or req["phase"] not in ("accepted", "completed")):
            raise Rejected("语音策略切换未确认")
        if self.cancel_code and req["phase"] == "accepted":
            # Clear the pending policy request immediately. The next status tells
            # us whether the service also withdrew the voice grant.
            await self.op.request("release")
            self.cancel_sent = True
            return
        if req["phase"] == "completed":
            if s["policy"] != self.switch_to:
                raise Rejected("切换回执与实际策略不符")
            if self.switched_at is None:
                self.switched_at = time.monotonic()
                self.op.quiet_since = None
            # The controller acknowledges installation before the G1's 0.5 s blend ends.
            if time.monotonic() - self.switched_at >= POLICY_BLEND_S and self.op.idle and self.op.settled:
                self.switch_to = None
                if self.cancel_code or self.policy == self.home:
                    await self._release()
                elif self.key(name) in self.op.actions():
                    await self._play(name)
                else:
                    raise Rejected("切换后动作不可用")
                return
        await self._renew()

    async def _advance(self, name):
        s = self.op.status
        if not s["owns_control"]:
            raise Rejected("语音控制权失效")
        if time.monotonic() - self.started > descriptor(name)["max_duration_s"]:
            self.cancel("timeout")
        if self.cancel_code and time.monotonic() >= self.cancel_deadline:
            raise Rejected("未确认动作收回")
        req, motion = s["request"], s["interaction"]
        operation = "cancel" if self.cancel_sent else "interaction"
        if (
            req["sequence"] != self.request_id
            or req["operation"] != operation
            or req["phase"] not in ("accepted", "completed")
        ):
            raise Rejected("动作请求被替换或未确认")
        # "completed" only acknowledges dispatch. Track the controller's separate
        # interaction sequence until FINISHED, including a new sequence on cancel.
        if req["phase"] == "completed":
            if (
                motion["sequence"] <= self.previous
                or not motion["accepted"]
                or motion["action"] != self.key(name)
                or self.motion_id not in (None, motion["sequence"])
            ):
                raise Rejected("动作回报不匹配")
            self.motion_id = motion["sequence"]
            if motion["phase"] not in ("BLEND_IN", "PLAYING", "HOLDING", "BLEND_OUT", "FINISHED"):
                raise Rejected("未知动作阶段或请求被拒绝")
            if motion["phase"] == "FINISHED":
                if self.returned_at is None:
                    self.returned_at = time.monotonic()
                    self.op.quiet_since = None
                if self.op.settled:
                    if self.home and self.policy != self.home and not self.cancel_code:
                        await self._switch(self.home)
                    else:
                        await self._release()
                    return
                if time.monotonic() - self.returned_at >= 1.5:
                    raise Rejected("收到动作结束，但未确认关节和 IMU 收稳")
            elif self.cancel_code and not self.cancel_sent:
                try:
                    reply = await self.op.request("cancel")
                except Rejected:
                    # Natural completion can win the race with cancel. Check the
                    # exact playback sequence again before reporting any success.
                    await self.op.refresh()
                    current = self.op.status["interaction"]
                    if current["phase"] == "FINISHED" and current["sequence"] == self.motion_id:
                        return
                    raise
                self.previous = self.motion_id
                self.motion_id = None
                self.request_id = reply["request"]["sequence"]
                self.cancel_sent = True
            elif not self.cancel_code:
                self.phase("running")
        await self._renew()

    async def _renew(self):
        if time.monotonic() - self.last_renew >= 0.2:
            await self.op.request("renew")
            self.last_renew = time.monotonic()

    async def _release(self):
        await self.op.request("release")
        await self.op.refresh()
        if self.op.status["owns_control"] or not self.op.idle or not self.op.settled:
            raise Rejected("未确认动作结束")
        self.expire()
        if self.cancel_code:
            self.finish("failed" if self.cancel_code == "timeout" else "canceled", self.cancel_code)
        else:
            self.finish("succeeded", "completed")
