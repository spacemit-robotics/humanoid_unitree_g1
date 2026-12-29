# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Read-only map pose shared by the navigation adapter and the place marker. ROS loads on observe()."""

from collections import deque
import math
from pathlib import Path
import sqlite3
import time

from .navigation import vector

MAP_PARAMETERS = ["Mem/IncrementalMemory", "database_path"]
TRAVEL_STEP_M = .1  # odometry distance from the last anchor that counts as travel
MAP_ASK_TIMEOUT = 8.  # give up on one parameter request after this long; the timer re-asks
MAP_FRESH_S = 5.  # a map-mode confirmation older than this blocks navigation
POSE_VARIANCE = (0, 7, 35)  # x, y and yaw variances in the row-major 6x6 covariance
# A delayed message is old even when it arrives now and carries a newer header stamp.
MAX_AGE_NS = {"odom": 500_000_000, "tf": 1_000_000_000, "fix": 2_000_000_000}
FUTURE_NS = 500_000_000  # tolerated clock difference between this node and a publisher
OUTAGE_NS = 1_000_000_000  # a source silent for longer may have restarted, with its origin somewhere else
JUMP_M, JUMP_M_S = .5, 3.  # odometry moving further than this between two samples has restarted as well


def localized_pose(covariance, limit):
    """Reject RTAB-Map poses without a real covariance (unlocalized ones carry 9999)."""
    return (len(covariance) == 36
            and all(math.isfinite(covariance[i]) and 0. <= covariance[i] <= limit for i in POSE_VARIANCE))


def map_identity(path):
    """Bind places to the first RTAB-Map node, not to a replaceable database filename."""
    uri = Path(path).expanduser().resolve(strict=True).as_uri() + "?mode=ro&immutable=1"
    db = sqlite3.connect(uri, uri=True, timeout=.2)
    try:
        row = db.execute("SELECT id, stamp, time_enter FROM Node ORDER BY id LIMIT 1").fetchone()
        if not row:
            raise ValueError("地图库中没有节点")
        return f"rtabmap:{int(row[0])}@{float(row[1]):.6f}@{row[2]}"
    finally:
        db.close()


def localization_database(reply):
    """Database path RTAB-Map localizes in, or "" while it is mapping. Takes a MAP_PARAMETERS reply."""
    if reply is None:
        raise ValueError("RTAB-Map 参数服务无响应")
    mode, db = reply.values
    fixed = (mode.type == 1 and not mode.bool_value) or (mode.type == 4 and mode.string_value.lower() == "false")
    return db.string_value if fixed else ""


