#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Feed the existing video gateway first-person RGB and the configured policy depth image."""
import json
import struct
import sys
from pathlib import Path

import cv2
import numpy as np
import yaml
import zmq


def render_depth(image, steps):
    """Render the normalized policy input in the same order as perception_input."""
    for op in steps["steps"]:
        if op == "normalize":
            maximum, invalid = steps[op]
            image = np.clip(np.where(np.isfinite(image) & (image > 0), image, invalid), 0, maximum) / maximum
        elif op == "crop":
            x, y, width, height = steps[op]
            image = image[y:y + height, x:x + width]
        elif op == "resize":
            image = cv2.resize(image, tuple(steps[op]), interpolation=cv2.INTER_LINEAR)
        else:
            raise ValueError(f"Unsupported preview operation {op}")
    return cv2.applyColorMap(np.rint(255 * (1 - image)).astype(np.uint8), cv2.COLORMAP_JET)


def panels(packet, camera, steps):
    if len(packet) < 4:
        return
    header_size = struct.unpack_from("<I", packet)[0]
    if not 0 < header_size <= 4096:
        return
    offset = 4 + header_size
    w, h = camera["width"], camera["height"]
    rgb_offset = offset + 4 * w * h
    if len(packet) != rgb_offset + 320 * 180 * 3:
        return
    header = json.loads(packet[4:offset])
    signature = (header["profile"], header["width"], header["height"], header["dtype"])
    if signature != (camera["profile"], w, h, "float32le"):
        return
    image = np.frombuffer(packet, "<f4", w * h, offset).reshape(h, w)
    depth = render_depth(image, steps)
    rgb = np.frombuffer(packet, np.uint8, offset=rgb_offset).reshape(180, 320, 3)
    return np.hstack((rgb[::-1, :, ::-1], cv2.resize(depth, (320, 180), interpolation=cv2.INTER_NEAREST)))


def main():
    cfg = yaml.safe_load(Path(sys.argv[1]).read_text())
    endpoint, name = sys.argv[2:4]
    binding = cfg["rl_policy"]["onnx_infer"]["policies"][name]["perception_input"]
    camera = cfg
    for part in binding["stream"].split("."):
        camera = camera[part]
    cv2.setNumThreads(1)
    with zmq.Context() as ctx, ctx.socket(zmq.SUB) as sub:
        sub.setsockopt(zmq.LINGER, 0)
        sub.setsockopt(zmq.CONFLATE, 1)
        sub.setsockopt(zmq.SUBSCRIBE, b"")
        sub.connect(endpoint)
        while True:
            frame = panels(sub.recv(), camera, binding["depth"])
            if frame is not None:
                sys.stdout.buffer.write(frame.tobytes())


if __name__ == "__main__":
    try:
        main()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
