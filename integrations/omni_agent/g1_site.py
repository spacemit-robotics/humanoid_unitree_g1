#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Stage and validate G1 user services, and optionally enable them. Never request motion."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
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


QWEN = {
    "model": "qwen3-asr", "endpoint": "http://127.0.0.1:8063/v1/chat/completions",
    "server_model": "qwen3-asr", "timeout": 12,
}
ASR_DROP_IN = "g1-qwen3-asr.conf"
LOCAL_ASR = """[Unit]
Wants=g1-agent-asr.service
After=g1-agent-asr.service

[Service]
Environment=NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
UnsetEnvironment=LLM_API_KEY
"""
# VoiceKit replaces (rather than extends) built-in aliases when this field is present.
ALIASES = ("小金小金 小建小建 小静小建 小静小静 小晶小晶 小鲸小鲸 小井小井 小新小新 小鑫小鑫 小近小近 "
           "小劲小劲 小丁小丁 小姐小姐 想金小金 响金响金 向金向金 小心小心 嗯 Tentu Bien 小晋小晋").split()


def init(site, *, deepseek=False, qwen3=False):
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
            "asr": QWEN, "wake_aliases": ALIASES,
            "tts": {"model": "matcha_zh_en", "threads": 2},
        },
    }
    robot = draft / "robot.toml"
    content = (robot if robot.exists() else HERE / "robot.toml").read_text()
    if deepseek:
        profile = (HERE / "deepseek.toml").read_text()
        model = tomllib.loads(content).get("planner", {}).get("model")
        if model is None:
            content += "\n" + profile
            tomllib.loads(content)
        elif model != tomllib.loads(profile)["planner"]["model"]:
            raise ValueError("已有其他慢脑配置，请先核对 draft/robot.toml")
    audio = draft / "voicekit.json"
    if audio.exists() and qwen3:
        voice = json.loads(audio.read_text())
        settings = voice["audio"]
        settings["asr"] = QWEN
        if settings.get("kws", {}).get("keyword", "小进小进") == "小进小进":
            aliases = settings.setdefault("wake_aliases", ALIASES.copy())
            if "小晋小晋" not in aliases:
                aliases.append("小晋小晋")
    # Explicit upgrades change only the requested parts of the draft, never current.
    for path, data, update in (
        (robot, content, deepseek),
        (draft / "body.json", '{"disabled": {}}\n', False),
        (audio, json.dumps(voice, ensure_ascii=False, indent=2) + "\n", qwen3),
    ):
        if not path.exists() or (update and path.read_text() != data):
            with tempfile.TemporaryDirectory(dir=draft) as tmp:
                candidate = Path(tmp) / path.name
                candidate.write_text(data)
                candidate.replace(path)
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


def local_qwen(folder):
    asr = json.loads((folder / "voicekit.json").read_text())["audio"]["asr"]
    # VoiceKit resolves an omitted endpoint from the native Qwen3-ASR preset.
    return asr.get("model") == QWEN["model"] and asr.get("endpoint", QWEN["endpoint"]) == QWEN["endpoint"]


