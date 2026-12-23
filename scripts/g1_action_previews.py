#!/usr/bin/env python3
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Build the G1 preview manifest and its deduplicated MP4 files for version control."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

KEY = re.compile(r"[A-Za-z0-9_-]+[.][A-Za-z0-9_-]+")
HASH = re.compile(r"[0-9a-f]{64}")
LIMIT = 8 * 1024 * 1024


def validate(manifest):
    """Accept only known metadata and content-addressed file names."""
    if manifest.get("version") != 1 or manifest.get("robot") != "g1" or not manifest.get("actions"):
        raise ValueError("Expected a non-empty G1 preview manifest v1")
    clips = {}
    for key, item in manifest["actions"].items():
        digest, size = item["sha256"], item["bytes"]
        if (not KEY.fullmatch(key) or not HASH.fullmatch(digest) or type(size) is not int
                or not 0 < size <= LIMIT or item["source"] not in ("reference", "trace", "simulation")
                or clips.setdefault(digest, size) != size):
            raise ValueError(f"Invalid preview: {key}")
    return clips


def read_clip(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= LIMIT:
        raise ValueError(f"Invalid clip: {path}")
    return path.read_bytes()


def build(source, output, base):
    """Create a complete directory, optionally reusing unchanged entries from an existing manifest."""
    actions = {}
    if base:
        previous = json.loads(base.read_bytes())
        validate(previous)
        actions.update(previous["actions"])
    movies = {}
    seen = {}
    inputs = sorted(source.glob("*.json"))
    if not inputs:
        raise ValueError(f"No action metadata found in {source}")
    for path in inputs:
        info = json.loads(path.read_text(encoding="utf-8"))
        name = info.get("clip", path.stem)
        if not KEY.fullmatch(name):
            raise ValueError(f"Invalid video name: {name}")
        if name not in seen:
            movie = source / (name + ".mp4")
            data = read_clip(movie)
            streams = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(movie)]))["streams"]
            stream, = streams
            if (stream["codec_name"] != "h264" or stream["width"] != 360 or stream["height"] != 360
                    or stream["pix_fmt"] != "yuv420p" or stream["avg_frame_rate"] != "20/1"):
                raise ValueError(f"Expected 360x360 H.264 yuv420p at 20 fps: {movie}")
            digest = hashlib.sha256(data).hexdigest()
            seen[name] = {"sha256": digest, "bytes": len(data)}
            movies[digest] = data
        actions[path.stem] = dict(seen[name], source=info.get("source", "simulation"))
    manifest = {"version": 1, "robot": "g1", "actions": actions}
    clips = validate(manifest)
    data = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()
    if len(data) > 256 * 1024:
        raise ValueError("Manifest too large")
    for digest, size in clips.items():
        if digest not in movies:
            movie = read_clip(base.parent / "clips" / (digest + ".mp4"))
            if len(movie) != size or hashlib.sha256(movie).hexdigest() != digest:
                raise ValueError(f"Corrupt preview: {digest}")
            movies[digest] = movie
    output.mkdir(parents=True, exist_ok=False)
    (output / "clips").mkdir()
    for digest, movie in movies.items():
        (output / "clips" / (digest + ".mp4")).write_bytes(movie)
    (output / "manifest.json").write_bytes(data)
    print(f"{len(actions)} actions, {len(movies)} clips in {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Directory of rendered action metadata and videos")
    parser.add_argument("output", type=Path, help="New directory for the complete set of resources")
    parser.add_argument("--base", type=Path, help="Keep unchanged actions from this manifest.json")
    args = parser.parse_args()
    build(args.source, args.output, args.base)
