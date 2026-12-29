# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""No ROS, sockets, credentials or physical outputs."""

import time

from g1_runtime.navigation import NavigationBody, Settings, Snapshot, Velocity
from g1_runtime.operator import Rejected
from test_voice_actions import SimulatedHmi


class SimulatedNavigation:
    def __init__(self):
        self.goal = None
        self.state = "idle"
        self.starts = []
        self.cancels = []
        self.problem = ""
        self.foreign = False
        self.map_id = "test-map"
        self.xy = (0.0, 0.0)
        self.age = 0
        self.valid_until = None  # fixed time the localization expires when set
        self.auto_cancel = True
        self.sample = None
        self.outages = self.intrusions = 0
        self.pose_ns = None  # fixed source stamp of the pose observation when set

    def start(self, goal, pose, map_id, basis):
        assert map_id == self.map_id
        if why := self.snapshot().lapsed(basis):
            raise Rejected(why)
        self.goal = goal
        self.starts.append((goal, pose))
        self.state = "running"
        self.sample = None

    def cancel(self, goal):
        assert goal == self.goal
        self.cancels.append(goal)
        if self.auto_cancel:
            self.state = "canceled"

    def now_ns(self):
        return time.monotonic_ns()

    def snapshot(self):
        now = time.monotonic()
        valid_until = now - self.age + .5 if self.valid_until is None else self.valid_until
        if self.xy is None:
            pose, pose_ns = None, 0
        else:
            pose = (*self.xy, now - self.age)
            pose_ns = self.pose_ns if self.pose_ns is not None else time.monotonic_ns() - int(self.age * 1e9)
        return Snapshot(now, self.problem, self.map_id, pose, self.foreign, self.goal, self.state, self.sample,
                        pose_ns=pose_ns, valid_until=valid_until, outages=self.outages, intrusions=self.intrusions)

    def move(self, *axes):
        self.sample = Velocity(self.goal, time.monotonic(), axes)


class NavigationHmi(SimulatedHmi):
    def __init__(self):
        super().__init__()
        self.status["automation"] = dict(source="none", voice="offline", navigation_paused=False,
                                         revision=1, returning=False, grant=0)
        self.neutral_since = time.monotonic() - 1.  # long-standing zero commands
        self.fail_zero = False

    async def refresh(self):
        self.updated = time.monotonic()
        self.track_neutral()

    def transfer(self, source):
        s = self.status
        s.update(owner=source if source != "none" else "", owns_control=source == "navigation")
        s["automation"]["source"] = source
        s["automation"]["revision"] += 1

    async def request(self, op, **args):
        self.calls.append((op, args))
        if op == "acquire":
            assert not self.status["owner"]
            self.transfer("navigation")
        elif op == "release":
            self.transfer("none")
        elif op == "velocity":
            assert self.status["owns_control"]
            if self.fail_zero and not any(args[k] for k in ("vx", "vy", "wz")):
                raise Rejected("simulated driver zero failure")
        elif op != "renew":
            raise AssertionError(op)
        return {}

    @property
    def speeds(self):
        return [(a["vx"], a["vy"], a["wz"]) for name, a in self.calls if name == "velocity"]


def fixture(record=None):
    hmi = NavigationHmi()
    nav = SimulatedNavigation()
    settings = Settings("sonic", "test-map", {"近点": (1., 0., 0.), "远点": (3., 0., 0.)}, (0.4, 0., 0.6))
    body = NavigationBody(hmi, nav, settings, record=record)
    return body, hmi, nav
