#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""G1 voice actions, or place navigation with optional standing gestures."""

import argparse
import asyncio
import fcntl
import json
import os
import re
import signal
import sys
from pathlib import Path

import aiohttp

from g1_runtime.activity import Activity
from g1_runtime.body import Body
from g1_runtime.catalog import PROFILE, exclusions
from g1_runtime.compat import tomllib
from g1_runtime.interlock import StopRecord, take_permit
from g1_runtime.operator import Rejected, connect
from g1_runtime.server import Server, local_command, local_control, operator_stop

STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")


def configuration(args):
    navigation = getattr(args, "navigation", None)
    template = "navigation.toml" if navigation else "robot.toml"
    base = (getattr(args, "config", None) or PROFILE.with_name(template)).read_text(encoding="utf-8")
    site = tomllib.loads(base)
    if site.get("runtime") or site.get("template"):
        raise Rejected("本体连接只能使用本次 G1 会话的本地套接字")
    if "voice" in site.get("plugins", {}):
        raise Rejected("请通过 --voice-socket 指定控制通道")
    judge = site.get("plugins", {}).get("judge")
    if site.get("core", {}).get("fast", {}).get("judge_socket"):
        raise Rejected("请通过 plugins.judge 配置判断服务")
    if judge is not None:
        if judge.get("provider") != "intent" or not judge.get("model_id"):
            raise Rejected("请指定已登记的 Intent 版本")
        if args.environment == "real" and judge["model_id"] in ("laya-multilingual-v1", "laya-go2-pilot-q-v1"):
            raise Rejected("通用或 Go2 判断模型仅供仿真评估，实机请使用 G1 整句口令")
    if args.planner and "model" in site.get("planner", {}):
        raise Rejected("慢脑模型只能在配置文件或命令行指定一次")
    if navigation and not (args.planner or site.get("planner", {}).get("model")):
        raise Rejected("地点导航需要配置慢脑模型和密钥")
    # The simulator's remote is a second terminal with --stop. Hardware must
    # explicitly declare a separately tested channel before it can launch.
    source = args.stop_source or "remote"
    base = f'stop_sources = ["{source}"]\n' + base
    if args.text:
        base = re.sub(r"(?m)^[ \t]*wake_word[ \t]*=.*$", "", base)
        base = 'interaction = "text"\n' + base
    else:
        base += f'\n[plugins.voice]\nprovider = "voicekit"\nsocket = {json.dumps(str(args.voice_socket))}\n'
    if args.planner:
        base += (
            f"\n[planner.model]\nbase_url = {json.dumps(args.planner[0])}\n"
            f"model = {json.dumps(args.planner[1])}\ncontext_window = 32768\n"
        )
    return base


