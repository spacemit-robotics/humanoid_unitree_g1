#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""语音和导航的配置页。可以重复执行，选“保存并启动”才会生效。不会让机器人动。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextlib
import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple
from urllib.parse import urlsplit

from g1_runtime.prompts import Back, clear, pad, select, text

HERE = Path(__file__).resolve().parent
SDK = Path(*HERE.parts[:-5])  # the same depth in the source tree and in output/staging
SITE = Path(os.environ.get("G1_AGENT_SITE") or Path.home() / ".config/g1-agent").absolute()
CONNECTION = ".local/state/humanoid-operator/g1/connection.json"
ARP = Path("/proc/net/arp")  # hosts this board has talked to lately; flags 0x0 mean no answer
OPERATOR_PORT = 8766  # default of the operator service
LOCAL = ("localhost", "127.0.0.1")
FASTLIO = Path("/opt/fastlio2_ros2/setup.bash")
ROS = Path("/opt/ros")
GUIDE = "application/ros2/humanoid/slam_nav2_g1.md"
# Everything the launch files in nav.toml load.
ROS_PACKAGES = ("nav2_bringup", "nav2_regulated_pure_pursuit_controller", "nav2_theta_star_planner", "rtabmap_slam",
                "rtabmap_util", "imu_complementary_filter", "realsense2_camera")
MAP = ".ros/g1_rgbd_map.db"  # where the mapping launch file writes by default
NO_MAP = "缺少建好的地图（.db 文件）"
VOICE_USE = "人站到机器人旁边，执行 g1-agent unlock 授权，再说“小进小进，挥挥手”"
NO_MODEL = "没有启用大模型，听不懂“去会议室”"
DENIED = "密码不对，或者登录名不对"
MODELS = [("DeepSeek", "只需要填 API Key"),
          ("其他兼容 OpenAI 接口的服务", "自己填地址、模型名和 API Key，服务须支持流式工具调用"),
          ("不用大模型", "“挥挥手”“停下”这类固定口令照常能用，不能对话和导航")]

SOUND_CARDS = {
    "usb-Space_touch_Team._SPV_Composite_Device": dict(
        input_device=0, output_device=0, capture_channels=4, playback_channels=2, speech_channel=2,
        reference_channel=1, delay_ms=5, playback_peak_dbfs=-6),
}


def staging():
    """Directory holding the built programs, also when this copy was installed next to it."""
    for root in (HERE.parents[2], SDK / "output/staging"):
        if (root / "bin/voicekitd").is_file():
            return root
    raise ValueError(f"没有找到编译好的 voicekitd，请先在 {SDK} 编译整个 G1 目标")


def prepare_python(site, built):
    """Install the agent in its own environment. It keeps the system packages because ROS needs them."""
    wheels = sorted((built / "share/omni-agent/wheels").glob("spacemit_omni_agent-*.whl"),
                    key=lambda path: path.stat().st_mtime)
    if not wheels:
        raise ValueError("没有编译出 Omni Agent，请在 SDK 根目录执行 (cd components/omni_agent && mm)")
    venv, wheel = site / "venv", wheels[-1]
    python, stamp = venv / "bin/python", venv / "omni-agent.sha256"
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if not python.exists() or not stamp.is_file() or stamp.read_text() != digest:
        print("正在安装 Omni Agent…", flush=True)
        base = getattr(sys, "_base_executable", sys.executable)
        if subprocess.run([base, "-m", "venv", "--system-site-packages", venv]).returncode:
            raise ValueError("创建 Python 环境失败，请先执行 sudo apt install python3-venv")
        pip = [python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
        # The version number does not change between builds, so pip would keep the old wheel.
        for packages in (["--force-reinstall", "--no-deps", wheel], [wheel, "aiohttp>=3.9,<4"]):
            if subprocess.run([*pip, *packages]).returncode:
                raise ValueError("下载或安装 Python 依赖失败，请检查网络，具体原因见上面的 pip 输出")
        stamp.write_text(digest)
    settings = site / "env"
    lines = settings.read_text(encoding="utf-8").splitlines() if settings.is_file() else []
    kept = [line for line in lines if not re.match(r"\s*(G1_AGENT_PYTHON|PYTHONPATH)=", line)]
    settings.write_text("\n".join([f"G1_AGENT_PYTHON={shlex.quote(str(python))}", *kept]) + "\n", encoding="utf-8")
    print("✓ Omni Agent 已安装")
    return python


async def greet(path, navigation=True):
    """Log in with the voice and navigation credentials. Reads the robot state, requests nothing."""
    import aiohttp

    from g1_runtime.operator import connect

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
        for role in (True, False) if navigation else (False,):
            await connect(client, path, "real", navigation=role)


def find_boards():
    """Addresses that run a G1 service, among this board and the hosts it already talks to. Nothing is scanned."""
    async def answers(host):
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, OPERATOR_PORT), 1)
        except (OSError, asyncio.TimeoutError):
            return False
        writer.close()
        return True

    async def probe(hosts):
        return [host for host, found in zip(hosts, await asyncio.gather(*map(answers, hosts))) if found]

    known = [line.split() for line in ARP.read_text().splitlines()[1:]] if ARP.is_file() else []
    return asyncio.run(probe(["127.0.0.1", *(entry[0] for entry in known if entry[2] != "0x0")]))


