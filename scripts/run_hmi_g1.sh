#!/bin/bash
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
set -eu
if [[ -z "${SDK_ROOT:-}" ]]; then
    SDK_ROOT=$(dirname "$(readlink -f "$0")")
    while [[ "$SDK_ROOT" != / && ! -f "$SDK_ROOT/build/envsetup.sh" ]]; do
        SDK_ROOT=$(dirname "$SDK_ROOT")
    done
fi
export SDK_ROOT
BIN="$SDK_ROOT/output/staging/bin"
CONFIG="${G1_CONFIG:-$SDK_ROOT/application/native/humanoid_unitree_g1/config/g1.yaml}"

# run_g1.sh manages its own gateway. For a split simulation, keep it with the PC HMI.
if [[ "${G1_CAMERA_MANAGED:-}" == yes || " $* " != *" --sim "* || " $* " == *" --terminal-only "* ||
      ! -x "$BIN/run_camera_gateway.py" ]] ||
   { [[ ! -x "$BIN/mediamtx" ]] && ! command -v mediamtx >/dev/null; }; then
    exec "$BIN/hmi_runtime" "$CONFIG" "$@"
fi

PATH="$BIN:$PATH" setsid /usr/bin/python3 "$BIN/run_camera_gateway.py" "$CONFIG" sim </dev/null &
CAMERA_PID=$!
trap 'kill -TERM -- "-$CAMERA_PID" 2>/dev/null || true; wait "$CAMERA_PID" 2>/dev/null || true' EXIT
"$BIN/hmi_runtime" "$CONFIG" "$@" &
HMI_PID=$!
trap 'kill -TERM "$HMI_PID" 2>/dev/null || true' TERM INT HUP
wait "$HMI_PID"