async def run_agent(root, args, operator, *, navigation_body=None):
    run = root / "run/omni-agent"
    run.mkdir(parents=True, exist_ok=True)
    cfg = root / "robot.toml"
    cfg.write_text(configuration(args), encoding="utf-8")
    site = tomllib.loads(cfg.read_text(encoding="utf-8"))
    planner = site.get("planner", {}).get("model")
    judge = site.get("plugins", {}).get("judge")
    body = navigation_body
    voice = body.voice if body else operator  # connection that carries the phone's voice records
    if body is None:
        body = Body(operator, disabled=exclusions(args.body), authorized=False, record=StopRecord(root))
        await operator.register()
        if not args.listen:
            await body.authorize(True)
    transport = Server(body)
    server = await asyncio.start_unix_server(transport.serve, path=run / "body.sock")
    agent_python = getattr(args, "agent_python", None) or sys.executable
    children = []
    admin = None
    closing = asyncio.Event()

    def withdraw():
        # A signal can arrive while acquire or the second status read is in flight.
        closing.set()
        body.disarm("会话退出")

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, withdraw)
    try:
        hooks = {}
        if navigation_body:
            async def reload_places():
                try:
                    settings = type(body.cfg).load(args.navigation)
                except (OSError, ValueError) as error:
                    raise Rejected(f"地点文件不可用：{error}") from error
                await body.reload_places(settings)

            hooks = dict(arm_navigation=body.arm_navigation, reload_places=reload_places,
                         places_file=args.navigation, endpoint=operator.endpoint)
        if voice and not args.text:
            voice.activity = Activity(body)
        roles = ["core"]
        if judge:
            roles.insert(0, "judge")
        if planner:
            roles.append("planner")
        for role in roles:
            env = os.environ.copy()
            if agent_python != sys.executable:
                # Do not inject the ROS interpreter's compiled extensions into Core and Planner.
                env.pop("PYTHONPATH", None)
                env.pop("PYTHONHOME", None)
            # secrets.env may hold the keys of several services. Only the planner gets one, its own.
            key = (planner or {}).get("api_key_env", "LLM_API_KEY")
            for name in [name for name in env if name == key or name.startswith("LLM_API_KEY")]:
                if role != "planner" or name != key:
                    del env[name]
            descriptors = ()
            if role == "core":
                command = [agent_python, str(PROFILE.with_name("g1_core.py")), str(root)]
                if voice and voice.activity:
                    descriptors = (voice.activity.writer.fileno(),)
                    command.append(str(descriptors[0]))
            else:
                command = [agent_python, "-m", "omni_agent", "--root", str(root), "run", role, "--config", str(cfg)]
            process = await asyncio.create_subprocess_exec(
                *command, env=env, start_new_session=True, pass_fds=descriptors
            )
            children.append(process)
        if navigation_body and voice:
            await voice.register()  # late, because the service expects a heartbeat from here on
        # Last, because registering changes the authority that nav arm relies on.
        admin = await local_control(run / "operator.sock", body, args.environment, **hooks)
        mode = "地点导航" if navigation_body else "语音动作"
        print(f"G1 {args.environment} / {body.policy} · {mode} · Ctrl+C 退出并交还控制权", flush=True)
        if args.text:
            print(f"另开终端运行 {agent_python} -m omni_agent --root {root} chat", flush=True)
        while not closing.is_set() and not body.stop_requested:
            if any(proc.returncode is not None for proc in children):
                body.latch_stop("agent_exit")
                break
            await body.poll()
            await asyncio.sleep(0.05)
        admin.close()
        while body.active:
            await body.poll()
            await asyncio.sleep(0.05)
        server.close()
        await transport.flush_stops()
        if body.stop_requested:
            await body.record.confirmed()
        if body.stop_requested or not body.halted:
            if navigation_body:
                raise Rejected("导航已锁存，请检查控制端和目标状态，重新启动会话后再授权")
            raise Rejected("停止已锁存，请检查后在本机解锁")
    finally:
        server.close()
        if admin:
            admin.close()
        transport.close()
        if voice and voice.activity:
            voice.activity.close()
            voice.activity = None
        if navigation_body and body.active:
            body.latch_stop("agent_exit")
        body.close()
        # Drop the operator lease before waiting for any model process to exit.
        for link in {operator, voice} - {None}:
            await link.ws.close()
        for proc in children:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()


