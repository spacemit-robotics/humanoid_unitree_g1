# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Site navigation settings (nav.toml) and the navigation session config. No ROS import."""

import math
import os
from pathlib import Path

from .compat import tomllib
from .toml_writer import toml_key, toml_value

KEYS = {"connection", "database", "places", "voice_socket", "stop_source", "domain", "wait",
        "ros_setup", "start", "stop"}
BRIDGE = "cmd_vel_bridge"


def private_site(site):
    site = Path(site)
    if (not site.is_dir() or site.is_symlink() or site.stat().st_uid != os.getuid()
            or site.stat().st_mode & 0o077):
        raise ValueError(f"请先执行 g1-agent setup。站点目录 {site} 须只有当前用户能访问")
    return site


def _path(value, name):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"nav.toml 的 {name} 须为绝对路径")
    path = Path(value)
    if not path.is_absolute():
        raise ValueError(f"nav.toml 的 {name} 须为绝对路径")
    return path


def _commands(value, name):
    if not isinstance(value, list):
        raise ValueError(f"nav.toml 的 {name} 须为命令列表")
    result = []
    for item in value:
        if (not isinstance(item, list) or not item
                or not all(isinstance(arg, str) and arg and "\0" not in arg for arg in item)):
            raise ValueError(f"nav.toml 的 {name} 每项须为非空参数列表")
        if any(BRIDGE in arg for arg in item):
            raise ValueError(f"nav.toml 的 {name} 不能启动速度桥（{BRIDGE}）：/cmd_vel 只由导航会话订阅")
        result.append(list(item))
    return result


def load(path, site):
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"缺少导航配置 {path}，请先执行 g1-agent setup") from None
    unknown = data.keys() - KEYS
    if unknown:
        raise ValueError(f"nav.toml 含未知键：{', '.join(sorted(unknown))}")
    if "database" not in data:
        raise ValueError("nav.toml 缺少 database")
    nav = {
        "connection": _path(data.get("connection", str(Path(site) / "connection.json")), "connection"),
        "database": _path(data["database"], "database"),
        "places": _path(data.get("places", str(Path(site) / "places.toml")), "places"),
        "voice_socket": _path(data.get("voice_socket", f"/run/user/{os.getuid()}/g1-voicekit/voice.sock"),
                              "voice_socket"),
        "stop_source": data.get("stop_source", "remote"),
        "domain": data.get("domain"),
        "wait": data.get("wait", 90.0),
        "ros_setup": data.get("ros_setup", []),
    }
    # The map and the credentials are named once and filled into the commands that need them.
    names = {"{database}": str(nav["database"]), "{connection}": str(nav["connection"])}
    for key in ("start", "stop"):
        commands = _commands(data.get(key, []), key)
        for name, value in names.items():
            commands = [[arg.replace(name, value) for arg in command] for command in commands]
        nav[key] = commands
    if nav["stop_source"] not in ("remote", "estop"):
        raise ValueError("nav.toml 的 stop_source 须为 remote 或 estop")
    domain = nav["domain"]
    if domain is not None and (isinstance(domain, bool) or not isinstance(domain, int) or not 0 <= domain <= 232):
        raise ValueError("nav.toml 的 domain 须为 0 到 232 的整数")
    wait = nav["wait"]
    if isinstance(wait, bool) or not isinstance(wait, (int, float)) or not math.isfinite(wait) or not .5 <= wait <= 600:
        raise ValueError("nav.toml 的 wait 须为 0.5 到 600 秒")
    if not isinstance(nav["ros_setup"], list) or not all(
            isinstance(item, str) and Path(item).is_absolute() for item in nav["ros_setup"]):
        raise ValueError("nav.toml 的 ros_setup 须为绝对路径列表")
    return nav


def model_table(model):
    """Render planner.model from the installed site robot.toml, nested tables inline."""
    if not isinstance(model, dict) or not all(
            isinstance(model.get(key), str) and model[key].strip() for key in ("base_url", "model")):
        raise ValueError("站点 robot.toml 缺少 planner.model（base_url、model）")
    return "\n".join(["[planner.model]", *(f"{toml_key(k)} = {toml_value(v)}" for k, v in model.items())])


def session_config(template, robot_site):
    """Navigation robot.toml: the built-in navigation template plus the site's verified planner model."""
    if "model" in tomllib.loads(template).get("planner", {}):
        raise ValueError("导航模板已含 planner.model，未合并")
    model = robot_site.get("planner", {}).get("model")
    text = template.rstrip("\n") + "\n\n" + model_table(model) + "\n"
    tomllib.loads(text)
    return text
