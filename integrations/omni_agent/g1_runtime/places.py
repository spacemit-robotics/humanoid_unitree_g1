# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Places file and stillness window for the read-only place marker. No ROS import."""

import math
from pathlib import Path
import tempfile

from .compat import tomllib
from .navigation import MAX_PLACES, OPTIONAL, REQUIRED, Settings, vector
from .toml_writer import toml_value

HEADER = "# G1 place file. Managed by `g1-agent place`; map_id binds places to the map database.\n"
ORDER = ("policy", "map_id", "limits")


def read(path):
    path = Path(path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("policy"), str) or not data["policy"].strip():
        raise ValueError(f"{path} 缺少 policy")
    if not vector(data.get("limits")):
        raise ValueError(f"{path} 的 limits 须为三个数")
    if not isinstance(data.get("map_id", ""), str):
        raise ValueError(f"{path} 的 map_id 须为字符串")
    if not isinstance(data.get("places", {}), dict):
        raise ValueError(f"{path} 的 places 须为表")
    data.setdefault("map_id", "")
    data.setdefault("places", {})
    for name, point in data["places"].items():
        if not valid_name(name) or not vector(point):
            raise ValueError(f"{path} 的地点条目无效：{name!r}")
    return data


def valid_name(name):
    return (isinstance(name, str) and name.strip() == name and 0 < len(name) <= 48
            and name.isprintable())


def render(data):
    keys = list(ORDER) + sorted(data.keys() - set(ORDER) - {"places"})
    unknown = set(keys) - REQUIRED - OPTIONAL
    if unknown:
        raise ValueError(f"地点文件含未知键，未改写：{', '.join(sorted(unknown))}")
    lines = [HEADER.rstrip("\n")]
    for key in keys:
        lines.append(f"{key} = {toml_value(data[key])}")
    lines.append("")
    lines.append("[places]")
    for name, point in data["places"].items():
        if not valid_name(name) or not vector(point):
            raise ValueError(f"地点条目无效：{name!r}")
        lines.append(f"{toml_value(name)} = {toml_value(point)}")
    return "\n".join(lines) + "\n"


def write(path, data):
    path = Path(path)
    text = render(data)
    tomllib.loads(text)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp) / path.name
        candidate.write_text(text, encoding="utf-8")
        candidate.replace(path)


def create(path, policy, limits):
    path = Path(path)
    if path.exists():
        raise ValueError(f"{path} 已存在，未覆盖")
    if not isinstance(policy, str) or not policy.strip():
        raise ValueError("policy 不能为空")
    limits = tuple(limits)
    if not vector(limits) or min(limits) < 0 or not limits[0] or not limits[2]:
        raise ValueError("limits 须为纵向、横向、角速度三个非负数，且纵向和角速度大于零")
    slowest = Settings.min_angular_velocity
    if limits[2] < slowest:  # navigation would refuse the file
        raise ValueError(f"角速度上限不能小于 {slowest:g}，行走策略转不动更慢的速度。确实要更低，"
                         f"先用 {slowest:g} 创建，再在 {path} 里把 limits 和 min_angular_velocity 一起改小")
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, {"policy": policy, "map_id": "", "limits": list(limits), "places": {}})


def _bind(data, map_id, path):
    if not map_id:
        raise ValueError("未读取到当前定位地图标识")
    # Without places nothing depends on the former map.
    if data["places"] and data["map_id"] != map_id:
        raise ValueError(f"{path} 里的旧地点不是在这张地图上标的，未修改；请核对地图，或删光旧地点后重新标")


def add_place(path, name, x, y, yaw, map_id):
    if not valid_name(name):
        raise ValueError("地名须为 1 到 48 个可打印字符，且首尾无空格")
    if not vector((x, y, yaw)):
        raise ValueError("坐标无效")
    path = Path(path)
    data = read(path)
    _bind(data, map_id, path)
    if name not in data["places"] and len(data["places"]) >= MAX_PLACES:
        raise ValueError(f"最多 {MAX_PLACES} 个地点，请先删除不用的")
    data["map_id"] = map_id
    data["places"][name] = [float(x), float(y), float(yaw)]
    write(path, data)


def remove_place(path, name):
    path = Path(path)
    data = read(path)
    if name not in data["places"]:
        raise ValueError(f"没有地点：{name}")
    del data["places"][name]
    write(path, data)


class Stillness:
    """Keep a sliding window of map poses and tell whether the robot held still."""

    def __init__(self, window=1.0, position=0.05, yaw=0.05, min_samples=5):
        if not (0 < window <= 10 and position > 0 and yaw > 0 and min_samples >= 2):
            raise ValueError("采样窗口和静止阈值无效")
        self.window, self.position, self.yaw, self.min_samples = window, position, yaw, min_samples
        self.samples = []

    def reset(self):
        self.samples.clear()

    def add(self, at, x, y, yaw):
        if self.samples and at <= self.samples[-1][0]:
            return  # the same observation, seen again
        self.samples.append((at, x, y, yaw))
        while self.samples and at - self.samples[0][0] > self.window:
            self.samples.pop(0)

    def result(self, now):
        """Return ("sampling" | "moving" | "ready", pose or None, reason)."""
        if not self.samples or now - self.samples[-1][0] > .5:
            return "sampling", None, "等待定位样本"
        # Samples arrive at the odometry rate and polling phase, so the oldest one can
        # expire up to one interval before the window is full; do not wait for an exact span.
        span = self.samples[-1][0] - self.samples[0][0]
        if span < self.window - self.window / max(self.min_samples, 4) or len(self.samples) < self.min_samples:
            return "sampling", None, "正在采样"
        n = len(self.samples)
        mx = sum(s[1] for s in self.samples) / n
        my = sum(s[2] for s in self.samples) / n
        sy = sum(math.sin(s[3]) for s in self.samples) / n
        cy = sum(math.cos(s[3]) for s in self.samples) / n
        mean_yaw = math.atan2(sy, cy)
        drift = max(math.hypot(s[1] - mx, s[2] - my) for s in self.samples)
        turn = max(abs(math.atan2(math.sin(s[3] - mean_yaw), math.cos(s[3] - mean_yaw)))
                   for s in self.samples)
        if drift > self.position or turn > self.yaw:
            return "moving", None, f"未站稳（位置变化 {drift:.2f} m，朝向变化 {turn:.2f} rad）"
        return "ready", (mx, my, mean_yaw), ""