def check_planner(folder, site):
    """Check local service credentials without passing the real key to the config checker."""
    from omni_agent.config import read_env

    model = site.get("planner", {}).get("model")
    if not model:
        return os.environ.copy()
    path, key = folder.parent / "secrets.env", model.get("api_key_env", "LLM_API_KEY")
    # Other services may need no key, or take it from the environment unless the file has one.
    optional = model.get("base_url") != "https://api.deepseek.com"
    if not path.exists():
        if optional:
            return os.environ.copy()
        raise FileNotFoundError(f"缺少 {path}，请先执行 g1-agent secret")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("secrets.env 必须是当前用户的私有普通文件（0600）")
    secrets = read_env(path)
    if optional and key not in secrets and os.environ.get(key):
        return os.environ.copy()
    if not secrets.get(key):  # an empty one would replace the key of the environment
        raise ValueError(f"请在 secrets.env 设置 {key}，执行 g1-agent secret")
    return {**os.environ, key: "checked-locally"}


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
    env = check_planner(folder, site)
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
        result = subprocess.run([sys.executable, "-m", "omni_agent", "--root", temporary, "check", "--config", cfg],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if result.returncode:
            raise ValueError(f"配置检查没有通过：{result.stdout.strip()}")
    ack = voice["audio"].get("wake_ack")
    if ack:
        if Path(ack["file"]) != folder.parent / "im_here.wav":
            raise ValueError("唤醒应答音必须来自当前配置目录")
        wake_ack(Path(ack["file"]), prepare)
    subprocess.run([daemon, "--config", folder / "voicekit.json", "--check"], check=True)
    if local_qwen(folder):
        launcher = Path(daemon).with_name("spacemit-asr-qwen3")
        subprocess.run([launcher, "--backend", "gguf", "--a100-cores", "4,5",
                        "--prepare" if prepare else "--check"], check=True)
    if prepare:
        subprocess.run([daemon, "--config", folder / "voicekit.json", "--prepare-audio"], check=True)


def units(site, daemon, source, usb_audio=None, *, qwen3=False):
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
    # VoiceKit and the local ASR stay resident: stopping the control session to run
    # a navigation session must not interrupt the voice front end.
    voice = f"""[Unit]
Description=G1 VoiceKit
{common}ExecStart={daemon} --config {current}/voicekit.json
"""
    connection = site / "connection.json"
    connect = f" --connection {connection}" if connection.is_file() else ""
    agent = f"""[Unit]
Description=G1 conversation (motion requires local handover)
Wants=g1-agent-voice.service
After=g1-agent-voice.service
{common}EnvironmentFile=-{site}/secrets.env
ExecStart={python} {HERE}/g1_agent.py --real --listen --stop-source {source} \\
    --config {current}/robot.toml --body {current}/body.json --voice-socket %t/g1-voicekit/voice.sock{connect}
[Install]
WantedBy=default.target
"""
    rendered = {"g1-agent-voice.service": voice, "g1-agent.service": agent}
    if qwen3:
        launcher = Path(daemon).with_name("spacemit-asr-qwen3")
        rendered["g1-agent-asr.service"] = f"""[Unit]
Description=G1 local Qwen3-ASR 0.6B
ConditionPathExists={current}/qwen3-asr.json
StartLimitIntervalSec=90
StartLimitBurst=4

[Service]
Type=notify
ExecStart={launcher} --config {current}/qwen3-asr.json
Environment=NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
UnsetEnvironment=LLM_API_KEY
NoNewPrivileges=true
UMask=0077
KillMode=mixed
Restart=on-failure
RestartSec=4
TimeoutStartSec=100
TimeoutStopSec=15
"""
    if usb_audio:
        device, index = usb_audio
        if not re.fullmatch(r"usb-[a-zA-Z0-9._+:=@#-]+", device) or not re.fullmatch(r"0|[1-9][0-9]*", index):
            raise ValueError("请提供 /dev/snd/by-id 下的 USB 设备文件名和 ALSA 卡号")
        guard = f"{python} -I {HERE}/g1_runtime/audio_guard.py /dev/snd/by-id/{device} /dev/snd/controlC{index}"
        rendered["g1-usb-audio.conf"] = f"""[Unit]
StartLimitIntervalSec=0
[Service]
ExecStart=
ExecStart={guard} {daemon} --config {current}/voicekit.json
"""
    return rendered


def link(site, name, target):
    with tempfile.TemporaryDirectory(dir=site) as tmp:
        new = Path(tmp) / name
        new.symlink_to(target)
        new.replace(site / name)


def activate(site, release):
    if (site / "current").is_symlink():
        link(site, "previous", (site / "current").resolve(strict=True))
    link(site, "current", release)


def install(site, daemon, source, usb_audio=None, *, previous=None, refresh=False):
    # Keep the systemd link stable. Its dependencies and environment follow current.
    drop_in = site / ASR_DROP_IN
    target = Path("current") / ASR_DROP_IN
    if drop_in.is_symlink():
        if drop_in.readlink() != target:
            raise ValueError(f"已有不同服务链接，请先核对 {drop_in}")
    elif drop_in.exists() and (not drop_in.is_file() or drop_in.read_text() != LOCAL_ASR):
        raise ValueError(f"已有不同服务定义，请先核对 {drop_in}")

    with tempfile.TemporaryDirectory(dir=site) as tmp:
        stage = Path(tmp)
        for name in FILES:
            shutil.copyfile((previous or site / "draft") / name, stage / name)
        qwen3 = local_qwen(stage)
        rendered = units(site, daemon, source, usb_audio, qwen3=qwen3)
        for name, text in rendered.items():
            existing = site / name
            if existing.is_symlink():
                raise ValueError(f"服务定义不应为链接，请先核对 {name}")
            if existing.exists() and existing.read_text() != text and not refresh:
                raise ValueError(f"已有不同服务定义，请先核对 {name}")
        (stage / ASR_DROP_IN).write_text(LOCAL_ASR if qwen3 else "[Service]\nUnsetEnvironment=LLM_API_KEY\n")
        if qwen3:
            profile = dict(model="qwen3-asr", backend="gguf", a100_cores=[4, 5], threads=2)
            (stage / "qwen3-asr.json").write_text(json.dumps(profile) + "\n")
        validate(stage, daemon, source)
        # Reuse a matching release. Upgrade legacy snapshots in a copy, never in place.
        if previous and (previous / "qwen3-asr.json").exists() == qwen3 and all(
            (previous / f.name).is_file() and (previous / f.name).read_bytes() == f.read_bytes()
            for f in stage.iterdir()
        ):
            release = previous
        else:
            release = site / ("release-" + stage.name)
            stage.rename(release)
    updated = []
    for name, text in rendered.items():
        unit_path = site / name
        if not unit_path.exists():
            with unit_path.open("x") as unit:
                unit.write(text)
        elif refresh and unit_path.read_text() != text:
            with tempfile.TemporaryDirectory(dir=site) as tmp:
                candidate = Path(tmp) / name
                candidate.write_text(text)
                candidate.replace(unit_path)
            updated.append(name)
    if not drop_in.is_symlink():
        link(site, ASR_DROP_IN, target)
    activate(site, release)
    if updated:
        print("已更新服务定义：" + " ".join(updated) + "，请重新加载用户服务定义")
    if qwen3:
        print(f"已生成 {site}/g1-agent-asr.service 和 g1-qwen3-asr.conf，请按说明链接并加载")
    if usb_audio:
        print(f"已生成 {site}/g1-usb-audio.conf，请按说明链接到 g1-agent-voice.service.d/")
    print(f"已切换配置至 {release}，请重新加载用户服务定义（systemctl --user daemon-reload），未启用或重启服务")


UNITS = ("g1-agent.service", "g1-agent-voice.service", "g1-agent-asr.service")


def link_unit(directory, name, target):
    """Link one file into a systemd directory without replacing a different one."""
    path = directory / name
    directory.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        if path.readlink() != target:
            raise ValueError(f"已有不同链接，请先核对 {path}")
        return False
    if path.exists():
        raise ValueError(f"已有同名文件，请先核对 {path}")
    path.symlink_to(target)
    return True


def user_units():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"


def enable(site, *, units_dir=None, run=subprocess.run, restart=True):
    """Link installed units and drop-ins, then reload, enable and restart the voice service."""
    units_dir = Path(units_dir or user_units())
    current = site / "current"
    if not current.is_dir():
        raise ValueError("站点尚未安装配置，请先执行 site install")
    installed = [name for name in UNITS if (site / name).is_file()]
    if "g1-agent.service" not in installed:
        raise ValueError("站点缺少 g1-agent.service，请先执行 site install")
    for name in installed:
        link_unit(units_dir, name, site / name)
    voice = units_dir / "g1-agent-voice.service.d"
    if (site / ASR_DROP_IN).is_symlink():
        link_unit(voice, "70-" + ASR_DROP_IN, site / ASR_DROP_IN)
    usb = site / "g1-usb-audio.conf"
    if usb.is_file() or usb.is_symlink():
        link_unit(voice, "60-usb-audio.conf", usb)
    run(["systemctl", "--user", "daemon-reload"], check=True)
    run(["systemctl", "--user", "enable", "g1-agent.service"], check=True)
    if restart:
        services, asr = ["g1-agent.service", "g1-agent-voice.service"], "g1-agent-asr.service"
        unused = asr in installed and not local_qwen(current)
        if asr in installed and not unused:
            services.append(asr)
        run(["systemctl", "--user", "restart", *services], check=True)
        if unused:
            # Nothing else ends it, and it keeps the model in memory.
            run(["systemctl", "--user", "stop", asr], check=True)
        print("已链接并启用用户服务，已重启 " + " ".join(services))
    else:
        print("已链接并启用用户服务，未重启服务")
    print("查看状态：systemctl --user status " + " ".join(installed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "prepare", "check", "install", "enable", "rollback"))
    parser.add_argument("--site", type=Path,
                        default=os.environ.get("G1_AGENT_SITE") or Path.home() / ".config/g1-agent")
    parser.add_argument("--voicekitd", type=Path)
    parser.add_argument("--no-restart", action="store_true", help="enable 时只链接并加载，不重启服务")
    parser.add_argument("--refresh-units", action="store_true",
                        help="install/rollback 时用当前模板覆盖站点里已有的服务定义")
    parser.add_argument("--deepseek", action="store_true", help="init 时为草稿启用 DeepSeek 慢脑")
    parser.add_argument("--qwen3", action="store_true", help="init 时将已有草稿迁移至本机 Qwen3-ASR")
    parser.add_argument("--stop-source", choices=("estop", "remote"))
    parser.add_argument("--usb-audio", nargs=2, metavar=("BY_ID", "CARD"),
                        help="install 时另生成用于 USB 声卡热插拔的用户服务配置")
    args = parser.parse_args()
    if (args.deepseek or args.qwen3) and args.action != "init":
        parser.error("--deepseek 和 --qwen3 仅用于 init")
    if args.usb_audio and args.action != "install":
        parser.error("--usb-audio 仅用于 install")
    if args.no_restart and args.action != "enable":
        parser.error("--no-restart 仅用于 enable")
    if args.refresh_units and args.action not in ("install", "rollback"):
        parser.error("--refresh-units 仅用于 install 和 rollback")
    site = args.site.absolute()
    site.mkdir(parents=True, exist_ok=True)
    if site.is_symlink() or site.stat().st_uid != os.getuid() or site.stat().st_mode & 0o077:
        raise ValueError("请使用当前用户的私有配置目录")
    if args.action == "init":
        return init(site, deepseek=args.deepseek, qwen3=args.qwen3)
    if args.action == "enable":
        return enable(site, restart=not args.no_restart)
    daemon = args.voicekitd or shutil.which("voicekitd")
    if not daemon:
        parser.error("请指定已构建的设备版 --voicekitd")
    if args.action in ("check", "prepare"):
        return validate(site / "draft", daemon, args.stop_source, args.action == "prepare")
    if not args.stop_source:
        parser.error("请先验证独立停止通道，再指定 --stop-source")
    if args.action == "install":
        return install(site, daemon, args.stop_source, args.usb_audio, refresh=args.refresh_units)
    previous = (site / "previous").resolve(strict=True)
    if previous.parent != site or not previous.name.startswith("release-"):
        raise ValueError("回退目标不在本机发布目录中")
    install(site, daemon, args.stop_source, previous=previous, refresh=args.refresh_units)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, KeyError, Rejected, OSError, ImportError, subprocess.CalledProcessError) as error:
        sys.exit(f"G1 配置失败 · {error}")