class Localization:
    """Map pose from /odom, map -> odom and /localization_pose, valid only in one fixed RTAB-Map database."""

    def observe(self, node):
        from geometry_msgs.msg import PoseWithCovarianceStamped
        from nav_msgs.msg import Odometry
        from rcl_interfaces.srv import GetParameters
        from rclpy.qos import qos_profile_sensor_data
        from tf2_msgs.msg import TFMessage

        self.node = node
        self._clear()
        self._map_request = lambda: GetParameters.Request(names=MAP_PARAMETERS)
        self.params = node.create_client(GetParameters, "/rtabmap/get_parameters")
        node.create_subscription(Odometry, "/odom", self._odom, qos_profile_sensor_data)
        node.create_subscription(TFMessage, "/tf", self._tf, 100)
        node.create_subscription(PoseWithCovarianceStamped, "/localization_pose", self._fix, 10)
        node.create_timer(1., self._query_map)

    def _clear(self):
        self.stamps, self.heard = {}, {}
        self.outages, self.outage_ns = 0, 0  # how often the fix was dropped, and the stamp the last outage ended
        self.odom = self.transform = None
        self.odom_ns = 0
        self.fixed_at = None  # monotonic time of the last accepted localization pose
        self.travel, self.travel_anchor = 0., None  # odometry distance since that pose was sampled
        self.steps = deque()  # (stamp, distance) for as long as a late localization pose may reach back
        self.map_id, self.mode_at = "", -math.inf
        self.asked, self.ask_at = None, 0.  # the map request waiting for an answer

    def now_ns(self):
        """ROS clock, so source ages follow /clock when use_sim_time is set."""
        return self.node.get_clock().now().nanoseconds

    @staticmethod
    def _stamp_ns(header):
        return header.stamp.sec * 1_000_000_000 + header.stamp.nanosec

    def _taken_at(self, header):
        """Monotonic time a sample was taken. The delay before it arrived counts towards its age."""
        return time.monotonic() - max(0., (self.now_ns() - self._stamp_ns(header)) / 1e9)

    def _fresh(self, key, header):
        age = self.now_ns() - self._stamp_ns(header)
        return -FUTURE_NS <= age <= MAX_AGE_NS[key]

    def _advances(self, key, header):
        # Replaying one observation must not keep a paused simulator localized.
        ns = self._stamp_ns(header)
        if ns <= self.stamps.get(key, 0):
            return False
        self.stamps[key] = ns
        return True

    def _forget_fix(self, ns):
        """Start over at stamp ns: a pose or transform sampled before it may belong to another origin or map.

        The robot has to be recognized again, and an authorization that relied on the old fix ends.
        """
        self.fixed_at, self.travel, self.travel_anchor, self.transform = None, 0., None, None
        self.steps.clear()
        self.outages += 1
        self.outage_ns = max(ns, self.outage_ns)

    def _continues(self, key, header, xy=(0., 0.)):
        """Follow a source through every message, late ones included, and drop the fix when it may have restarted."""
        ns, last = self._stamp_ns(header), self.heard.get(key)
        if last and ns <= last[0]:
            return
        self.heard[key] = ns, xy
        if last and (ns - last[0] > OUTAGE_NS
                     or math.dist(xy, last[1]) > JUMP_M + JUMP_M_S * (ns - last[0]) / 1e9):
            self._forget_fix(ns)

    def _odom(self, msg):
        """Return whether the sample was accepted."""
        p = msg.pose.pose.position
        if (msg.header.frame_id.strip("/") != "odom" or msg.child_frame_id.strip("/") != "base_footprint"
                or not vector((p.x, p.y, 0.))):
            return False
        self._continues("odom", msg.header, (p.x, p.y))
        if self._fresh("odom", msg.header) and self._advances("odom", msg.header):
            self.odom = p.x, p.y, self._taken_at(msg.header)
            self.odom_ns = self._stamp_ns(msg.header)
            if self.travel_anchor is None:
                self.travel_anchor = (p.x, p.y)
            # Standing still sways: only distance from the last anchor counts as travel.
            step = math.dist(self.travel_anchor, (p.x, p.y))
            if step >= TRAVEL_STEP_M:
                self.travel += step
                self.travel_anchor = (p.x, p.y)
                self.steps.append((self.odom_ns, step))
                while self.steps[0][0] < self.odom_ns - MAX_AGE_NS["fix"] - FUTURE_NS:
                    self.steps.popleft()
            return True
        return False

    def _tf(self, msg):
        for tr in msg.transforms:
            if tr.header.frame_id.strip("/") != "map" or tr.child_frame_id.strip("/") != "odom":
                continue
            self._continues("tf", tr.header)
            if (self._stamp_ns(tr.header) >= self.outage_ns
                    and self._fresh("tf", tr.header) and self._advances("tf", tr.header)):
                p, q = tr.transform.translation, tr.transform.rotation
                if not .9 <= math.hypot(q.x, q.y, q.z, q.w) <= 1.1:
                    self.transform = None
                    continue
                yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y**2 + q.z**2))
                self.transform = p.x, p.y, yaw, self._taken_at(tr.header)

    def _fix(self, msg):
        p = msg.pose.pose.position
        if (msg.header.frame_id.strip("/") == "map" and vector((p.x, p.y, p.z))
                and localized_pose(msg.pose.covariance, self.max_pose_variance)
                and self._stamp_ns(msg.header) >= self.outage_ns  # an older image was matched in the old origin or map
                and self._fresh("fix", msg.header) and self._advances("fix", msg.header)):
            self.fixed_at = time.monotonic()
            # The robot kept walking between the image and the arrival of the pose found in it.
            taken = self._stamp_ns(msg.header)
            self.travel = sum(step for at, step in self.steps if at > taken)

    def _position(self, now):
        # A good fix is trusted until odometry travels too far without another one.
        if (not self.odom or not self.transform or self.fixed_at is None
                or self.travel > self.dead_reckoning_m):
            return None
        x, y, at = self.odom
        dx, dy, yaw, stamp = self.transform
        if now - stamp > MAX_AGE_NS["tf"] / 1e9 or now - at > MAX_AGE_NS["odom"] / 1e9:
            return None
        c, s = math.cos(yaw), math.sin(yaw)
        return dx + c * x - s * y, dy + s * x + c * y, at

    def _valid_until(self):
        """Monotonic time the first input of the current position expires, for whoever keeps the position."""
        return min(self.odom[2] + MAX_AGE_NS["odom"] / 1e9, self.transform[3] + MAX_AGE_NS["tf"] / 1e9,
                   self.mode_at + MAP_FRESH_S)

    def _query_map(self):
        if self.asked and time.monotonic() - self.ask_at > MAP_ASK_TIMEOUT:
            # A dropped parameter request must not block every later map check.
            self.node.get_logger().warning(f"RTAB-Map 参数服务 {MAP_ASK_TIMEOUT:.0f} s 未回复，重新询问")
            self.params.remove_pending_request(self.asked)
            self.asked = None
        if not self.asked and self.params.service_is_ready():
            self.asked, self.ask_at = self.params.call_async(self._map_request()), time.monotonic()
            self.asked.add_done_callback(self._map_result)

    def _map_result(self, future):
        if future is not self.asked or time.monotonic() - self.ask_at > MAP_ASK_TIMEOUT:
            return  # too late: RTAB-Map may have changed its mode since, and the timer asks again
        self.asked = None
        try:
            opened = localization_database(future.result())
            identity = map_identity(opened) if opened else ""
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
            # A slow or dropped reply proves nothing about the map; keep the last confirmation
            # until it expires, instead of flapping the blocker on a single timeout.
            self.node.get_logger().warning(f"地图核对失败 {exc}")
            return
        if identity != self.map_id:
            self._forget_fix(self.now_ns())
        self.map_id, self.mode_at = identity, time.monotonic()

    def map_problem(self, now):
        if not self.params.service_is_ready():
            return "找不到 RTAB-Map 参数服务"
        if not self.map_id or now - self.mode_at > MAP_FRESH_S:
            return "需要固定地图和 RTAB-Map 定位模式"
        return ""
