#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Start the local WebRTC endpoint; encoders run only while the path has a reader."""
import argparse
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile

import yaml


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("mode", choices=["sim", "real"])
    args = parser.parse_args()
    cfg = yaml.safe_load(args.config.read_text())
    preview = cfg.get("operator_service", {}).get("camera_preview")
    if not preview:
        return
    simulated = args.mode == "sim"
    # Only our local encoder uses this ingest port. Other camera gateways may already own 18554.
    if simulated:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            rtsp_address = f"127.0.0.1:{probe.getsockname()[1]}"
    ice_address = f":{int(preview.get('ice_port', 8189))}"
    media = {"logLevel": "info", "rtsp": simulated, "rtspTransports": ["tcp"],
             "rtmp": False, "srt": False, "hls": False,
             "webrtcAddress": f"127.0.0.1:{preview['port']}", "webrtcLocalUDPAddress": ice_address,
             "webrtcLocalTCPAddress": ice_address,
             "webrtcAllowOrigins": [], "authInternalUsers": [
                 {"user": "any", "ips": ["127.0.0.1"], "permissions": []}]}
    if simulated:
        media["rtspAddress"] = rtsp_address
    media["paths"] = {}
    sources = preview.get("sources", [preview])
    for source in sources:
        if not simulated and not source.get("real_rtsp"):
            continue
        name = "preview_" + source["policy"] if "sources" in preview else "preview"
        media["authInternalUsers"][0]["permissions"].extend(
            {"action": action, "path": name} for action in ("read", "publish"))
        if simulated:
            reader = Path(os.environ["SDK_ROOT"]) / "output/staging/bin/sim_rgbd_frames.py"
            endpoint = source.get("sim_preview") or cfg["simulation"]["mujoco"]["preview_endpoint"]
            reader_args = ["/usr/bin/python3", "-u", str(reader), endpoint]
            if "preview_input" in source:
                reader_args = ["/usr/bin/python3", "-u", str(reader.with_name("g1_policy_preview.py")),
                               str(args.config), endpoint, source["preview_input"]]
            command = (f"{shlex.join(reader_args)} | "
                       "ffmpeg -hide_banner -loglevel error -f rawvideo -pixel_format bgr24 "
                       "-video_size 640x180 -framerate 30 -i pipe:0 -an -c:v libx264 "
                       "-preset ultrafast -tune zerolatency -pix_fmt yuv420p -threads 2 "
                       f"-b:v 1500k -g 15 -bf 0 -f rtsp -rtsp_transport tcp rtsp://{rtsp_address}/{name}")
            path = {"runOnDemand": "sh -c " + shlex.quote(command), "runOnDemandCloseAfter": "1s"}
        else:
            path = {"source": source["real_rtsp"], "sourceOnDemand": True, "rtspTransport": "tcp",
                    "sourceOnDemandCloseAfter": "1s"}
        media["paths"][name] = path
    if not media["paths"]:
        return
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yml") as conf:
        yaml.safe_dump(media, conf)
        conf.flush()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MTX_", "RTSP_"))}
        subprocess.run(["mediamtx", conf.name], check=True, env=env)


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError as exc:
        sys.exit(f"Camera gateway unavailable: {exc}")
