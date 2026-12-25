#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""G1 named goals over a same-user Unix socket. Only Nav2 owns path execution."""

import asyncio
import json
import math
from pathlib import Path
import signal
import socket
import time

from action_msgs.msg import GoalStatus
from nav2_msgs.action import NavigateToPose
import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
import yaml

from g1_navigation_client import default_socket


def load_places(path):
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    places = {}
    for name, pose in data["places"].items():
        values = tuple(pose[key] for key in ("x", "y", "yaw"))
        if not isinstance(name, str) or not name.strip() or not all(
                type(v) in (int, float) and math.isfinite(v) for v in values):
            raise ValueError(f"Invalid place: {name}")
        places[name] = values
    if not places:
        raise ValueError("No navigation places configured")
    return places


class NavigationServer(Node):

    def __init__(self):
        super().__init__("g1_navigation_server")
        path = self.declare_parameter("places_file", "").value
        self.places = load_places(path or Path(__file__).resolve().with_name("g1_nav_places.yaml"))
        address = self.declare_parameter("socket_path", "").value
        self.socket_path = Path(address or default_socket())
        self.nav = ActionClient(self, NavigateToPose, "navigate_to_pose")
        self.tasks = {}
        self.active = None
        self.goal_handle = None

    def dispatch(self, msg):
        if not isinstance(msg, dict):
            return dict(ok=False, code="invalid_request")
        op = msg.get("op")
        if op == "list_places":
            return dict(ok=True, places=list(self.places))
        if op == "get_navigation_health":
            ready = self.nav.server_is_ready()
            return dict(ok=True, available=ready, nav2_ready=ready,
                        reason="" if ready else "nav2_unavailable")
        if op not in ("navigate_to_place", "get_navigation_status", "cancel_navigation"):
            return dict(ok=False, code="unknown_operation")
        key = msg.get("task_id")
        if not isinstance(key, str) or not key.strip() or len(key) > 128:
            return dict(ok=False, code="invalid_task_id")
        task = self.tasks.get(key)
        if op == "navigate_to_place":
            place = msg.get("place")
            if task is not None:
                if task["place"] != place:
                    return dict(ok=False, code="task_id_reused")
            elif not isinstance(place, str) or place not in self.places:
                return dict(ok=False, code="unknown_place")
            elif self.active is not None:
                return dict(ok=False, code="busy")
            elif not self.nav.server_is_ready():
                return dict(ok=False, code="nav2_unavailable")
            else:
                task = self.start(key, place)
        elif task is None:
            return dict(ok=False, code="unknown_task")
        elif op == "cancel_navigation" and task is self.active:
            if task["state"] != "canceling":
                task.update(state="canceling", code="brain_cancel")
                self.cancel_deadline = time.monotonic() + 2
                self.cancel_request = None
        return dict(ok=True, **task)

    def start(self, key, place):
        x, y, yaw = self.places[place]
        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = "map"
        goal.pose.header.stamp = self.get_clock().now().to_msg()
        pose = goal.pose.pose
        pose.position.x, pose.position.y = float(x), float(y)
        pose.orientation.z, pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        task = dict(task_id=key, place=place, state="accepted", code="")

        def feedback(msg):
            if self.active is task and task["state"] == "running":
                f = msg.feedback
                if math.isfinite(f.distance_remaining):
                    task.update(distance_remaining_m=f.distance_remaining,
                                recovery_count=f.number_of_recoveries)

        self.pending = self.nav.send_goal_async(goal, feedback_callback=feedback)
        self.tasks[key] = self.active = task
        if len(self.tasks) > 64:
            del self.tasks[next(iter(self.tasks))]
        return task

    def tick(self):
        # Keep the task reserved until Nav2 confirms a terminal result, even when
        # cancellation arrived before the goal response or was rejected by Nav2.
        task = self.active
        if task is None:
            return
        if task["state"] == "canceling":
            if self.goal_handle is not None:
                if self.cancel_request is None:
                    self.cancel_request = self.goal_handle.cancel_goal_async()
                elif (self.cancel_request.done() and
                      not self.cancel_request.result().goals_canceling):
                    task.update(state="running", code="cancel_rejected")
                    task.pop("cancel_unconfirmed", None)
            if task["state"] == "canceling" and time.monotonic() >= self.cancel_deadline:
                task["cancel_unconfirmed"] = True
        if not self.pending.done():
            return
        if self.goal_handle is None:
            handle = self.pending.result()
            if not handle.accepted:
                task.pop("cancel_unconfirmed", None)
                task.update(state="failed", code="goal_rejected")
                self.active = None
                return
            self.goal_handle = handle
            self.pending = handle.get_result_async()
            if task["state"] != "canceling":
                task.update(state="running")
            return
        status = self.pending.result().status
        task.pop("cancel_unconfirmed", None)
        if status == GoalStatus.STATUS_SUCCEEDED:
            task.update(state="succeeded", code="completed")
        elif status == GoalStatus.STATUS_CANCELED:
            code = "brain_cancel" if task["state"] == "canceling" else "nav2_canceled"
            task.update(state="canceled", code=code)
        else:
            task.update(state="failed", code="nav2_aborted")
        self.active = self.goal_handle = None

    async def serve_request(self, reader, writer):
        try:
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=2)
                reply = self.dispatch(json.loads(line))
            except (ValueError, asyncio.TimeoutError):
                reply = dict(ok=False, code="invalid_request")
            writer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode())
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def run(self):
        # Keep ROS and socket callbacks on one thread. Bind explicitly so a second
        # process cannot silently unlink the socket of a running navigation server.
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        path = self.socket_path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.bind(str(path))
            try:
                path.chmod(0o600)
                server = await asyncio.start_unix_server(self.serve_request, sock=sock, limit=4096)
                async with server:
                    self.get_logger().info(f"Navigation socket: {path}")
                    while not stop.is_set():
                        rclpy.spin_once(self, timeout_sec=0)
                        self.tick()
                        await asyncio.sleep(0.005)
                if self.active is not None:
                    self.get_logger().warning(
                        f"Exiting with task {self.active['task_id']} pending. "
                        "Nav2 may continue running the goal.")
            finally:
                path.unlink(missing_ok=True)


def main():
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = NavigationServer()
    try:
        asyncio.run(node.run())
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
