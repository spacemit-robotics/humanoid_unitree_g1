#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""G1 便捷命令。只有 unlock 和 nav arm 会授权运动，其余命令都不会让机器人动。"""

import argparse
import asyncio
from contextlib import contextmanager
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

from g1_runtime.catalog import PROFILE
from g1_runtime.compat import tomllib
from g1_runtime.nav_config import private_site
from g1_runtime.operator import Rejected

HERE = PROFILE.parent
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
SITE = Path(os.environ.get("G1_AGENT_SITE") or Path.home() / ".config/g1-agent").absolute()
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _write_private(path, text):
    path = Path(path)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp) / path.name
        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        candidate.replace(path)


def save_secret(site, key, value):
    """Replace one key in secrets.env without echoing or passing it on a command line."""
    site = private_site(site)
    if not KEY.fullmatch(key):
        raise ValueError("密钥名只能包含字母、数字和下划线")
    value = value.strip()
    if not value or any(c in value for c in "\r\n\0"):
        raise ValueError("密钥不能为空或包含换行")
    path = site / "secrets.env"
    lines = []
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError(f"{path} 必须是当前用户的普通文件")
        lines = path.read_text(encoding="utf-8").splitlines()
    output, replaced = [], False
    for line in lines:
        if re.match(r"\s*" + re.escape(key) + r"\s*=", line):
            if not replaced:
                output.append(f"{key}={value}")
                replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(f"{key}={value}")
    _write_private(path, "\n".join(output) + "\n")
    return path


def planner_key(site):
    """Name of the key that the installed configuration uses."""
    path = Path(site) / "current/robot.toml"
    robot = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return robot.get("planner", {}).get("model", {}).get("api_key_env", "LLM_API_KEY")


UNIT_STATES = ("active", "reloading", "inactive", "failed", "activating", "deactivating", "maintenance")


