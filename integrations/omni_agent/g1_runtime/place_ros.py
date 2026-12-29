# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Read-only ROS 2 node that measures the current map pose for place marking.

It only subscribes to /odom, /tf and /localization_pose and calls the RTAB-Map
parameter service. It never subscribes to /cmd_vel and never publishes anything,
so it does not disturb an exclusive navigation session's velocity outlet.
"""

import argparse
import json
import math
import sys
import time

from .localization import Localization
from .places import Stillness

POLL_S = .1


class Sensor(Localization):
    """The navigation adapter's map pose, plus heading and a reason while there is none."""

    def __init__(self, node, max_pose_variance=1., dead_reckoning_m=5.):
        self.max_pose_variance = max_pose_variance
        self.dead_reckoning_m = dead_reckoning_m
        self.odom_yaw = 0.
        self.observe(node)

    def _odom(self, msg):
        q = msg.pose.pose.orientation
        # A source without a pose sends a null quaternion. Zero x and y alone are its origin, a valid place.
        if not .9 <= math.hypot(q.x, q.y, q.z, q.w) <= 1.1 or not super()._odom(msg):
            return False
        self.odom_yaw = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y ** 2 + q.z ** 2))
        return True

    def snapshot(self):
        """Return (problem, pose) where pose is (x, y, yaw, monotonic time) in the map frame."""
        now = time.monotonic()
        if why := self.map_problem(now):
            return why, None
        transform, odom_yaw = self.transform, self.odom_yaw
        if not self.odom or not transform:
            return "等待 /odom 和 map → odom", None
        if self.fixed_at is None or self.travel > self.dead_reckoning_m:
            return "还没认出现在的位置（等待 /localization_pose）", None
        position = self._position(now)
        if position is None:
            return "定位或里程计过期", None
        yaw = transform[2] + odom_yaw
        return "", (*position[:2], math.atan2(math.sin(yaw), math.cos(yaw)), position[2])


def measure(*, timeout=20., max_pose_variance=1., dead_reckoning_m=5.):
    """Wait until the robot holds still; return (x, y, yaw, map_id)."""
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.signals import SignalHandlerOptions

    still = Stillness()
    context = rclpy.Context()
    rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node("g1_agent_places", context=context)
    try:
        sensor = Sensor(node, max_pose_variance=max_pose_variance, dead_reckoning_m=dead_reckoning_m)
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)
        try:
            end = time.monotonic() + timeout
            reason = "等待定位"
            while time.monotonic() < end:
                # Callbacks run between two looks at the pose, so that a look never sees half an update.
                look = time.monotonic() + POLL_S
                while (left := look - time.monotonic()) > 0:
                    executor.spin_once(timeout_sec=left)
                reason, pose = sensor.snapshot()
                if reason:
                    still.reset()
                else:
                    still.add(pose[3], pose[0], pose[1], pose[2])
                    state, mean, reason = still.result(time.monotonic())
                    if state == "ready":
                        return (*mean, sensor.map_id)
            raise ValueError(f"{timeout:.0f} s 内未得到静止定位：{reason}")
        finally:
            executor.shutdown(timeout_sec=1)
    finally:
        node.destroy_node()
        context.try_shutdown()


def main(argv=None):
    """Measure once and print one JSON line, so rclpy never loads into the g1-agent process."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("options", help="measure() 的参数，JSON 对象")
    options = json.loads(parser.parse_args(argv).options)
    try:
        *pose, map_id = measure(**options)
    except ImportError as error:
        result = dict(error=f"没有 ROS 2 环境，请在站点 nav.toml 配置 ros_setup（{error}）")
    except ValueError as error:
        result = dict(error=str(error))
    else:
        result = dict(pose=pose, map_id=map_id)
    print(json.dumps(result, ensure_ascii=False))
    return 1 if "error" in result else 0


if __name__ == "__main__":
    sys.exit(main())
