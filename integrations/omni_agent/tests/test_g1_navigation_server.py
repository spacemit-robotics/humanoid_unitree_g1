# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Exercise the real Unix socket and ROS action client against an isolated fake Nav2."""

from importlib.util import find_spec
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class Navigation(unittest.TestCase):

    @unittest.skipUnless(find_spec("rclpy") and find_spec("nav2_msgs"),
                         "requires the ROS 2 Python environment with Nav2")
    @patch.dict(os.environ, ROS_LOCALHOST_ONLY="1")
    def test_navigation(self):
        with tempfile.TemporaryDirectory() as folder:
            exercise(Path(folder))


def exercise(tmp_path):
    from nav2_msgs.action import NavigateToPose
    import rclpy
    from rclpy.action import ActionServer, CancelResponse, GoalResponse

    from g1_navigation_client import request

    rclpy.init()
    ns = f"/named_goal_test_{os.getpid()}"
    node = rclpy.create_node("fake_nav2", namespace=ns)
    cancels = []
    allow_cancel = True

    def on_cancel(handle):
        cancels.append(handle.goal_id)
        return CancelResponse.ACCEPT if allow_cancel else CancelResponse.REJECT

    goals = []
    reject = False

    def finish(handle):
        if handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.succeed()
        return NavigateToPose.Result()

    server = ActionServer(
        node, NavigateToPose, "navigate_to_pose", execute_callback=finish,
        goal_callback=lambda _: GoalResponse.REJECT if reject else GoalResponse.ACCEPT,
        cancel_callback=on_cancel, handle_accepted_callback=goals.append)
    path = tmp_path / "test.sock"
    proc = subprocess.Popen([
        sys.executable, str(ROOT / "g1_navigation_server.py"), "--ros-args",
        "-p", f"socket_path:={path}", "-r", f"__ns:={ns}",
        "-r", f"/tf:={ns}/tf", "-r", f"/tf_static:={ns}/tf_static"])

    def send(op, **args):
        return request(op, socket_path=str(path), **args)

    def start(task_id="one", place="会议室"):
        return send("navigate_to_place", task_id=task_id, place=place)

    def status(key="one"):
        return send("get_navigation_status", task_id=key)

    def wait_for(condition):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            assert proc.poll() is None
            rclpy.spin_once(node, timeout_sec=0.02)
            if condition():
                return
        raise AssertionError(f"Timed out waiting for {condition}, goals={len(goals)}")

    try:
        wait_for(lambda: path.exists())
        assert send("list_places")["places"] == ["会议室"]
        assert start(place="unknown")["code"] == "unknown_place"
        wait_for(lambda: send("get_navigation_health")["nav2_ready"])
        wait_for(lambda: send("get_navigation_health")["available"])
        assert not goals
        assert start()["state"] == "accepted"
        assert start("two")["code"] == "busy"
        assert start(place="other")["code"] == "task_id_reused"
        wait_for(lambda: status()["state"] == "running")
        assert start()["state"] == "running"
        assert len(goals) == 1
        target = goals[0].request.pose
        assert target.header.frame_id == "map"
        assert (target.pose.position.x, target.pose.position.y) == (5.40, -0.37)
        assert (target.pose.orientation.z, target.pose.orientation.w) == (0.0, 1.0)
        goals[0].publish_feedback(NavigateToPose.Feedback(distance_remaining=2.5))
        wait_for(lambda: status().get("distance_remaining_m") == 2.5)
        # No TF is published in this test. A missing transform must never
        # cause a cancellation, even after the old freshness deadline.
        until = time.monotonic() + 1.3
        wait_for(lambda: time.monotonic() > until)
        assert status()["state"] == "running"
        assert not cancels
        goals[0].execute()
        wait_for(lambda: status()["state"] == "succeeded")
        assert start()["state"] == "succeeded"

        # Cancel while the goal response is outstanding. Keep the slot until
        # the server confirms cancellation, and never cancel an unrelated goal.
        assert start("two")["state"] == "accepted"
        assert send("cancel_navigation", task_id="one")["state"] == "succeeded"
        assert send("cancel_navigation", task_id="two")["state"] == "canceling"
        wait_for(lambda: len(goals) == 2 and goals[1].is_cancel_requested)
        assert start("three")["code"] == "busy"
        goals[1].execute()
        wait_for(lambda: status("two")["state"] == "canceled")
        reject = True
        assert start("three")["state"] == "accepted"
        wait_for(lambda: status("three")["code"] == "goal_rejected")
        assert len(goals) == 2

        reject = False
        assert start("four")["state"] == "accepted"
        wait_for(lambda: status("four")["state"] == "running")
        assert send("cancel_navigation", task_id="missing")["code"] == "unknown_task"
        assert len(cancels) == 1
        allow_cancel = False
        assert send("cancel_navigation", task_id="four")["state"] == "canceling"
        wait_for(lambda: status("four")["code"] == "cancel_rejected")
        assert status("four")["state"] == "running"
        allow_cancel = True
        assert send("cancel_navigation", task_id="four")["state"] == "canceling"
        assert send("cancel_navigation", task_id="four")["state"] == "canceling"
        wait_for(lambda: goals[-1].is_cancel_requested)
        goals[-1].execute()
        wait_for(lambda: status("four")["state"] == "canceled")
        assert status("four")["code"] == "brain_cancel"
        assert len(cancels) == 3

        # Exiting the adapter must not send a cancel request to Nav2.
        assert start("five")["state"] == "accepted"
        wait_for(lambda: status("five")["state"] == "running")
        proc.send_signal(signal.SIGINT)
        deadline = time.monotonic() + 5
        while proc.poll() is None and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.02)
        assert proc.returncode == 0
        assert not goals[-1].is_cancel_requested
        assert len(cancels) == 3
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        proc.wait(timeout=5)
        server.destroy()
        node.destroy_node()
        rclpy.shutdown()
    assert proc.returncode == 0
    assert not path.exists()
