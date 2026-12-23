#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Foreground G1 voice session. Run only after the operator has handed over a stationary G1."""

import argparse
import asyncio
import fcntl
import json
import os
import signal
import sys
from pathlib import Path

import aiohttp

from g1_runtime.body import Body
from g1_runtime.operator import Rejected, connect
from g1_runtime.server import Server, operator_stop

STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")


def configuration(args):
    base = Path(__file__).with_name("robot.toml").read_text(encoding="utf-8")
    # The simulator's remote is a second terminal with --stop. Hardware must
    # explicitly declare a separately tested channel before it can launch.
    source = args.stop_source or "remote"
    base = f'stop_sources = ["{source}"]\n' + base
    if args.text:
        base = 'interaction = "text"\n' + base
    else:
        base += f'\n[plugins.voice]\nprovider = "voicekit"\nsocket = {json.dumps(str(args.voice_socket))}\n'
    if args.planner:
        base += (
            f"\n[planner.model]\nbase_url = {json.dumps(args.planner[0])}\n"
            f"model = {json.dumps(args.planner[1])}\ncontext_window = 32768\n"
        )
    return base


def take_permit(root):
    # Consume and sync before listening. Stop or crash needs no filesystem I/O
    # to stay locked. A missing or damaged permit is never interpreted as consent.
    permit = root / "unlocked"
    if not permit.exists() or permit.read_bytes() != b"ready\n":
        raise Rejected("首次启动、停止或异常退出后，请检查机器人并单独执行 --unlock")
    permit.unlink()
    fd = os.open(root, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


async def run_agent(root, args, operator):
    run = root / "run/omni-agent"
    run.mkdir(parents=True, exist_ok=True)
    cfg = root / "robot.toml"
    cfg.write_text(configuration(args), encoding="utf-8")
    body = Body(operator, planner=bool(args.planner))
    transport = Server(body)
    server = await asyncio.start_unix_server(transport.serve, path=run / "body.sock")
    children = []

    def withdraw():
        # A signal can arrive while acquire or the second status read is in flight.
        body.authorized = False
        if body.active:
            body.cancel("operator_exit")

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, withdraw)
    try:
        for role in ["core", "planner"] if args.planner else ["core"]:
            env = os.environ.copy()
            if role == "core":
                env.pop("LLM_API_KEY", None)
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "omni_agent",
                "--root",
                str(root),
                "run",
                role,
                "--config",
                str(cfg),
                env=env,
                start_new_session=True,
            )
            children.append(process)
        print(f"G1 {args.environment} / {body.policy} · Ctrl+C 退出语音并交还控制权", flush=True)
        if args.text:
            print(f"另开终端运行 {sys.executable} -m omni_agent --root {root} chat", flush=True)
        while body.authorized:
            if any(proc.returncode is not None for proc in children):
                body.latch_stop("agent_exit")
                break
            await body.poll()
            await asyncio.sleep(0.05)
        server.close()
        while body.active:
            await body.poll()
            await asyncio.sleep(0.05)
        if body.latch or not body.halted:
            raise Rejected("停止已锁存，请检查后在本机解锁")
    finally:
        server.close()
        transport.close()
        # Drop the operator lease before waiting for any model process to exit.
        await operator.ws.close()
        for proc in children:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()


async def main(args):
    root = STATE / "g1-agent" / args.environment
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise Rejected("语音会话目录必须为当前用户私有")
    if args.stop:
        reply = await operator_stop(root / "run/omni-agent/body.sock")
        if not (reply["latched"] and reply["persisted"] and reply["stopped"]):
            raise Rejected(f"未确认停止，请检查运控 · {reply['failures']}")
        print("语音动作已停止并锁存，运控仍在 RL")
        return
    permit = root / "unlocked"
    with (root / "session.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Rejected("已有语音会话在运行") from error
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
            op = await connect(client, args.connection, args.environment)
            if args.unlock:
                permit.write_bytes(b"ready\n")
                print("已解锁，未启动语音")
                return
            if not args.text and not args.voice_socket.is_socket():
                raise Rejected("找不到 VoiceKit 的 voice.sock，请检查服务和路径，文字联调可用 --text")
            take_permit(root)
            await run_agent(root, args, op)
            # Only a clean handover reaches this point.
            permit.write_bytes(b"ready\n")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sim", dest="environment", action="store_const", const="sim")
    mode.add_argument("--real", dest="environment", action="store_const", const="real")
    parser.add_argument("--connection", type=Path, default=STATE / "humanoid-operator/g1/connection.json")
    maintenance = parser.add_mutually_exclusive_group()
    maintenance.add_argument("--stop", action="store_true", help="独立连接本机本体，停止语音动作并锁存")
    maintenance.add_argument("--unlock", action="store_true", help="只解除本机停止锁存，须已检查机器人")
    parser.add_argument("--stop-source", choices=("estop", "remote"), help="已独立验证的硬件急停或遥控停止")
    parser.add_argument("--text", action="store_true", help="连接 omni-agent chat，不打开 VoiceKit")
    parser.add_argument("--voice-socket", type=Path, default=Path("/run/voicekit/voice.sock"))
    parser.add_argument("--planner", nargs=2, metavar=("BASE_URL", "MODEL"), help="启用慢脑，密钥取 LLM_API_KEY")
    args = parser.parse_args()
    if args.environment == "real" and not (args.stop or args.unlock or args.stop_source):
        parser.error("实机须先独立验证停止通道，并通过 --stop-source 声明")
    try:
        asyncio.run(main(args))
    except (OSError, Rejected, aiohttp.ClientError, ValueError, KeyError) as error:
        sys.exit(f"G1 Agent 已退出 · {error}")
