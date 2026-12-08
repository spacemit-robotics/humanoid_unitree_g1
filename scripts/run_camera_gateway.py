#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Start the local WebRTC endpoint; encoders run only while the path has a reader."""
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

import yaml


def video_path(reader, size, hz, stream):
    command = (f"{shlex.join(['/usr/bin/python3', '-u', *reader])} | "
               f"ffmpeg -hide_banner -loglevel error -f rawvideo -pixel_format bgr24 -video_size {size} "
               f"-framerate {hz} -i pipe:0 -an -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p "
               f"-threads 2 -b:v 1500k -g {max(1, hz//2)} -bf 0 -f rtsp -rtsp_transport tcp "
               f"rtsp://127.0.0.1:18554/{stream}")
    return {"runOnDemand": "sh -c " + shlex.quote(command), "runOnDemandCloseAfter": "1s"}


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
    bin_dir = Path(os.environ["SDK_ROOT"]) / "output/staging/bin"
    heights = preview.get("height_policies", [])
    policies = cfg.get("rl_policy", {}).get("onnx_infer", {}).get("policies", {})
    local_rtsp = simulated or any("real" in policies[p].get("enabled_in", ["real", "sim"]) for p in heights)
    media = {"logLevel": "warn", "rtsp": local_rtsp, "rtspTransports": ["tcp"],
             "rtspAddress": "127.0.0.1:18554", "rtmp": False, "srt": False, "hls": False,
             "webrtcAddress": f"127.0.0.1:{preview['port']}", "webrtcLocalUDPAddress": ":8189",
             "webrtcLocalTCPAddress": ":8189",
             "webrtcAllowOrigins": [], "authInternalUsers": [
                 {"user": "any", "ips": ["127.0.0.1"], "permissions": [
                     {"action": "read", "path": "preview"}, {"action": "publish", "path": "preview"}]}]}
    paths = {}
    if preview.get("policy") and simulated:
        endpoint = cfg["simulation"]["mujoco"]["preview_endpoint"]
        paths["preview"] = video_path([str(bin_dir / "sim_rgbd_frames.py"), endpoint], "640x180", 30, "preview")
    elif preview.get("policy"):
        paths["preview"] = {"source": preview["real_rtsp"], "sourceOnDemand": True, "rtspTransport": "tcp",
                            "sourceOnDemandCloseAfter": "1s"}
    for i, policy in enumerate(heights):
        if args.mode not in policies[policy].get("enabled_in", ["sim", "real"]):
            continue
        binding = policies[policy]["perception_input"]["stream"]
        prefix, grid = binding.split(".", 1)
        if prefix != "perception" or cfg[prefix][grid]["type"] != "height_map":
            raise ValueError(f"{policy} does not consume a height map")
        stream = f"height{i}"
        paths[stream] = video_path([str(bin_dir / "height_map_preview.py"), str(args.config.resolve()), grid,
                                    args.mode], "480x288", 10, stream)
        media["authInternalUsers"][0]["permissions"].extend(
            {"action": action, "path": stream} for action in ("read", "publish"))
    media["paths"] = paths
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
