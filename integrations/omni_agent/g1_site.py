#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Stage and validate G1 user services. Never start a daemon or request motion."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request

from g1_agent import configuration
from g1_runtime.catalog import PROFILE, exclusions
from g1_runtime.operator import Rejected

HERE = PROFILE.parent
ACK_URL = "https://archive.spacemit.com/spacemit-ai/model_zoo/assets/audio/006_im_here.wav"
ACK_HASH = "87e4af61d6277fd9d5dd9301c3f189e57573072aae72ab8681d2f0010a9411ab"
FILES = ("robot.toml", "body.json", "voicekit.json")


def init(site):
    draft = site / "draft"
    draft.mkdir(exist_ok=True)
    voice = {
        "runtime": f"/run/user/{os.getuid()}/g1-voicekit",
        "users": {pwd.getpwuid(os.getuid()).pw_name: "controller"},
        "audio": {
            "sample_rate": 16000, "input_device": -1, "output_device": -1,
            "capture_channels": 1, "playback_channels": 1, "wake": "kws",
            "kws": {"model_dir": str(Path.home() / ".cache/models/kws/xiaojin-v1")},
            "wake_ack": {"file": str(site / "im_here.wav"), "gain_db": -18},
            "vad": {"model": "silero"},
            "asr": {"model": "sensevoice", "language": "zh", "threads": 2},
            "tts": {"model": "matcha_zh_en", "threads": 2},
        },
    }
    for name, content in {
        "robot.toml": (HERE / "robot.toml").read_text(),
        "body.json": '{"disabled": {}}\n',
        "voicekit.json": json.dumps(voice, ensure_ascii=False, indent=2) + "\n",
    }.items():
        if not (draft / name).exists():
            with (draft / name).open("x") as output:
                output.write(content)
    print(draft)


