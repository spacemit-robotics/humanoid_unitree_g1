# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Read-only readiness probe for the external navigation stack. Never subscribes to /cmd_vel."""

import argparse
import json
import math
import os
import sqlite3
import sys
import time

from .localization import FUTURE_NS, MAP_PARAMETERS, MAX_AGE_NS, localization_database, map_identity

CMD_VEL_PUBLISHERS = {"velocity_smoother", "behavior_server"}
ODOM_RANGE_M = 1000.  # no site is this large; a diverged FAST-LIO passes it within seconds
CAMERA = "/camera/color/image_raw"  # the topic RTAB-Map is started with
RESTART = "，请执行 g1-agent nav down 再 nav up"


def odometry_problem(sample):
    """Judge the newest (age in seconds, x, y) from /odom, or None when nothing arrived."""
    if sample is None:
        return "收不到 /odom 数据（FAST-LIO 或雷达已停）" + RESTART
    age, x, y = sample
    if not math.hypot(x, y) < ODOM_RANGE_M:  # also true for NaN
        return "里程计已发散，位置不可信" + RESTART
    if age > MAX_AGE_NS["odom"] / 1e9:
        return f"里程计落后 {age:.1f} 秒" + RESTART
    if age < -FUTURE_NS / 1e9:
        return f"里程计的时间比本机快 {-age:.1f} 秒，请先校准时间"
    return ""


def velocity_problems(publishers, listeners, nav2):
    """Judge the node names on /cmd_vel. nav2 tells whether the Nav2 action server is up."""
    problems = []
    if set(publishers) - CMD_VEL_PUBLISHERS or (nav2 and publishers.count("velocity_smoother") != 1):
        problems.append("速度发布者不是只有 velocity_smoother 和 behavior_server（不要启动 g1_cmd_vel_bridge）")
    # Our navigation session owns the only allowed /cmd_vel reader; anything else is a second controller.
    others = sorted(set(listeners) - {"g1_agent_velocity"})
    if others:
        problems.append("已有其他节点订阅 /cmd_vel：" + ", ".join(others))
    elif listeners.count("g1_agent_velocity") > 1:
        problems.append("有多个导航会话订阅 /cmd_vel")
    return problems


def probe(database, timeout=5.):
    """Return (ready, problems, running parts). The database must be the one RTAB-Map actually opened."""
    import rclpy
    from nav2_msgs.action import NavigateToPose
    from nav_msgs.msg import Odometry
    from rcl_interfaces.srv import GetParameters
    from rclpy.action import ActionClient
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.qos import qos_profile_sensor_data
    from rclpy.signals import SignalHandlerOptions

    end = time.monotonic() + timeout
    context = rclpy.Context()
    rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node("g1_agent_nav_check", context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    try:
        newest = None

        def on_odometry(msg):
            nonlocal newest
            newest = msg

        def odometry():
            # Aged when it is judged, so that a source which has just stopped looks late.
            if newest is None:
                return None
            stamp, p = newest.header.stamp, newest.pose.pose.position
            return node.get_clock().now().nanoseconds / 1e9 - stamp.sec - stamp.nanosec / 1e9, p.x, p.y

        node.create_subscription(Odometry, "/odom", on_odometry, qos_profile_sensor_data)
        client = ActionClient(node, NavigateToPose, "/navigate_to_pose")
        params = node.create_client(GetParameters, "/rtabmap/get_parameters")
        while time.monotonic() < end:
            executor.spin_once(timeout_sec=.1)
            if (client.server_is_ready() and params.service_is_ready()
                    and node.count_publishers("/localization_pose") and node.count_publishers("/odom")
                    and node.count_publishers(CAMERA)):
                break
        problems = []
        if not client.server_is_ready():
            problems.append("缺少 Nav2 /navigate_to_pose 服务")
        if not node.count_publishers("/odom"):
            problems.append("没有 /odom 发布者（FAST-LIO 未运行）")
        else:
            # Samples queued while this node was busy look late, so wait for one that is fresh.
            wait = time.monotonic() + 2.
            while time.monotonic() < wait and odometry_problem(odometry()):
                executor.spin_once(timeout_sec=.1)
            if why := odometry_problem(odometry()):
                problems.append(why)
        if not node.count_publishers(CAMERA):
            problems.append("相机没有启动，定位需要它（相机服务：sudo systemctl start g1-realsense.service）")
        if not node.count_publishers("/localization_pose"):
            problems.append("没有 /localization_pose 发布者（RTAB-Map 定位未运行）")
        if not params.service_is_ready():
            problems.append("缺少 RTAB-Map 参数服务 /rtabmap/get_parameters")
        else:
            # A reply can be lost while the connection is still settling, so ask again soon.
            for _ in range(3):
                future = params.call_async(GetParameters.Request(names=MAP_PARAMETERS))
                attempt_end = time.monotonic() + 2.
                while not future.done() and time.monotonic() < attempt_end:
                    executor.spin_once(timeout_sec=.1)
                if future.done():
                    break
            try:
                opened = localization_database(future.result())
                if not opened:
                    problems.append("RTAB-Map 不在定位模式（Mem/IncrementalMemory）")
                elif os.path.realpath(os.path.expanduser(opened)) != os.path.realpath(database):
                    problems.append(f"RTAB-Map 打开的数据库与站点配置不同：{opened}")
                else:
                    try:
                        map_identity(opened)
                    except (OSError, sqlite3.Error, ValueError) as exc:
                        problems.append(f"地图库不可读：{exc}")
            except Exception as exc:  # service replied with an error or timed out
                problems.append(f"读取 RTAB-Map 参数失败：{exc}")

        def graph_problems():
            found = []
            if node.count_publishers("/navigate_to_pose/_action/status") != 1:
                found.append("无法确认 Nav2 目标服务唯一")
            # The session accepts only plain Twist from the root namespace, so anything else counts as a stranger.
            publishers = [p.node_name if (p.node_namespace, p.topic_type) == ("/", "geometry_msgs/msg/Twist")
                          else f"{p.node_namespace} {p.node_name} {p.topic_type}"
                          for p in node.get_publishers_info_by_topic("/cmd_vel")]
            listeners = [i.node_name for i in node.get_subscriptions_info_by_topic("/cmd_vel")]
            return found + velocity_problems(publishers, listeners, client.server_is_ready())

        # Discovery is gradual: always look for a moment, and longer while the graph seems wrong.
        settle, wait = time.monotonic() + .5, time.monotonic() + 3.
        while time.monotonic() < settle or (time.monotonic() < wait and graph_problems()):
            executor.spin_once(timeout_sec=.1)
        problems += graph_problems()
        parts = {"FAST-LIO": node.count_publishers("/odom"),
                 "RTAB-Map": node.count_publishers("/localization_pose") or params.service_is_ready(),
                 "Nav2": client.server_is_ready() or any(
                     p.node_name in CMD_VEL_PUBLISHERS for p in node.get_publishers_info_by_topic("/cmd_vel"))}
        return not problems, problems, [name for name, found in parts.items() if found]
    finally:
        executor.shutdown(timeout_sec=1)
        node.destroy_node()
        try:
            context.shutdown()
        except Exception:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--timeout", type=float, default=5.)
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout 须为正数")
    ready, problems, parts = probe(args.database, args.timeout)
    print(json.dumps(dict(ready=ready, problems=problems, running=parts), ensure_ascii=False))
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