def unit_state(name):
    """Return a systemd user unit state, or None when there is no user systemd to ask."""
    tool = shutil.which("systemctl")
    if not tool:
        return None
    try:
        result = subprocess.run([tool, "--user", "is-active", name], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    # is-active exits non-zero for inactive and failed units but still prints the state.
    lines = result.stdout.strip().splitlines()
    return lines[0] if lines and lines[0] in UNIT_STATES else None


def _reachable(port, timeout=.5):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _answers(path):
    """Whether a program serves this socket. One that was killed leaves the file behind."""
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(1)
        try:
            probe.connect(str(path))
        except OSError:
            return False
    return True


def status(site, *, connect=_reachable, command=None):
    """Print a read-only self-check and the running session status. Returns True when usable."""
    site = Path(site)
    rows, ok = [], True

    def row(good, text):
        nonlocal ok
        rows.append(("✓" if good is True else "✗" if good is False else "-") + " " + text)
        if good is False:
            ok = False

    from g1_site import UNITS, local_qwen

    current = site / "current"
    if current.is_dir():
        row(True, f"配置：{current.resolve().name}")
    else:
        row(False, "配置：未安装（先执行 g1-agent setup）")
        return _print(rows, False)

    for name in UNITS:
        if not (site / name).is_file():
            continue
        if name == "g1-agent-asr.service" and not local_qwen(current):
            continue
        state = unit_state(name)
        if state is None:
            row(None, f"服务 {name}：无法查询用户 systemd（需要用户会话）")
        elif state == "active":
            row(True, f"服务 {name}：active")
        elif state in ("activating", "deactivating", "reloading"):
            row(None, f"服务 {name}：{state}")
        elif state == "failed":
            row(False, f"服务 {name}：failed（查看 journalctl --user -u {name}）")
        else:
            row(False, f"服务 {name}：{state}（未运行）")

    runtime = json.loads((current / "voicekit.json").read_text(encoding="utf-8"))["runtime"]
    sock = Path(runtime) / "voice.sock"
    answers = _answers(sock)
    row(answers, f"VoiceKit 套接字：{sock}" + ("" if answers else "（没有响应）" if sock.is_socket() else "（未运行）"))
    if local_qwen(current):
        reachable = connect(8063)
        row(reachable, "本机 Qwen3-ASR：127.0.0.1:8063" + ("" if reachable else " 不可达"))

    robot = tomllib.loads((current / "robot.toml").read_text(encoding="utf-8"))
    model = robot.get("planner", {}).get("model")
    if model:
        from g1_site import check_planner

        try:
            env, key = check_planner(current, robot), model.get("api_key_env", "LLM_API_KEY")
            row(True if env.get(key) else None, f"慢脑密钥：{'已设置' if env.get(key) else '没有设置'} {key}")
        except (OSError, ValueError) as error:
            row(False, f"慢脑密钥：{error}")
    else:
        row(None, "慢脑：未配置（仅快脑）")

    site_connection = site / "connection.json"
    connection = site_connection if site_connection.is_file() else STATE / "humanoid-operator/g1/connection.json"
    try:
        info = json.loads(connection.read_text(encoding="utf-8"))
        row("endpoint" in info, f"HMI 连接文件：{connection}" + ("" if "endpoint" in info else " 缺少 endpoint"))
        for credential, use in (("voice_token", "语音动作"), ("navigation_token", "地点导航"),
                                ("token", "导航时做动作")):
            if credential not in info:
                row(None, f"HMI 连接文件不含 {credential}（{use}需要）")
    except (OSError, ValueError):
        row(False, f"HMI 连接文件：{connection} 不可读")

    root = STATE / "g1-agent/real"
    sock_control = root / "run/omni-agent/operator.sock"
    if sock_control.exists():
        try:
            info = asyncio.run((command or _command)(sock_control))
        except Exception as error:  # the session may be exiting; keep the other checks
            row(None, f"当前会话：控制套接字无响应（{error}）")
        else:
            state = info.get("state") or info
            row(True, "当前会话：" + json.dumps(state, ensure_ascii=False))
    else:
        row(None, "当前会话：未运行")
    return _print(rows, ok)


async def _command(path, name="status"):
    from g1_runtime.server import local_command

    return await local_command(path, name)


def _print(rows, ok):
    print("\n".join(rows))
    return ok


def forward(flag):
    command = [sys.executable, str(HERE / "g1_agent.py"), "--real", flag]
    connection = SITE / "connection.json"
    if connection.is_file():  # with two boards, the default file is on the other one
        command += ["--connection", str(connection)]
    return subprocess.run(command).returncode


def measure_place(env, options):
    """Measure the current map pose in a child that has the ROS environment."""
    result = subprocess.run([sys.executable, "-m", "g1_runtime.place_ros", json.dumps(options)], cwd=str(HERE),
                            env=env, capture_output=True, text=True, timeout=options["timeout"] + 30)
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise ValueError("测量没有结果：" + (result.stderr.strip().splitlines() or ["没有输出"])[-1][:200]) from None
    if "error" in data:
        raise ValueError(data["error"])
    return *data["pose"], data["map_id"]


def connection_info(nav):
    """Read the operator service's address and the credentials for it."""
    try:
        info = json.loads(nav["connection"].read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"连接文件不可读：{nav['connection']}（{error}）") from error
    if not isinstance(info, dict) or "navigation_token" not in info or not isinstance(info.get("endpoint"), str):
        raise ValueError(f"连接文件缺少 endpoint 或 navigation_token：{nav['connection']}")
    return info


def other_session(info, path, nav=None):
    """Say so when the running navigation session was not started for this site as it is now, or return "".

    All sites reach the same session, and it keeps the place file and the robot that it was started with.
    """
    used, robot = info.get("places_file"), info.get("endpoint")
    if not used or not robot:
        why = "没有说明用的是哪份地点文件、连的是哪块运控板，多半是升级前启动的"
    elif Path(used) != Path(path).resolve():
        why = f"用的是另一份地点文件（{used}），去的是那里面的位置"
    elif nav and robot != connection_info(nav)["endpoint"].rstrip("/"):
        why = f"连的是另一块运控板（{robot}）"
    else:
        return ""
    return f"正在运行的会话{why}。先执行 g1-agent nav down，再执行 g1-agent nav up"


def refresh_places(path, nav=None, *, ask=None):
    """Hand the edited place list to a running navigation session. Returns False when it keeps the old one."""
    try:
        info = session_info(command=ask)
        if info is None or navigation_places(info) is None:
            return True
        if why := other_session(info, path, nav):
            print("✗ " + why)
            return False
        info = session_info("reload_places", command=ask)
        if info is None:  # it has just ended
            return True
        names = navigation_places(info)
    except (Rejected, ValueError, OSError) as error:
        print(f"✗ 正在运行的会话还在用旧地点，仍会去（{error}）。处理后执行一次 g1-agent nav up 更新")
        return False
    print("✓ 正在运行的会话已更新，" + (f"现在能去：{'、'.join(names)}" if names else "现在没有能去的地点"))
    return True


def run_place(args):
    from g1_runtime import places

    nav = nav_config(args.site) if (Path(args.site) / "nav.toml").is_file() else None
    site_file = nav["places"] if nav else Path(args.site) / "places.toml"
    path = args.file or site_file
    if not args.file and args.place_command != "init" and not path.exists():
        nav_config(args.site)  # without navigation there is no place file either, so say what is missing
    if args.place_command == "init":
        places.create(path, args.policy, args.limits)
        print(f"已创建 {path}")
        return 0
    if args.place_command == "list":
        data = places.read(path)
        if not data["places"]:
            print("尚未标记地点")
        for name, (x, y, yaw) in data["places"].items():
            print(f"{name}\tx={x:.3f} y={y:.3f} yaw={yaw:.3f}")
        return 0
    if args.place_command == "rm":
        places.remove_place(path, args.name)
        print(f"✓ 已删除 {args.name}")
    else:
        if not places.valid_name(args.name):
            raise ValueError("地名须为 1 到 48 个可打印字符，且首尾无空格")
        settings = places.read(path)
        if args.name in settings["places"] and not args.replace:
            raise ValueError(f"已有地点 {args.name}。要改成机器人现在的位置，加 --replace")
        print("正在测量，机器人请站稳…", flush=True)
        x, y, yaw, map_id = measure_place(ros_environment(nav) if nav else None, dict(
            timeout=20., max_pose_variance=settings.get("max_pose_variance", 1.),
            dead_reckoning_m=settings.get("dead_reckoning_m", 5.)))
        places.add_place(path, args.name, x, y, yaw, map_id)
        print(f"✓ 已记录 {args.name}：x={x:.3f} y={y:.3f} yaw={yaw:.3f}")
    if Path(path).resolve() == Path(site_file).resolve():
        return 0 if refresh_places(path, nav) else 1
    return 0


NAV_STATE = "g1-agent/nav"
NAV_ROOT = "g1-agent/real"
AGENT_UNIT, VOICE_UNIT = "g1-agent.service", "g1-agent-voice.service"
VOICE_ACTIONS = "voice-actions-stopped"  # marker: nav down starts the voice-action service again


def nav_config(site):
    from g1_runtime import nav_config as module

    path = Path(site) / "nav.toml"
    if not path.is_file() and (Path(site) / "current").is_dir():
        # Navigation was left out in setup. Name what is missing, because running setup again would not help.
        from g1_setup import NO_MAP, navigation_help, navigation_problems, staging

        raise ValueError(navigation_help(navigation_problems(staging()) or [NO_MAP]))
    return module.load(path, site)


def ros_environment(nav, base=None):
    """Environment after sourcing nav.toml ros_setup, with ROS_DOMAIN_ID from the same file."""
    env = dict(os.environ if base is None else base)
    if nav["ros_setup"]:
        script = 'for f in "$@"; do . "$f" >&2 || { echo "无法加载 $f" >&2; exit 1; }; done\nexec env -0'
        result = subprocess.run([shutil.which("bash") or "bash", "-c", script, "g1-nav-env", *nav["ros_setup"]],
                                env=env, capture_output=True, timeout=60)
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip()[-300:]
            raise ValueError("加载 ROS 环境失败：" + message)
        env = dict(item.split("=", 1) for item in result.stdout.decode("utf-8", "surrogateescape").split("\0")
                   if "=" in item)
    if nav["domain"] is not None:
        env["ROS_DOMAIN_ID"] = str(nav["domain"])
    if env.get("ROS_LOCALHOST_ONLY") != "1":  # the profile would open the other interfaces again
        env.setdefault("FASTRTPS_DEFAULT_PROFILES_FILE", str(HERE / "fastdds.xml"))
    return env


def parse_probe(stdout):
    """Return (ready, problems, navigation programs that are running or None when that is unknown)."""
    lines = stdout.strip().splitlines()
    if not lines:
        return False, ["导航检查没有输出"], None
    try:
        data = json.loads(lines[-1])
    except ValueError:
        return False, ["导航检查输出无效：" + lines[-1][:200]], None
    found = [data.get(key) if isinstance(data, dict) else None for key in ("problems", "running")]
    if not all(isinstance(items, list) and all(isinstance(item, str) for item in items) for items in found):
        return False, ["导航检查输出无效"], None
    problems, parts = found
    return data.get("ready") is True and not problems, problems, parts


def nav_probe(nav, env, timeout=5.):
    """Run the read-only ROS probe in a child so rclpy never loads into this process."""
    result = subprocess.run([sys.executable, "-m", "g1_runtime.nav_ready", "--database", str(nav["database"]),
                             "--timeout", str(timeout)], cwd=str(HERE), env=env, capture_output=True, text=True,
                            timeout=timeout + 30)
    if not result.stdout.strip() and result.stderr.strip():
        return False, ["导航检查无法运行：" + result.stderr.strip().splitlines()[-1][:200]], None
    return parse_probe(result.stdout)


MARK_PLACE = "机器人站到位后执行 g1-agent place add 地名，再执行一次 g1-agent nav up"


def places_problems(nav):
    from g1_runtime import places
    from g1_runtime.localization import map_identity
    from g1_runtime.navigation import Settings

    try:
        data = places.read(nav["places"])
    except (OSError, ValueError) as error:
        return [f"地点文件不可用：{error}"]
    if not data["places"]:
        return ["还没有标过地点"]
    if not data["map_id"]:
        return ["地点文件没有绑定地图，请删光旧地点后重新标"]
    try:
        Settings.load(nav["places"])  # what the session loads, checked before anything is stopped for it
    except (OSError, ValueError) as error:
        return [f"地点文件不可用：{error}"]
    try:
        identity = map_identity(nav["database"])
    except (OSError, ValueError, sqlite3.Error) as error:
        return [f"地图库不可读：{error}"]
    if data["map_id"] != identity:
        return ["地点文件绑定的地图与 nav.toml 指定的数据库不同，请核对地图库或重新标定"]
    return []


def session_busy(root):
    path = Path(root) / "session.lock"
    if not path.exists():
        return False
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(lock, fcntl.LOCK_UN)
        return False


def navigation_places(info):
    """Place names offered by a navigation session, or None for a voice-action session."""
    for cap in info.get("capabilities", []):
        if cap["capability_id"] == "navigate_place":
            return cap["input_schema"]["properties"]["place"].get("enum", [])
    return None


def session_info(name="status", *, command=None):
    """Send one command to the running session. None when no session answers."""
    try:
        return asyncio.run((command or _command)(STATE / NAV_ROOT / "run/omni-agent/operator.sock", name))
    except (FileNotFoundError, ConnectionRefusedError):
        return None
    except (asyncio.TimeoutError, TimeoutError):
        raise ValueError("会话没有及时回应，请执行 g1-agent nav status 查看实际状态") from None


def session_rows(info):
    """Say whether the robot will move when asked, and if not, why and what to do."""
    if info is None:
        return ["- 会话：没有运行（执行 g1-agent nav up）"]
    names = navigation_places(info)
    if names is None:
        return ["- 会话：当前是语音动作会话，不能导航（执行 g1-agent nav up 切换）"]
    state = info["state"]
    latch = state["latch"]
    if state["active_actions"]:
        return ["→ 会话：机器人正在动。说“停下”或执行 g1-agent nav disarm 会停住"]
    if state["owned"] and state["motion_ready"]:
        gestures = [cap["title"] for cap in info["capabilities"]
                    if cap["capability_id"] != "navigate_place" and cap["available"]]
        return [f"✓ 会话：已授权，喊它就会走。可以说“小进小进”，再说“去{names[0]}”（地点：{'、'.join(names)}）",
                *([f"  停稳时还可以喊动作：{'、'.join(gestures)}"] if gestures else [])]
    if state["owned"]:
        return ["- 会话：已授权，暂时不能走：" + "；".join(state["blockers"])]
    if latch["latched"] and latch["reason"] != "navigation_startup":
        return [f"✗ 会话：已停止并锁存（{latch['reason']}）。检查机器人后执行 g1-agent nav down，再 nav up"]
    reason = state["ownership_reason"]
    rows = [f"- 会话：未授权，喊了也不会走。{reason}"]
    rows += ["  先处理：" + blocker for blocker in state["blockers"] if blocker != reason]
    return rows + ["  人在机器人旁边、放开遥控后，执行 g1-agent nav arm"]


def nav_status(nav, env, *, probe=None, command=None):
    ready, problems, parts = (probe or nav_probe)(nav, env)
    rows = [f"✓ 导航栈：已就绪（{nav['database']}）" if ready else "✗ 导航栈：无法检查" if parts is None else
            f"✗ 导航栈：还没就绪，在运行的有 {'、'.join(parts)}" if parts else "✗ 导航栈：没有启动"]
    rows += ["  " + problem for problem in problems]
    extra = places_problems(nav)
    rows += ["✗ 地点：" + problem for problem in extra] or [f"✓ 地点：已绑定当前地图（{nav['places']}）"]
    if ready and extra:
        rows.append("  " + MARK_PLACE)
    voice = _answers(nav["voice_socket"])
    state = "已就绪" if voice else "没有响应" if nav["voice_socket"].is_socket() else "没有运行"
    rows.append(f"{'✓' if voice else '-'} 语音：{state}（{nav['voice_socket']}）")
    why = ""
    try:
        info = session_info(command=command)
        rows += session_rows(info)
        if info and navigation_places(info) is not None and (why := other_session(info, nav["places"], nav)):
            rows.append("✗ 会话：" + why)
    except ValueError as error:
        rows.append(f"- 会话：{error}")
    return _print(rows, ready and not extra and not why)


def _boot():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _start_time(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def _record(process, command, log):
    return {"pid": process.pid, "boot": _boot(), "start": _start_time(process.pid), "command": command,
            "log": str(log)}


def _started(state, name="started.json"):
    """Recorded processes that are still ours. A reboot or a reused pid must never be signalled."""
    try:
        data = json.loads((Path(state) / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict) and isinstance(item.get("pid"), int)
            and item.get("boot") == _boot() and _start_time(item["pid"]) in ("", item.get("start"))] \
        if isinstance(data, list) else []


def _alive(pid):
    """Whether anything in the process group we started is left, even after its first process exited."""
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _spawn(command, env, log, popen):
    log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(log, "ab") as stream:
        return popen(command, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                     start_new_session=True, close_fds=True)


@contextmanager
def stack_lock():
    """One nav up or nav down at a time. Each acts on what it found running when it began."""
    state = STATE / NAV_STATE
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "stack.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("另一个终端正在执行 nav up 或 nav down。"
                             "等它结束，或者在那个终端按 Ctrl+C，再执行") from None
        yield


EXPIRE_S = 25.  # DDS forgets a program that was killed after 20 seconds


def stack_up(nav, env, *, probe=None, popen=subprocess.Popen, sleep=time.sleep, clock=time.monotonic):
    """Start the configured navigation commands, unless any part of the stack is already running."""
    probe = probe or nav_probe
    state = STATE / NAV_STATE
    running = any(_alive(item["pid"]) for item in _started(state))

    def check():
        ready, problems, parts = probe(nav, env, 3.)
        if parts is None:  # nothing may be started next to programs that could not be checked
            raise ValueError("；".join(problems))
        return ready, problems, parts

    ready, problems, parts = check()
    if parts and not ready and not running:
        # Started by hand, or a program that was killed and whose traces expire within 20 seconds.
        print(f"导航栈有一部分已经在运行（{'、'.join(parts)}），看它能不能就绪…", flush=True)
        end = clock() + EXPIRE_S
        while parts and not ready and clock() < end:
            sleep(2.)
            ready, problems, parts = check()
        if parts and not ready:
            print("\n".join("✗ " + problem for problem in problems))
            print("它们不是 nav up 启动的，再启动一份会互相干扰。补上缺的，或者把它们都关掉，再执行 g1-agent nav up")
            return False
    if ready:
        print("✓ 导航栈已在运行")
        return True
    if not nav["start"]:
        raise ValueError("导航栈未就绪，且 nav.toml 未配置 start 命令：" + "；".join(problems))
    if running:
        # A busy board can need longer than one probe to answer. Never start a second copy.
        print("导航栈已经启动过，等它就绪：" + "；".join(problems), flush=True)
    records, processes = [], []
    for index, command in enumerate([] if running else nav["start"]):
        log = state / "logs" / f"{index}-{Path(command[0]).name or 'cmd'}.log"
        process = _spawn(command, env, log, popen)
        records.append(_record(process, command, log))
        processes.append(process)
        _write_private(state / "started.json", json.dumps(records, ensure_ascii=False, indent=2) + "\n")
        if index + 1 < len(nav["start"]):
            sleep(1.)
    start, end = clock(), clock() + nav["wait"]
    while True:
        ready, problems, _ = probe(nav, env, 3.)
        if ready:
            print(f"✓ 导航栈已就绪（等待 {clock() - start:.0f} 秒）")
            return True
        for process, record in zip(processes, records):
            code = process.poll()
            if code not in (None, 0):
                raise ValueError(f"启动命令退出（{code}）：{' '.join(record['command'])}；日志 {record['log']}")
        if clock() >= end:
            print(f"等待 {nav['wait']:.0f} 秒后导航栈仍未就绪：")
            print("\n".join("✗ " + problem for problem in problems))
            print(f"日志在 {state / 'logs'}。先执行 g1-agent nav down，再执行 g1-agent nav up 重新启动")
            return False
        sleep(2.)


def release_session(*, run=subprocess.run, sleep=time.sleep, clock=time.monotonic):
    """Stop the voice-action service and wait for its lock. Returns True when it was running."""
    stopped = unit_state(AGENT_UNIT) in ("active", "activating", "reloading")  # it may be about to restart
    if stopped:
        state = STATE / NAV_STATE
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        (state / VOICE_ACTIONS).touch(mode=0o600)
        run(["systemctl", "--user", "stop", AGENT_UNIT], check=True)
        print("✓ 已停止语音动作会话，nav down 时恢复")
    end = clock() + 20.
    while session_busy(STATE / NAV_ROOT):
        if clock() >= end:
            raise ValueError("已有会话在运行，请先结束它（g1-agent nav down，或在它的终端按 Ctrl+C）")
        sleep(.2)
    return stopped


def restore_voice_actions(*, run=subprocess.run):
    """Start the voice-action service again if navigation stopped it. It comes back unauthorized."""
    marker = STATE / NAV_STATE / VOICE_ACTIONS
    if not marker.exists():
        return True
    command = ["systemctl", "--user", "start", AGENT_UNIT]
    try:
        run(command, check=True)
    except (OSError, subprocess.SubprocessError):
        print(f"✗ 语音动作会话没有恢复，执行 {' '.join(command)}")
        return False
    marker.unlink()
    print("✓ 已恢复语音动作会话（尚未授权，在遥控端授权语音动作后可以喊动作）")
    return True


def voice_up(nav, *, restart=False, run=subprocess.run, sleep=time.sleep, clock=time.monotonic):
    """Make sure VoiceKit runs. Older installed units stop it together with the voice-action service."""
    if not restart and _answers(nav["voice_socket"]):
        return
    run(["systemctl", "--user", "start", VOICE_UNIT], check=True)
    end = clock() + 60.
    while not _answers(nav["voice_socket"]):
        if clock() >= end:
            raise ValueError(f"语音前端 60 秒内没有就绪，查看 journalctl --user -u {VOICE_UNIT}")
        sleep(.5)
    print("✓ 语音已就绪")


def session_up(command, env, *, popen=subprocess.Popen, ask=None, sleep=time.sleep, clock=time.monotonic):
    """Run the navigation session in the background and return its status once it settles."""
    state = STATE / NAV_STATE
    log = state / "logs/session.log"
    process = _spawn(command, env, log, popen)
    _write_private(state / "session.json",
                   json.dumps([_record(process, command, log)], ensure_ascii=False, indent=2) + "\n")
    end, info = clock() + 20., None
    while clock() < end:
        if process.poll() is not None:
            lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            raise ValueError(f"导航会话启动失败：{lines[-1] if lines else '没有输出'}（日志 {log}）")
        info = session_info(command=ask)
        # Discovery and the first localization sample take a moment; report only what stays wrong.
        if info and info["state"]["blockers"] == [info["state"]["ownership_reason"]]:
            break
        sleep(.5)
    if info is None:
        raise ValueError(f"导航会话 20 秒内没有响应（日志 {log}）")
    return info


def nav_up(site, nav, env, *, probe=None, run=subprocess.run, popen=subprocess.Popen, ask=None,
           sleep=time.sleep, clock=time.monotonic):
    """Bring up everything voice navigation needs. Never arms: the robot cannot move afterwards."""
    timing = dict(sleep=sleep, clock=clock)
    command, session_env = session_command(nav, site, env)  # a bad site must fail before anything starts
    if not stack_up(nav, env, probe=probe, popen=popen, **timing):
        return 1
    info = session_info(command=ask) if session_busy(STATE / NAV_ROOT) else None
    if info is not None and navigation_places(info) is not None:
        # Before the check below, so that a running session also forgets the last place.
        if not refresh_places(nav["places"], nav, ask=ask):
            return 1
        info = session_info(command=ask)
    if problems := places_problems(nav):
        print("\n".join("✗ " + problem for problem in problems))
        print(MARK_PLACE)
        return 1
    if info is None or navigation_places(info) is None:
        restart = release_session(run=run, **timing)
        voice_up(nav, restart=restart, run=run, **timing)
        info = session_up(command, session_env, popen=popen, ask=ask, **timing)
    print("\n".join(session_rows(info)))
    if lingering() is False:
        print("- 提示：退出登录后系统会停掉语音服务；要常驻，执行一次 loginctl enable-linger")
    return 0


def lingering():
    """Whether user services survive logout, or None when unknown."""
    try:
        result = subprocess.run(["loginctl", "show-user", getpass.getuser(), "-p", "Linger", "--value"],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {"yes": True, "no": False}.get(result.stdout.strip())


def nav_arm(nav, *, ask=None):
    """Authorize the running session for the map and the places that this site has now."""
    info = session_info(command=ask)
    if info is None or navigation_places(info) is None:
        raise ValueError("导航会话没有运行，先执行 g1-agent nav up")
    if why := other_session(info, nav["places"], nav):
        raise ValueError(why)
    if not info["state"]["owned"]:
        if problems := places_problems(nav):
            raise ValueError("；".join(problems) + "。" + MARK_PLACE)
        # The files may have changed since the session read them. It refuses another map, policy or speed limit.
        for name in ("reload_places", "arm_navigation"):
            info = session_info(name, command=ask)
            if info is None:
                raise ValueError("导航会话刚刚退出，先执行 g1-agent nav up")
    print("\n".join(session_rows(info)))
    return 0


def nav_disarm(*, ask=None):
    if session_info("disarm", command=ask) is None:
        raise ValueError("会话没有运行")
    print("✓ 已撤回授权，机器人不会再走，仍可对话")
    return 0


def session_down(*, ask=None, sleep=time.sleep, clock=time.monotonic):
    """End the background session. It withdraws its authority and hands control back on SIGTERM."""
    state = STATE / NAV_STATE
    if session_busy(STATE / NAV_ROOT):
        # A session that crashed leaves its record behind, and another one may run by now.
        records = [item for item in _started(state, "session.json") if _alive(item["pid"])]
        info = session_info(command=ask)
        if not records:
            if info and navigation_places(info) is None:
                return  # nav up stopped early, for example without places, so voice actions still run
            raise ValueError("当前会话不是 nav up 启动的，请在它的终端按 Ctrl+C 结束后再停止导航栈")
        if info and info["state"]["active_actions"]:
            raise ValueError("机器人正在动。先说“停下”或执行 g1-agent nav disarm，停稳后再执行")
        try:
            os.kill(records[0]["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
        end = clock() + 15.
        while session_busy(STATE / NAV_ROOT):
            if clock() >= end:
                raise ValueError(f"导航会话没有退出，查看 {records[0]['log']}")
            sleep(.2)
        print("✓ 导航会话已结束")
    (state / "session.json").unlink(missing_ok=True)


def nav_down(nav, env, *, run=subprocess.run, probe=None, ask=None, sleep=time.sleep, clock=time.monotonic):
    probe = probe or nav_probe
    session_down(ask=ask, sleep=sleep, clock=clock)
    state = STATE / NAV_STATE
    records = _started(state)
    for record in records:
        try:
            os.killpg(record["pid"], signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    for command in nav["stop"]:
        # One broken stop command must not leave the rest of the stack running.
        try:
            code = run(command, env=env, capture_output=True, text=True, timeout=60).returncode
        except (OSError, subprocess.TimeoutExpired) as error:
            code = error
        if code != 0:
            print(f"- 停止命令没有成功（{code}）：{' '.join(command)}")
    end = clock() + 15.
    while any(_alive(record["pid"]) for record in records) and clock() < end:
        sleep(.2)
    for record in records:
        if _alive(record["pid"]):
            try:
                os.killpg(record["pid"], signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    (state / "started.json").unlink(missing_ok=True)
    end = clock() + EXPIRE_S
    while True:
        ready, problems, parts = probe(nav, env, 2.)
        if parts is None:
            raise ValueError("没法确认导航栈停了没有：" + "；".join(problems))
        if not ready and not parts:
            print("✓ 导航栈已停止")
            return 0 if restore_voice_actions(run=run) else 1
        if clock() >= end:
            print(f"✗ 还有导航程序在运行：{'、'.join(parts)}。它们不是 nav up 启动的，"
                  "请在启动它们的终端按 Ctrl+C 结束，再执行一次 g1-agent nav down")
            return 1
        sleep(1.)


def session_command(nav, site, env):
    """Check the site and return the navigation session's command line and environment."""
    from omni_agent.config import read_env

    from g1_runtime import nav_config as module
    from g1_site import check_planner

    site = Path(site)
    current = site / "current"
    if not current.is_dir():
        raise ValueError(f"站点尚未安装配置（{current}），请先执行 g1-agent setup")
    robot = tomllib.loads((current / "robot.toml").read_text(encoding="utf-8"))
    if not robot.get("planner", {}).get("model"):
        raise ValueError("没有启用大模型，听不懂“去会议室”。请执行 g1-agent setup 配置大模型")
    check_planner(current, robot)
    try:
        secrets = read_env(site / "secrets.env")  # goes before the environment, as in the user service
    except FileNotFoundError:
        secrets = {}  # checked above: this model takes its key from the environment, or needs none
    connection_info(nav)
    content = module.session_config((HERE / "navigation.toml").read_text(encoding="utf-8"), robot)
    state = STATE / NAV_STATE
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = state / "session.toml"
    _write_private(config, content)
    command = [sys.executable, str(HERE / "g1_agent.py"), "--real", "--stop-source", nav["stop_source"],
               "--listen", "--config", str(config), "--navigation", str(nav["places"]),
               "--connection", str(nav["connection"]), "--voice-socket", str(nav["voice_socket"])]
    if (current / "body.json").is_file():
        command += ["--body", str(current / "body.json")]
    return command, {**env, **secrets}


def run_nav(args):
    name = args.nav_command
    if name == "disarm":  # whichever session runs, and however broken the configuration is
        return nav_disarm()
    site = private_site(args.site)
    nav = nav_config(site)
    if name == "arm":
        return nav_arm(nav)
    env = ros_environment(nav)
    if name == "status":
        return 0 if nav_status(nav, env) else 1
    with stack_lock():
        return nav_up(site, nav, env) if name == "up" else nav_down(nav, env)


SITE_ACTIONS = {"init", "prepare", "check", "install", "enable", "rollback"}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="g1-agent", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="首次配置和以后修改配置")

    site = sub.add_parser("site", help="站点配置：init、prepare、check、install、enable、rollback")
    site.add_argument("arguments", nargs=argparse.REMAINDER)

    secret = sub.add_parser("secret", help="在终端隐藏输入慢脑密钥并写入 secrets.env")
    secret.add_argument("key", nargs="?", help="默认是正在使用的大模型的密钥")
    secret.add_argument("--site", type=Path, default=SITE)

    check = sub.add_parser("status", help="自检配置、服务、密钥、语音和当前会话（不申请运动）")
    check.add_argument("--site", type=Path, default=SITE)

    for name, text in (("unlock", "授权当前会话或签发一次启动许可"),
                       ("disarm", "撤回运动授权并请求收回，保留对话"),
                       ("stop", "独立连接本机本体，停止 Agent 动作并锁存")):
        sub.add_parser(name, help=text)

    place = sub.add_parser("place", help="地点文件：init、add、rm、list")
    place.add_argument("--site", type=Path, default=SITE)
    place.add_argument("--file", type=Path, help="地点文件，默认 <site>/places.toml")
    place_sub = place.add_subparsers(dest="place_command", required=True)
    init = place_sub.add_parser("init", help="创建地点文件（policy、limits）")
    init.add_argument("--policy", required=True)
    init.add_argument("--limits", nargs=3, type=float, metavar=("VX", "VY", "WZ"), required=True)
    add = place_sub.add_parser("add", help="把机器人现在站的位置记成一个地点")
    add.add_argument("name")
    add.add_argument("--replace", action="store_true", help="地名已存在时改成现在的位置")
    rm = place_sub.add_parser("rm", help="删除地名")
    rm.add_argument("name")
    place_sub.add_parser("list", help="列出地名")

    nav = sub.add_parser("nav", help="语音导航：up、arm、status、down、disarm")
    nav.add_argument("--site", type=Path, default=SITE)
    nav_sub = nav.add_subparsers(dest="nav_command", required=True)
    for name, text_help in (("up", "启动导航栈、语音和导航会话（不授权，机器人不会走）"),
                            ("arm", "授权当前会话：之后喊它就会走、会做动作，人要在机器人旁边"),
                            ("status", "现在喊它会不会走；不会的话说明原因和下一步"),
                            ("down", "结束导航会话并停止导航栈"),
                            ("disarm", "撤回授权，正在走会停住，保留对话")):
        nav_sub.add_parser(name, help=text_help)

    args = parser.parse_args(argv)
    if args.command == "setup":
        return subprocess.run([sys.executable, str(HERE / "g1_setup.py")]).returncode
    if args.command == "site":
        if not args.arguments or args.arguments[0] not in SITE_ACTIONS:
            parser.error("site 后须接 init、prepare、check、install、enable 或 rollback")
        return subprocess.run([sys.executable, str(HERE / "g1_site.py"), *args.arguments]).returncode
    if args.command == "nav":
        return run_nav(args)
    if args.command == "secret":
        key = args.key or planner_key(args.site)
        value = getpass.getpass(f"输入 {key}（不回显）: ")
        path = save_secret(args.site, key, value)
        print(f"已写入 {path}（权限 0600）")
        return 0
    if args.command == "status":
        return 0 if status(args.site) else 1
    if args.command in ("unlock", "disarm", "stop"):
        return forward("--" + args.command)
    return run_place(args)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\n已中断")
    except (ValueError, KeyError, Rejected, OSError, ImportError, subprocess.SubprocessError) as error:
        sys.exit(f"G1 命令失败 · {error}")