def wake_ack(path, prepare):
    if prepare and not path.exists():
        with urllib.request.urlopen(ACK_URL, timeout=30) as reply:
            data = reply.read(39469)
        if hashlib.sha256(data).hexdigest() != ACK_HASH:
            raise ValueError("唤醒应答音校验失败")
        with path.open("xb") as output:
            output.write(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != ACK_HASH:
        raise ValueError("唤醒应答音校验失败")


def validate(folder, daemon, source, prepare=False):
    from g1_core import build_core

    exclusions(folder / "body.json")
    voice = json.loads((folder / "voicekit.json").read_text())
    user = pwd.getpwuid(os.getuid()).pw_name
    if voice["users"] != {user: "controller"} or voice["runtime"] != f"/run/user/{os.getuid()}/g1-voicekit":
        raise ValueError("VoiceKit 须使用当前操作用户和独立的 g1-voicekit 目录")
    args = argparse.Namespace(config=folder / "robot.toml", stop_source=source, text=False, planner=None,
                              environment="sim" if prepare else "real",
                              voice_socket=Path(voice["runtime"]) / "voice.sock")
    content = configuration(args)
    site = tomllib.loads(content)
    judge = site.get("plugins", {}).get("judge")
    if judge:
        from spacemit_intent.models import ensure_model, verify_model

        directory = Path(judge["model_dir"])
        if not directory.is_absolute() or directory.name != judge["model_id"]:
            raise ValueError("Intent 模型目录须为以版本名结尾的绝对路径")
        if prepare:
            ensure_model(judge["model_id"], root=directory.parent)
        verify_model(judge["model_id"], directory)
    with tempfile.TemporaryDirectory() as temporary:
        cfg = Path(temporary) / "robot.toml"
        cfg.write_text(content)
        build_core(Path(temporary))
        subprocess.run([sys.executable, "-m", "omni_agent", "--root", temporary, "check", "--config", cfg], check=True)
    ack = voice["audio"].get("wake_ack")
    if ack:
        if Path(ack["file"]) != folder.parent / "im_here.wav":
            raise ValueError("唤醒应答音必须来自当前配置目录")
        wake_ack(Path(ack["file"]), prepare)
    subprocess.run([daemon, "--config", folder / "voicekit.json", "--check"], check=True)
    if prepare:
        subprocess.run([daemon, "--config", folder / "voicekit.json", "--prepare-audio"], check=True)


def units(site, daemon, source, usb_audio=None):
    current = site / "current"
    python = sys.executable
    for path in (site, daemon, HERE, python):
        if not Path(path).is_absolute() or not re.fullmatch(r"[/a-zA-Z0-9._+-]+", str(path)):
            raise ValueError(f"systemd 服务需要无空格的绝对路径 {path}")
    common = """[Service]
Type=simple
UMask=0077
NoNewPrivileges=true
Restart=on-failure
RestartSec=5
KillMode=mixed
TimeoutStopSec=16
Environment=PYTHONDONTWRITEBYTECODE=1
"""
    voice = f"""[Unit]
Description=G1 VoiceKit
PartOf=g1-agent.service
{common}ExecStart={daemon} --config {current}/voicekit.json
"""
    agent = f"""[Unit]
Description=G1 conversation (motion requires local handover)
Wants=g1-agent-voice.service
After=g1-agent-voice.service
{common}EnvironmentFile=-{site}/secrets.env
ExecStart={python} {HERE}/g1_agent.py --real --listen --stop-source {source} \\
    --config {current}/robot.toml --body {current}/body.json --voice-socket %t/g1-voicekit/voice.sock
[Install]
WantedBy=default.target
"""
    rendered = {"g1-agent-voice.service": voice, "g1-agent.service": agent}
    if usb_audio:
        device, index = usb_audio
        if not re.fullmatch(r"usb-[a-zA-Z0-9._+-]+", device) or not re.fullmatch(r"0|[1-9][0-9]*", index):
            raise ValueError("请提供 /dev/snd/by-id 下的 USB 设备文件名和 ALSA 卡号")
        guard = f"{python} -I {HERE}/g1_runtime/audio_guard.py /dev/snd/by-id/{device} /dev/snd/controlC{index}"
        rendered["g1-usb-audio.conf"] = f"""[Unit]
StartLimitIntervalSec=0
[Service]
ExecStart=
ExecStart={guard} {daemon} --config {current}/voicekit.json
"""
    return rendered


def activate(site, release):
    def link(name, target):
        with tempfile.TemporaryDirectory(dir=site) as tmp:
            new = Path(tmp) / name
            new.symlink_to(target)
            new.replace(site / name)

    if (site / "current").is_symlink():
        link("previous", (site / "current").resolve(strict=True))
    link("current", release)


def install(site, daemon, source, usb_audio=None):
    # Unit paths are stable. Only the versioned config directory changes on rollback.
    rendered = units(site, daemon, source, usb_audio)
    for name, text in rendered.items():
        if (site / name).exists() and (site / name).read_text() != text:
            raise ValueError(f"已有不同服务定义，请先核对 {name}")
    with tempfile.TemporaryDirectory(dir=site) as tmp:
        for name in FILES:
            shutil.copyfile(site / "draft" / name, Path(tmp) / name)
        validate(Path(tmp), daemon, source)
        release = site / ("release-" + Path(tmp).name)
        Path(tmp).rename(release)
    for name, text in rendered.items():
        if not (site / name).exists():
            with (site / name).open("x") as unit:
                unit.write(text)
    activate(site, release)
    if usb_audio:
        print(f"已生成 {site}/g1-usb-audio.conf，请按说明链接到 g1-agent-voice.service.d/")
    print(f"已生成 {site}/g1-agent.service 和 g1-agent-voice.service，未启用或重启服务")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "prepare", "check", "install", "rollback"))
    parser.add_argument("--site", type=Path, default=Path.home() / ".config/g1-agent")
    parser.add_argument("--voicekitd", type=Path)
    parser.add_argument("--stop-source", choices=("estop", "remote"))
    parser.add_argument("--usb-audio", nargs=2, metavar=("BY_ID", "CARD"),
                        help="install 时另生成用于 USB 声卡热插拔的用户服务配置")
    args = parser.parse_args()
    if args.usb_audio and args.action != "install":
        parser.error("--usb-audio 仅用于 install")
    site = args.site.absolute()
    site.mkdir(parents=True, exist_ok=True)
    if site.is_symlink() or site.stat().st_uid != os.getuid() or site.stat().st_mode & 0o077:
        raise ValueError("请使用当前用户的私有配置目录")
    if args.action == "init":
        return init(site)
    daemon = args.voicekitd or shutil.which("voicekitd")
    if not daemon:
        parser.error("请指定已构建的设备版 --voicekitd")
    if args.action in ("check", "prepare"):
        return validate(site / "draft", daemon, args.stop_source, args.action == "prepare")
    if not args.stop_source:
        parser.error("请先验证独立停止通道，再指定 --stop-source")
    if args.action == "install":
        return install(site, daemon, args.stop_source, args.usb_audio)
    previous = (site / "previous").resolve(strict=True)
    if previous.parent != site or not previous.name.startswith("release-"):
        raise ValueError("回退目标不在本机发布目录中")
    validate(previous, daemon, args.stop_source)
    activate(site, previous)
    print(f"已切换配置至 {previous}，未重启服务")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, KeyError, Rejected, OSError, ImportError, subprocess.CalledProcessError) as error:
        sys.exit(f"G1 配置失败 · {error}")
