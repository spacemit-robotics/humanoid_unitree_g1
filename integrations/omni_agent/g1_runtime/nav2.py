# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""ROS 2 input for G1 place navigation. No operator credential, velocity publisher or public goal RPC."""

from dataclasses import replace
import math
import threading
import time

from .localization import Localization
from .navigation import Snapshot, TERMINAL, Velocity
from .operator import Rejected

ACTION = "/navigate_to_pose"
STATUS = ACTION + "/_action/status"


class Nav2(Localization):
    """One ROS executor owns the goal handle. The body never waits on discovery or ROS callbacks."""

    def __init__(self, settings):
        self.velocity_ttl_s = settings.velocity_ttl_s
        self.dead_reckoning_m = settings.dead_reckoning_m
        self.max_pose_variance = settings.max_pose_variance
        import rclpy
        from action_msgs.msg import GoalStatusArray
        from geometry_msgs.msg import Twist
        from nav2_msgs.action import NavigateToPose
        from rclpy.action import ActionClient
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        from rclpy.signals import SignalHandlerOptions
        from unique_identifier_msgs.msg import UUID

        self.lock = threading.Lock()
        self.state = Snapshot(0., "等待 ROS 2")
        self.request = self.handle = self.canceling = None
        self.active = set()
        self.accepted_ns = 0
        self.feedback_at = -math.inf
        self._goal = NavigateToPose.Goal
        self._uuid = UUID
        self.context = rclpy.Context()
        rclpy.init(args=[], context=self.context, signal_handler_options=SignalHandlerOptions.NO)
        self.node = node = rclpy.create_node("g1_agent_navigation", context=self.context)
        self.client = ActionClient(node, NavigateToPose, ACTION)
        self.observe(node)
        # Humble's executor discards MessageInfo. Take the latest sample on an unspun
        # reader so both Humble and Jazzy enforce the original DDS publication time.
        self.reader = rclpy.create_node("g1_agent_velocity", context=self.context, start_parameter_services=False)
        self.velocity = self.reader.create_subscription(
            Twist, "/cmd_vel", lambda _: None, QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))
        node.create_subscription(GoalStatusArray, STATUS, self._statuses,
                                 QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        node.create_timer(.05, self._tick)
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(node)
        self.thread = threading.Thread(target=self.executor.spin, name="g1-nav2", daemon=True)
        self.thread.start()

    def close(self):
        # Let a pending acceptance callback cancel our goal, even on control link loss.
        end = time.monotonic() + 1.
        while self.snapshot().state == "canceling" and self.thread.is_alive() and time.monotonic() < end:
            time.sleep(.02)
        self.executor.shutdown(timeout_sec=1)
        self.thread.join(timeout=1)
        if not self.thread.is_alive():
            self.reader.destroy_node()
            self.node.destroy_node()
            self.context.try_shutdown()

    def snapshot(self):
        with self.lock:
            return self.state

    def start(self, goal, pose, map_id, basis):
        """Queue a goal. It is sent only while the authorization given on this basis holds, see Snapshot.lapsed."""
        with self.lock:
            if why := self.state.issue(map_id) or self.state.lapsed(basis):
                raise Rejected(why)
            self.state = replace(self.state, goal=goal, state="sending", sample=None)
            self.request = (goal, pose, map_id, basis)

    def cancel(self, goal):
        with self.lock:
            if goal == self.state.goal and self.state.state not in TERMINAL:
                self.state = replace(self.state, state="canceling", sample=None)

    def _finish(self, goal, outcome):
        with self.lock:
            if goal == self.state.goal:
                self.state = replace(self.state, state=outcome, sample=None)
                self.handle = None

    def _result(self, goal, future):
        try:
            outcome = {4: "succeeded", 5: "canceled", 6: "aborted"}.get(future.result().status, "lost")
        except Exception:
            outcome = "lost"
        self._finish(goal, outcome)

    def _accepted(self, goal, future):
        try:
            handle = future.result()
        except Exception:
            self._finish(goal, "lost")
            return
        if not handle.accepted:
            self._finish(goal, "rejected")
            return
        with self.lock:
            self.handle = handle
            self.accepted_ns = time.time_ns()
            if self.state.state == "sending":
                self.state = replace(self.state, state="running")
        handle.get_result_async().add_done_callback(lambda future: self._result(goal, future))
        self._cancel_pending()  # stop may have arrived before the goal handle

    def _cancel_pending(self):
        snap = self.snapshot()
        if snap.state == "canceling" and self.handle and self.canceling != snap.goal:
            self.canceling = snap.goal
            self.handle.cancel_goal_async()  # only the result callback establishes termination

    def _feedback(self, goal):
        if self.snapshot().goal == goal:
            self.feedback_at = time.monotonic()

    def _send(self, goal, target, map_id, basis):
        snap = self.snapshot()
        if snap.state == "canceling":
            self._finish(goal, "canceled")
            return
        if snap.issue(map_id, goal) or snap.lapsed(basis):
            self._finish(goal, "rejected")
            return
        x, y, yaw = target
        msg = self._goal()
        msg.pose.header.frame_id = "map"
        msg.pose.pose.position.x, msg.pose.pose.position.y = float(x), float(y)
        msg.pose.pose.orientation.z = math.sin(yaw / 2)
        msg.pose.pose.orientation.w = math.cos(yaw / 2)
        self.feedback_at = -math.inf
        try:
            future = self.client.send_goal_async(
                msg, goal_uuid=self._uuid(uuid=list(bytes.fromhex(goal))),
                feedback_callback=lambda _: self._feedback(goal))
            future.add_done_callback(lambda f: self._accepted(goal, f))
        except Exception:
            self._finish(goal, "lost")

    def _statuses(self, msg):
        live = {bytes(s.goal_info.goal_id.uuid).hex(): s.status for s in msg.status_list if s.status in (1, 2, 3)}
        self.active = {goal for goal, status in live.items() if status != 3}
        with self.lock:
            foreign = bool(live.keys() - {self.state.goal})
            # Counted, because a short-lived foreign goal must still end the authorization.
            self.state = replace(self.state, foreign=foreign,
                                 intrusions=self.state.intrusions + (foreign and not self.state.foreign),
                                 sample=self.state.sample if self.active == {self.state.goal} else None)

    def _velocity(self, msg, info):
        # Twist has no goal id. Only admit it in an isolated graph with exactly our active goal.
        now = time.monotonic()
        stamp = info["source_timestamp"]
        age = (time.time_ns() - stamp) / 1e9
        with self.lock:
            s = self.state
            sample = None
            if (s.state == "running" and not s.foreign and not s.problem and self.active == {s.goal}
                    and stamp >= self.accepted_ns and 0 <= age < self.velocity_ttl_s
                    and 0 <= now - self.feedback_at <= 1.):
                sample = Velocity(s.goal, now - age, (msg.linear.x, msg.linear.y, msg.angular.z))
            self.state = replace(s, sample=sample)

    def _graph_problem(self, now):
        if not self.client.server_is_ready():
            return "Nav2 未就绪"
        if self.node.count_publishers(STATUS) != 1:
            return "无法确认 Nav2 目标服务唯一"
        if why := self.map_problem(now):
            return why
        listeners = self.node.get_subscriptions_info_by_topic("/cmd_vel")
        if (len(listeners) != 1 or listeners[0].node_name != self.reader.get_name()
                or listeners[0].node_namespace != "/"):
            return "速度出口不独占，请检查独立速度桥"
        publishers = self.node.get_publishers_info_by_topic("/cmd_vel")
        # Several recovery plugins in a single behavior_server each own a publisher.
        names = [p.node_name for p in publishers
                 if p.node_namespace == "/" and p.topic_type == "geometry_msgs/msg/Twist"]
        nodes = self.node.get_node_names_and_namespaces()
        if (names.count("velocity_smoother") != 1 or len(names) != len(publishers)
                or set(names) - {"velocity_smoother", "behavior_server"}
                or any(nodes.count((name, "/")) != 1 for name in set(names))):
            return "请检查导航速度发布者"
        return ""

    def _tick(self):
        now = time.monotonic()
        issue = self._graph_problem(now)
        with self.lock:
            pose = self._position(now)
            self.state = replace(self.state, at=now, pose=pose, pose_ns=self.odom_ns if pose else 0,
                                 valid_until=self._valid_until() if pose else -math.inf,
                                 problem=issue, map_id=self.map_id, outages=self.outages)
            item, self.request = self.request, None
        if item:
            self._send(*item)
        self._cancel_pending()
        with self.velocity.handle:
            packet = self.velocity.handle.take_message(self.velocity.msg_type, self.velocity.raw)
        if packet:
            self._velocity(*packet)