def read_connection(host, user, password=None):
    """Return the credential file of the motion board, or what went wrong, as (text, reason).

    Without a password only SSH keys are tried.
    """
    if host in LOCAL:
        path = Path.home() / CONNECTION
        return (path.read_text(encoding="utf-8"), "") if path.is_file() else ("", f"没有 {path}，请先启动 G1 服务")
    # The user has just picked the address, so a new host is accepted. A changed one is not.
    command = ["ssh", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new"]
    env = dict(os.environ)
    with tempfile.TemporaryDirectory(dir=Path.home()) as folder:
        if password is None:
            command += ["-o", "BatchMode=yes"]
        else:
            # ssh asks this helper instead of the terminal, so that Esc works here like everywhere else.
            helper = Path(folder) / "password"
            helper.write_text('#!/bin/sh\nprintf "%s\\n" "$G1_SETUP_PASSWORD"\n', encoding="utf-8")
            helper.chmod(0o700)
            env.update(SSH_ASKPASS=str(helper), SSH_ASKPASS_REQUIRE="force", G1_SETUP_PASSWORD=password)
            command += ["-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1"]
        result = subprocess.run([*command, "--", f"{user}@{host}", "cat", CONNECTION], env=env, text=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode == 0:
        return result.stdout, ""
    if result.returncode != 255:
        return "", "登录成功了，但运控板上还没有凭据。请先在运控板启动一次 G1 服务"
    if "Permission denied (publickey)" in result.stderr:
        return "", "运控板不允许用密码登录，请先把本机的 SSH 公钥加到运控板"
    if "Permission denied" in result.stderr:
        return "", DENIED
    if "Host key verification failed" in result.stderr:
        return "", f"{host} 换过系统，或者换了一块板子。确认地址没错后，执行 ssh-keygen -R {host} 再试"
    return "", f"连不上 {host}：{(result.stderr.strip().splitlines() or ['没有响应'])[-1]}"


def credentials(text, host):
    """Check the credential file and point it at the address the board was reached at."""
    try:
        info = json.loads(text)
        port = urlsplit(info["endpoint"]).port or OPERATOR_PORT
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"运控板的 ~/{CONNECTION} 内容不完整，请重启它的 G1 服务") from None
    missing = [name for name in ("navigation_token", "voice_token", "token") if not info.get(name)]
    if missing:
        raise ValueError(f"运控板凭据缺少 {'、'.join(missing)}，请更新运控板的 humanoid_common 并启用 managed_motion")
    # The service writes its own loopback address into the file.
    info["endpoint"] = f"ws://{host}:{port}"
    return info


def board_state(path, host):
    """Log in to the motion board with a credential file and say how that went."""
    import aiohttp

    from g1_runtime.operator import Rejected

    try:
        navigation = "navigation_token" in json.loads(path.read_text(encoding="utf-8"))
        asyncio.run(greet(path, navigation))
        return Row("✓", f"{host}，已连接") if navigation else Row(
            "!", f"{host}，已连接，只能用语音动作", "连接文件里没有导航凭据，按回车重新连接可以补上")
    except Rejected as error:
        return Row("✗", f"{host}，凭据不能用", f"{error}\n按回车重新连接")
    except (OSError, ValueError, KeyError, aiohttp.ClientError) as error:
        return Row("✗", f"{host}，没有响应",
                   f"{error}\n请启动它的 G1 服务，并确认两块板子的网线已接好，再按回车重新连接")


def try_model(model, key):
    """Send one short request shaped like the planner's. Returns what went wrong, or an empty string."""
    import httpx

    tool = {"name": "noop", "description": "noop", "parameters": {"type": "object", "properties": {}}}
    body = {"model": model["model"], "messages": [{"role": "user", "content": "你好"}], "max_tokens": 16,
            "stream": True, "stream_options": {"include_usage": True},
            "tools": [{"type": "function", "function": tool}]}
    try:
        with httpx.stream("POST", model["base_url"] + "/chat/completions", json=body, timeout=10,
                          headers={"Authorization": f"Bearer {key}"}) as reply:
            if reply.status_code == 200:
                return ""
            detail = " ".join(reply.read().decode("utf-8", "replace").split())[:200]
            if detail.startswith("<"):  # a proxy's web page, not an answer of the service
                detail = "（检查地址和代理设置）"
            return {401: "API Key 不对", 402: "账户余额不足", 404: "地址或模型名不对"}.get(
                reply.status_code, f"HTTP {reply.status_code} {detail}")
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        return f"连不上 {model['base_url']}（{error or type(error).__name__}）"
    except UnicodeError:
        return "API Key 里有中文或全角字符"


def with_model(text, model):
    """Replace the [planner.model] tables of robot.toml, or remove them when there is no model."""
    from g1_runtime.compat import tomllib
    from g1_runtime.nav_config import model_table

    kept, inside = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("["):
            inside = re.match(r"\s*\[\s*planner\s*\.\s*model\s*[].]", line) is not None
        if not inside:
            kept.append(line)
    text = "\n".join(kept).rstrip() + "\n" + (f"\n{model_table(model)}\n" if model else "")
    tomllib.loads(text)
    return text


def key_name(url):
    """Name of a service's key in secrets.env. A digest tells services behind one host apart.

    Configurations keep the name they were saved with, so one that a rollback returns to finds its own key.
    """
    host = re.sub(r"[^A-Z0-9]", "_", urlsplit(url).netloc.rpartition("@")[2].upper())
    return f"LLM_API_KEY_{host}_{hashlib.sha256(url.encode()).hexdigest()[:8].upper()}"


def sound_card(folder=Path("/dev/snd/by-id")):
    """Return (USB device name, ALSA card number), or None when there is no single USB card."""
    links = sorted(folder.iterdir()) if folder.is_dir() else []
    cards = [(link.name, link.resolve().name.removeprefix("controlC")) for link in links
             if link.name.startswith("usb-")]
    return cards[0] if len(cards) == 1 else None


def measured_sound(site):
    """Whether the draft holds settings made for a sound card, which are never replaced."""
    path = site / "draft/voicekit.json"
    if not path.is_file():
        return False
    audio = json.loads(path.read_text(encoding="utf-8"))["audio"]
    return (audio.get("input_device", -1), audio.get("capture_channels", 1)) != (-1, 1)


def draft_voice(site, card):
    """Fill in the settings of a known sound card."""
    known = next((layout for name, layout in SOUND_CARDS.items() if card and card[0].startswith(name)), None)
    if known is None or measured_sound(site):
        return
    path = site / "draft/voicekit.json"
    voice = json.loads(path.read_text(encoding="utf-8"))
    voice["audio"].update(known)
    voice["audio"]["wake_ack"]["gain_db"] = -6
    path.write_text(json.dumps(voice, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def navigation_problems(built):
    """What the navigation stack still needs on this board."""
    ros = next(iter(sorted(ROS.glob("*/setup.bash"))), None)
    needed = [(ros, " ROS 2"), (FASTLIO, "雷达里程计 FAST-LIO（/opt/fastlio2_ros2）"),
              (built / "share/humanoid", "导航包，在 SDK 根目录执行 (cd application/ros2/humanoid && mm --with-deps)")]
    problems = [f"缺少{title}" for path, title in needed if path is None or not path.exists()]
    missing = [f"ros-{ros.parent.name}-{name.replace('_', '-')}" for name in ROS_PACKAGES
               if not any((root / "share" / name).exists() for root in (ros.parent, built))] if ros else []
    if missing:
        problems.append(f"缺少 ROS 包，执行 sudo apt install {' '.join(missing)}")
    home = Path.home() / "spacemit_robot"
    if not home.exists() or home.resolve() != SDK:
        problems.append(f"导航的启动脚本只认 ~/spacemit_robot，请执行 ln -s {SDK} ~/spacemit_robot")
    return problems


def navigation_help(problems):
    return "\n".join(["导航还不能用（不影响语音动作）：", *("✗ " + problem for problem in problems),
                      f"安装和建图见导航文档 {SDK / GUIDE}", "处理好后再执行一次 g1-agent setup"])


def read_map(site):
    """Return (map in nav.toml or None, why nav.toml cannot be used or an empty string)."""
    from g1_runtime import nav_config
    from g1_runtime.compat import tomllib

    path = site / "nav.toml"
    if not path.is_file():
        return None, ""
    try:
        return Path(nav_config.load(path, site)["database"]), ""
    except ValueError as error:
        with contextlib.suppress(ValueError, TypeError, KeyError):
            return Path(tomllib.loads(path.read_text(encoding="utf-8"))["database"]), str(error)
        return None, str(error)


def places_file(site):
    """The place file that navigation uses. A usable nav.toml may name another one."""
    from g1_runtime import nav_config

    with contextlib.suppress(ValueError):
        return nav_config.load(site / "nav.toml", site)["places"]
    return site / "places.toml"


def map_files(current):
    """Maps next to the current one and in the default folder, newest first."""
    from g1_runtime.localization import map_identity

    folders = {Path.home() / Path(MAP).parent, *([current.parent] if current else [])}
    files = []
    for file in {file for folder in folders if folder.is_dir() for file in folder.glob("*.db")}:
        with contextlib.suppress(Exception):
            map_identity(file)
            files.append(file)
    return sorted(files, key=lambda file: file.stat().st_mtime, reverse=True)


def write_navigation(site, built, database, reset_places=False):
    """Write nav.toml for a map. A valid file only gets the new map, so changes made by hand stay."""
    from g1_runtime import nav_config, places
    from g1_runtime.toml_writer import toml_value

    path, draft = site / "nav.toml", site / "nav.toml.new"
    line, now = f"database = {toml_value(str(database))}", read_map(site)
    if now != (database, ""):
        if now[0] and not now[1]:
            content = re.sub(r"(?m)^[ \t]*([\"']?)database\1[ \t]*=.*$", lambda _: line,
                             path.read_text(encoding="utf-8"), count=1)
        else:
            ros = next(iter(sorted(ROS.glob("*/setup.bash"))))
            launch = ["ros2", "launch", "humanoid"]
            start = [[str(SDK / "application/ros2/humanoid/scripts/g1/start_odom.sh")],
                     [*launch, "g1_body_tf.launch.py", "connection_file:={connection}"],
                     [*launch, "g1_rgbd_slam.launch.py", "localization:=true", "database_path:={database}"],
                     [*launch, "g1_rgbd_nav2.launch.py"]]
            content = "\n".join([
                "# 由 g1-agent setup 生成，可以手改", line,
                "domain = 73  # 与 start_odom.sh 中的 ROS_DOMAIN_ID 一致",
                f"ros_setup = {toml_value([str(ros), str(built / 'setup.bash')])}",
                "start = [", *(f"  {toml_value(command)}," for command in start), "]"]) + "\n"
        draft.write_text(content, encoding="utf-8")
        if nav_config.load(draft, site)["database"] != database:
            raise ValueError(f"没能更新 {path} 里的地图，请手动把 database 改成 {database}，再保存一次")
        # An interrupted run must not lose the map that was in use.
        if path.is_file():
            path.replace(site / "nav.toml.bak")
        draft.replace(path)
    points = places_file(site)
    if not points.exists():
        points.parent.mkdir(parents=True, exist_ok=True)
        places.create(points, "stand", (0.6, 0., 1.))
    elif reset_places:
        data = places.read(points)
        shutil.copyfile(points, points.with_name(points.name + ".bak"))
        places.write(points, {**data, "map_id": "", "places": {}})


def install_services(site, built, card):
    import g1_site

    daemon = built / "bin/voicekitd"
    print("正在准备语音模型，第一次要下载约 1.3 GB…", flush=True)
    g1_site.validate(site / "draft", daemon, "remote", prepare=True)
    with contextlib.redirect_stdout(io.StringIO()):
        g1_site.install(site, daemon, "remote", card, refresh=True)
        g1_site.enable(site)


def wait_voice(site, timeout=40):
    """Wait for a voice session, or raise with the failed checks of g1-agent status."""
    from g1_ctl import lingering, status

    print("正在等语音服务就绪…", flush=True)
    end = time.monotonic() + timeout
    while True:
        report = io.StringIO()
        with contextlib.redirect_stdout(report):
            ready = status(site)
        rows = report.getvalue().splitlines()
        if ready and any(row.startswith("✓ 当前会话") for row in rows):
            print("✓ 语音服务已就绪，" + ("开机" if lingering() else "登录") + "后自动运行")
            return
        if time.monotonic() >= end:
            failed = [row[2:] for row in rows if row.startswith("✗")] or ["对话程序没有起来"]
            raise ValueError(f"语音服务没有正常运行：{'；'.join(failed)}\n"
                             "执行 journalctl --user -u g1-agent -n 20 查看原因")
        time.sleep(2)


def link_path():
    return Path.home() / ".local/bin/g1-agent"


def command_link(built):
    """True when the link for new terminals is there, None when nothing is, False when it is another program."""
    link = link_path()
    if not link.exists() and not link.is_symlink():
        return None
    return link.resolve() == (built / "bin/g1-agent").resolve()


def set_command_link(built, wanted):
    """A new terminal does not have the SDK on its PATH, so keep a link where it always looks."""
    link, state = link_path(), command_link(built)
    if wanted and state is None:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(built / "bin/g1-agent")
    elif not wanted and state:
        link.unlink()


class Row(NamedTuple):
    """How one setting looks on the page: ✓ fine, ! works in part, ✗ missing or broken."""

    mark: str
    text: str
    detail: str = ""


class Setup:
    """The settings page. Changes are kept in memory until save()."""

    def __init__(self, site, built):
        import g1_site
        from g1_ctl import lingering
        from g1_runtime import places
        from g1_runtime.compat import tomllib
        from omni_agent.config import read_env

        self.site, self.built = site, built
        self.first = not (g1_site.user_units() / "default.target.wants/g1-agent.service").is_symlink()
        self.failure = ""  # why the last save() did not finish
        # Motion board: `credentials` holds new ones that are not saved yet.
        self.connection, self.credentials, self.host = site / "connection.json", None, ""
        if self.connection.is_file():
            with contextlib.suppress(ValueError, KeyError, TypeError):
                self.host = urlsplit(json.loads(self.connection.read_text(encoding="utf-8"))["endpoint"]).hostname or ""
        # Model: None means that it is not used.
        robot, secrets = site / "draft/robot.toml", site / "secrets.env"
        self.model, self.key, self.new_model = None, "", False
        if robot.is_file():
            self.model = tomllib.loads(robot.read_text(encoding="utf-8")).get("planner", {}).get("model")
        partial = self.model is not None and not (self.model.get("base_url") and self.model.get("model"))
        if partial:
            self.model = None
        if self.model and secrets.is_file():
            self.key = read_env(secrets).get(self.model.get("api_key_env", "LLM_API_KEY"), "")
        self.board_row = Row("✗", "还没有连接", "语音动作和导航靠它指挥机器人")
        self.model_row = (Row("✗", "配置不完整，按回车重新选", NO_MODEL) if partial else
                          Row("!", "还没有配置", NO_MODEL) if self.first else Row("-", "不用，只听固定口令", NO_MODEL))
        # Map: `map` is the one to use, `old_map` the one the marked places belong to.
        self.map, self.nav_error = read_map(site)
        self.old_map, self.reset_places, self.marked = self.map, False, 0
        self.places = places_file(site)
        if self.places.is_file():
            with contextlib.suppress(ValueError):
                self.marked = len(places.read(self.places)["places"])
        # Switches: the first run suggests both.
        self.lingering = lingering()
        self.autostart = self.first or bool(self.lingering)
        self.link = self.first or command_link(built) is True
        self.saved = (self.autostart, self.link, self.map)

    # --- What the page shows -------------------------------------------------------------------------------------

    def check(self):
        """Try the saved credentials and the saved model."""
        print("正在检查现在的配置…", flush=True)
        with ThreadPoolExecutor() as pool:
            board = pool.submit(board_state, self.connection, self.host) if self.connection.is_file() else None
            reason = pool.submit(try_model, self.model, self.key) if self.model and self.key else None
            if board:
                self.board_row = board.result()
            if reason:
                self.show_model(reason.result())
            elif self.model:
                self.model_row = Row("✗", f"{self.model['model']}，还没有 API Key")

    def show_model(self, reason=""):
        name = f"{self.model['model']}（{urlsplit(self.model['base_url']).hostname}）"
        self.model_row = Row("!", f"{name}，现在不能用", reason) if reason else Row("✓", name)

    def environment_row(self):
        problems = navigation_problems(self.built)
        if not problems:
            return Row("✓", "已装好")
        return Row("!", f"还缺 {len(problems)} 样，不影响语音动作", navigation_help(problems))

    def map_row(self):
        if navigation_problems(self.built):
            return Row("-", "装好导航环境后再选")
        if not self.map:
            return Row("!", "还没有选，不能导航", f"建图方法见导航文档 {SDK / GUIDE}")
        if not self.map.is_file():
            return Row("✗", f"找不到 {self.map.name}", str(self.map))
        notes = [str(self.map)]
        if self.nav_error:
            notes.append(f"现在的 nav.toml 不能用（{self.nav_error}），保存时会重新生成，旧文件备份为 nav.toml.bak")
        if self.reset_places:
            notes.append(f"保存时会清空地点，要重新标，旧文件备份为 {self.places.name}.bak")
        return Row("✓", self.map.name, "\n".join(notes))

    def sound_row(self):
        card, measured = sound_card(), measured_sound(self.site)
        if card is None:
            missing = "没有找到 USB 声卡，或者插了不止一个"
            return Row("!", "沿用已有的设置", missing) if measured else Row("✗", missing, "插好后按回车重新检查")
        if measured or any(card[0].startswith(name) for name in SOUND_CARDS):
            return Row("✓", "沿用已有的设置" if measured else "已识别", card[0])
        return Row("!", "没有现成的设置，先按单声道使用",
                   f"{card[0]}\n喊不应时调整 {self.site / 'draft/voicekit.json'}，再保存一次")

    def changed(self):
        return bool(self.credentials or self.new_model or self.reset_places
                    or (self.autostart, self.link, self.map) != self.saved)

    # --- Changing one setting ------------------------------------------------------------------------------------

    def edit_board(self):
        print("正在找运控板…", flush=True)
        found = find_boards()
        hosts = list(dict.fromkeys([*([self.host] if self.host else []), *found]))
        rows = [(("本机" if host in LOCAL else host) +
                 ("   正在运行 G1 服务" if host in found else "   现在没有响应"), "")
                for host in hosts]
        rows.append(("输入别的地址", "在运控板上执行 hostname -I 可以查到"))
        title = "运控板是哪一块？附近可能有别的机器人，不确定就在运控板上执行 hostname -I 核对"
        while True:
            index = select(title, rows)
            with contextlib.suppress(Back):
                host = hosts[index] if index < len(hosts) else text("运控板的 IP 地址")
                if not host:
                    continue
                user = "" if host in LOCAL else text(f"{host} 的登录名", getpass.getuser())
                if self.log_in(host, user):
                    return

    def log_in(self, host, user):
        """Fetch the credentials. An SSH key is enough, otherwise the password is asked for."""
        from g1_ctl import _write_private

        print(f"正在连接 {host}…", flush=True)
        if host == self.host and self.connection.is_file() and not self.credentials:
            self.board_row = board_state(self.connection, host)
            if self.board_row.mark == "✓":
                return True
        reply, reason = read_connection(host, user)
        while reason == DENIED:
            password = ""
            while not password:
                password = text(f"{user}@{host} 的登录密码，没改过就是出厂的 bianbu", secret=True)
            reply, reason = read_connection(host, user, password)
            if reason == DENIED:
                print(f"✗ {reason}。忘了密码，可以给运控板接上屏幕和键盘，执行 sudo passwd {user} 重设")
        try:
            info = None if reason else credentials(reply, host)
        except ValueError as error:
            reason = str(error)
        if reason:
            print(f"✗ {reason}")
            return False
        with tempfile.TemporaryDirectory(dir=self.site) as folder:
            path = Path(folder) / "connection.json"
            _write_private(path, json.dumps(info))
            self.board_row = board_state(path, host)
        self.credentials, self.host = info, host
        return True

    def edit_model(self):
        from g1_runtime.compat import tomllib

        preset = tomllib.loads((HERE / "deepseek.toml").read_text(encoding="utf-8"))["planner"]["model"]
        now = self.model or {}
        custom = now if now and now["base_url"] != preset["base_url"] else {}
        index = 1 if custom else 0 if now or self.first else 2
        while True:
            index = select("大模型负责对话，也负责听懂“去会议室”，需要联网", MODELS, index)
            if index == 2:
                self.model, self.key, self.new_model = None, "", True
                self.model_row = Row("-", "不用，只听固定口令", NO_MODEL)
                return
            with contextlib.suppress(Back):
                model = self.ask_service(custom) if index == 1 else now if now and not custom else {
                    **preset, "api_key_env": key_name(preset["base_url"])}
                # A saved key is only ever offered to the service it was entered for.
                saved = self.key if now.get("base_url") == model["base_url"] else ""
                if self.ask_key(model, saved, required=index == 0):
                    return

    @staticmethod
    def ask_service(custom):
        while True:
            url = text("接口地址，例如 https://api.example.com/v1", custom.get("base_url", ""))
            url = url.rstrip("/").removesuffix("/chat/completions")
            if url.startswith(("http://", "https://")):
                break
            print("✗ 地址要以 http:// 或 https:// 开头")
        name = ""
        while not name:
            name = text("模型名", custom.get("model", ""))
        settings = custom if custom.get("base_url") == url else {
            "context_window": 32768, "vision": False, "api_key_env": key_name(url)}
        return {**settings, "base_url": url, "model": name}

    def ask_key(self, model, saved, required):
        """Ask for the key until it works. Returns False to choose another model."""
        empty = "直接回车沿用已保存的" if saved else "" if required else "服务不需要就直接回车"
        while True:
            key = text(f"{model['model']} 的 API Key" + (f"（{empty}）" if empty else ""), secret=True) or saved
            if not key and required:
                print("✗ API Key 不能为空")
                continue
            key = key or "none"
            print("正在试一下大模型…", flush=True)
            reason = try_model(model, key)
            answer = 1
            if reason:
                print(f"✗ {reason}")
                answer = select("大模型现在不能用", [
                    ("重新输入 API Key", ""), ("先用这个，以后再处理", ""), ("换一个大模型", "")])
            if answer == 1:
                self.model, self.key, self.new_model = model, key, True
                self.show_model(reason)
                return True
            if answer == 2:
                return False

    def edit_map(self):
        from g1_runtime.localization import map_identity

        if navigation_problems(self.built):
            return
        while True:
            files = map_files(self.map)
            rows = [(f"{file.name}   {time.strftime('%Y-%m-%d %H:%M', time.localtime(file.stat().st_mtime))}"
                     + ("   正在用" if file == self.old_map else ""), str(file)) for file in files]
            rows.append(("输入别的路径", f"还没有地图时按 Esc 返回。建图方法见导航文档 {SDK / GUIDE}"))
            index = select("导航用哪张地图？", rows, files.index(self.map) if self.map in files else 0)
            with contextlib.suppress(Back):
                file = files[index] if index < len(files) else text("地图文件（.db）的路径")
                if not file:
                    continue
                file = Path(file).expanduser().absolute()
                try:
                    map_identity(file)
                except Exception as error:
                    print(f"✗ 读不了地图 {file}（{error}）")
                    continue
                self.reset_places = self.marked > 0 and file != self.old_map and not self.keep_places()
                self.map = file
                return

    def keep_places(self):
        """Another map may have another origin, and neither file tells. Wrong places would send the robot astray."""
        return select(f"已经标过 {self.marked} 个地点，换地图后它们的位置可能对不上", [
            ("重新标地点", f"保存时清空，旧文件备份为 {self.places.name}.bak"),
            ("地点还能用", "只有新地图是在原来那张上接着建的，才选这个")]) == 1

    def edit_autostart(self):
        self.autostart = not self.autostart

    def edit_link(self):
        if command_link(self.built) is not False:
            self.link = not self.link

    # --- The page ------------------------------------------------------------------------------------------------

    def settings(self):
        """Name, state and editor of every line. A line without an editor is only checked again."""
        other = command_link(self.built) is False
        yes = {True: "是", False: "否"}
        return [
            ("运控板", self.board_row, self.edit_board),
            ("大模型", self.model_row, self.edit_model),
            ("导航环境", self.environment_row(), None),
            ("导航地图", self.map_row(), self.edit_map),
            ("声卡", self.sound_row(), None),
            ("开机自动运行", Row(" ", yes[self.autostart], "语音服务开机自动启动，退出登录也不停。按回车切换"),
             self.edit_autostart),
            ("新终端直接能用", Row(" ", "否" if other else yes[self.link],
                            f"{link_path()} 已经是别的程序，不会改动" if other else
                            f"在 {link_path().parent} 建一个 g1-agent 链接，下次登录生效。按回车切换"), self.edit_link),
        ]

    def guide(self):
        """First run: ask for what is missing, one after the other. Esc leaves one out."""
        missing = {"运控板": self.board_row.mark == "✗", "大模型": not self.model, "导航地图": not self.map}
        if any(missing.values()):
            print("第一次配置，会依次问运控板、大模型和地图。按 Esc 可以先跳过，最后还能核对和修改。")
        for number, (name, _, edit) in enumerate(self.settings()):
            if missing.get(name):
                with contextlib.suppress(Back):
                    edit()
                row = self.settings()[number][1]
                print(f"{row.mark} {name}：{row.text}\n")

    def run(self):
        """Show the page until the settings are in use, or the user leaves. Returns the exit code."""
        index, keep = None, False  # keep: the output above explains a failure
        while True:
            if not keep:
                clear()
            keep, settings = False, self.settings()
            rows = [(f"{pad(name, 16)}{row.mark} {row.text}", row.detail) for name, row, _ in settings]
            save, leave = len(rows) + 1, len(rows) + 2
            rows += [("", ""), ("保存并启动" + ("   ✗ 上次没有成功" if self.failure else ""), self.failure),
                     ("退出，不保存", "")]
            if index is None:
                index = next((number for number, (_, row, _) in enumerate(settings) if row.mark == "✗"), save)
            try:
                index = select("G1 语音和导航配置", rows, index, "↑↓ 选择   回车修改   q 退出")
                if index == leave:
                    raise Back
            except Back:
                if not self.changed() or self.leave():
                    print("已退出，没有保存" if self.changed() else "已退出")
                    return 1
                continue
            if index == save:
                try:
                    return self.save()
                except Back:
                    continue
                except (ValueError, OSError, ImportError) as error:
                    self.failure = str(error)
                except subprocess.CalledProcessError as error:
                    self.failure = f"这条命令执行失败，原因见上面的输出：{' '.join(map(str, error.cmd))}"
                print(f"✗ {self.failure}")
                self.check()
                keep = True
            elif settings[index][2]:
                with contextlib.suppress(Back):
                    settings[index][2]()

    @staticmethod
    def leave():
        with contextlib.suppress(Back):
            return select("有改动还没有保存", [("回去继续", ""), ("不保存，退出", "")]) == 1
        return False

    def save(self):
        """Write everything and start the services. Returns the exit code."""
        import g1_site
        from g1_ctl import _write_private, save_secret

        if self.first and select("安全确认：用手机或手柄能让机器人停下吗？语音不能代替它",
                                 [("还没有试过", "先试一次，再回来保存"), ("试过，能停下", "")]) == 0:
            raise Back
        self.first = False
        check_idle()  # again, because nav up may have been executed since this page was opened
        # Whatever is written is no longer a change, so that saving again after a failure does not repeat it.
        if self.credentials:
            _write_private(self.connection, json.dumps(self.credentials, indent=2) + "\n")
            self.credentials = None
        with contextlib.redirect_stdout(io.StringIO()):
            g1_site.init(self.site)
        if self.new_model:
            if self.model:
                save_secret(self.site, self.model.get("api_key_env", "LLM_API_KEY"), self.key)
            robot = self.site / "draft/robot.toml"
            robot.write_text(with_model(robot.read_text(encoding="utf-8"), self.model), encoding="utf-8")
            self.new_model = False
        card = sound_card()
        draft_voice(self.site, card)
        navigation = navigation_problems(self.built)
        if not navigation and self.map and self.map.is_file():
            write_navigation(self.site, self.built, self.map, self.reset_places)
            self.marked = 0 if self.reset_places else self.marked
            self.old_map, self.nav_error, self.reset_places = self.map, "", False
        elif not navigation:
            navigation = [f"找不到地图 {self.map}" if self.map else NO_MAP]
        if not self.model:
            navigation = [NO_MODEL, *navigation]
        set_command_link(self.built, self.link)
        if self.lingering is not None and self.autostart != self.lingering:
            verb = ("disable", "enable")[self.autostart] + "-linger"
            if subprocess.run(["loginctl", verb]).returncode:
                print(f"- 没有设置成功，可以执行 sudo loginctl {verb} $USER")
            else:
                self.lingering = self.autostart
        self.saved = (self.autostart, self.link, self.map)
        install_services(self.site, self.built, card)
        problems = [f"运控板 {self.board_row.text}"] if self.board_row.mark == "✗" else []
        if card is None and not measured_sound(self.site):
            problems.append("没有找到 USB 声卡，或者插了不止一个")
        if problems:
            raise ValueError("已保存，但语音动作和导航还不能用：" + "；".join(problems) + "\n处理好后再选“保存并启动”")
        wait_voice(self.site)
        return report(navigation)


def check_idle():
    """Refuse while the robot is in use. A navigation session keeps the map that it was started with."""
    from g1_ctl import navigation_places, session_info
    from g1_runtime.operator import Rejected

    try:
        info = session_info()
    except Rejected as error:
        raise ValueError(error) from None
    if info and (navigation_places(info) is not None or info["state"]["active_actions"]):
        raise ValueError("机器人正在使用中，先执行 g1-agent nav down")


def report(navigation):
    if navigation:
        print(f"\n✓ 语音动作可以用了。{VOICE_USE}\n\n{navigation_help(navigation)}")
        return 1
    print("\n✓ 配置完成。第一次使用：\n"
          "  g1-agent nav up            启动导航，机器人不会走\n"
          "  g1-agent place add 会议室    把机器人带到位、站稳，记成一个地点。然后再执行一次 nav up\n"
          "  g1-agent nav arm           人站到机器人旁边、放开遥控后授权，之后喊“小进小进，去会议室”\n"
          "要改配置就再执行一次 g1-agent setup")
    return 0


def main():
    if len(sys.argv) > 1:
        sys.exit("用法：g1-agent setup（没有参数）")
    SITE.mkdir(mode=0o700, parents=True, exist_ok=True)
    built = staging()
    if Path(sys.prefix).resolve() != (SITE / "venv").resolve():
        if sys.version_info < (3, 11):
            raise ValueError("Omni Agent 需要 Python 3.11 或更新版本。装好后用 G1_AGENT_PYTHON 指定它再执行")
        from g1_runtime.nav_config import private_site

        private_site(SITE)  # before anything in it is run
        python = prepare_python(SITE, built)
        env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
        sys.stdout.flush()
        os.execve(python, [str(python), str(Path(__file__).resolve())], env)

    from g1_ctl import private_site

    site = private_site(SITE)
    check_idle()
    page = Setup(site, built)
    page.check()
    if page.first:
        page.guide()
    return page.run()


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("\n已中断，没有保存的改动不会生效。再执行一次 g1-agent setup 可以继续")
    except (ValueError, OSError, ImportError) as error:
        sys.exit(f"G1 配置没有完成 · {error}\n处理后再执行一次 g1-agent setup")