async def main(args):
    if args.navigation and not args.listen:
        raise Rejected("导航会话须以 --listen 启动，另行授权")
    if getattr(args, "agent_python", None) and not args.navigation:
        raise Rejected("--agent-python 仅用于分开运行导航和 Omni Agent")
    if args.navigation and sys.version_info < (3, 11) and not args.agent_python:
        raise Rejected("请用 --agent-python 指定已安装 Omni Agent 的 Python 3.11 或更新版本")
    root = STATE / "g1-agent" / args.environment
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise Rejected("语音会话目录必须为当前用户私有")
    if args.stop:
        reply = await operator_stop(root / "run/omni-agent/body.sock")
        if not (reply["latched"] and reply["persisted"] and reply["stopped"]):
            raise Rejected(f"未确认停止，请检查运控 · {reply['failures']}")
        print("Agent 动作已停止并锁存")
        return
    control = root / "run/omni-agent/operator.sock"
    if args.arm_navigation:
        await local_command(control, "arm_navigation")
        print("本次会话已获导航许可")
        return
    if args.status or args.disarm:
        info = await local_command(control, "status" if args.status else "disarm")
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return
    permit = root / "unlocked"
    with (root / "session.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            if not args.unlock:
                raise Rejected("已有语音会话在运行") from error
            await local_command(control, "unlock")
            print("已授权当前会话使用当前策略的语音动作")
            return
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
            op = await connect(client, args.connection, args.environment, navigation=bool(args.navigation))
            if not args.listen and (not op.idle or not op.settled or op.status["owner"]):
                raise Rejected(op.issue() or "请先确认已收稳并释放遥控权，或使用 --listen 仅对话")
            if args.unlock:
                permit.write_bytes(b"ready\n")
                print("已解锁，未启动语音")
                return
            if not args.text and not args.voice_socket.is_socket():
                raise Rejected("找不到 VoiceKit 的 voice.sock，请检查服务和路径，文字联调可用 --text")
            if args.listen:
                # Consume a leftover one-shot grant without using it.
                if permit.exists():
                    take_permit(root)
            else:
                take_permit(root)
            if not args.navigation:
                await run_agent(root, args, op)
                return
            from g1_runtime.navigation import NavigationBody, Settings
            from g1_runtime.nav2 import Nav2

            settings = Settings.load(args.navigation)
            try:
                source = Nav2(settings)
            except ImportError as error:
                raise Rejected(f"请先加载 ROS 2 和 Nav2 的 Python 环境 {error}") from error
            try:
                # The credentials in the connection file decide what runs beside navigation.
                granted = json.loads(args.connection.read_text(encoding="utf-8"))
                voice = (await connect(client, args.connection, args.environment)
                         if granted.get("voice_token") else None)
                body = NavigationBody(op, source, settings, record=StopRecord(root), voice=voice,
                                      gestures=bool(granted.get("token")), disabled=exclusions(args.body))
                await run_agent(root, args, op, navigation_body=body)
            finally:
                await asyncio.to_thread(source.close)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sim", dest="environment", action="store_const", const="sim")
    mode.add_argument("--real", dest="environment", action="store_const", const="real")
    parser.add_argument("--connection", type=Path, default=STATE / "humanoid-operator/g1/connection.json")
    maintenance = parser.add_mutually_exclusive_group()
    maintenance.add_argument("--listen", action="store_true", help="常驻对话，启动时无运动权限")
    maintenance.add_argument("--arm-navigation", action="store_true", help="授权当前会话进行地点导航")
    maintenance.add_argument("--status", action="store_true", help="查询当前语音会话、能力和反馈")
    maintenance.add_argument("--disarm", action="store_true", help="撤回运动授权并请求收回，保留对话")
    maintenance.add_argument("--stop", action="store_true", help="独立连接本机本体，停止 Agent 动作并锁存")
    maintenance.add_argument("--unlock", action="store_true", help="检查机器人后，授权当前会话或签发一次启动许可")
    parser.add_argument("--stop-source", choices=("estop", "remote"), help="已独立验证的硬件急停或遥控停止")
    parser.add_argument("--navigation", type=Path, metavar="PLACES", help="地点导航会话，需 --listen")
    parser.add_argument("--agent-python", help="导航会话使用独立的 Omni Agent Python 3.11+ 解释器")
    parser.add_argument("--config", type=Path, help="G1 现场 robot.toml")
    parser.add_argument("--body", type=Path, default=PROFILE, help="本机动作禁用清单")
    parser.add_argument("--text", action="store_true", help="连接 omni-agent chat，不打开 VoiceKit")
    parser.add_argument("--voice-socket", type=Path, default=Path("/run/voicekit/voice.sock"))
    parser.add_argument("--planner", nargs=2, metavar=("BASE_URL", "MODEL"), help="启用慢脑，密钥取 LLM_API_KEY")
    args = parser.parse_args()
    if args.environment == "real" and not (args.stop or args.status or args.disarm or args.unlock
                                           or args.arm_navigation or args.stop_source):
        parser.error("实机须先独立验证停止通道，并通过 --stop-source 声明")
    try:
        asyncio.run(main(args))
    except (OSError, asyncio.TimeoutError, Rejected, aiohttp.ClientError, ValueError, KeyError) as error:
        sys.exit(f"G1 Agent 已退出 · {error}")
