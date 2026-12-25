# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    root = Path(__file__).resolve().parent
    return LaunchDescription([
        DeclareLaunchArgument("places_file", default_value=str(root / "g1_nav_places.yaml")),
        DeclareLaunchArgument("socket_path", default_value=""),
        DeclareLaunchArgument("use_sim_time", default_value="false"),
        Node(
            executable=str(root / "g1_navigation_server.py"), output="screen",
            parameters=[{
                "places_file": ParameterValue(LaunchConfiguration("places_file"), value_type=str),
                "socket_path": ParameterValue(LaunchConfiguration("socket_path"), value_type=str),
                "use_sim_time": ParameterValue(
                    LaunchConfiguration("use_sim_time"), value_type=bool),
            }],
        ),
    ])
