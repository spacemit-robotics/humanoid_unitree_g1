#!/usr/bin/env bash
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
# PC simulation uses the portable SONIC decoder supplied alongside the K3 model.
set -euo pipefail
machine=$(cd "$(dirname "$0")/.." && pwd)
sdk=$(cd "$machine/../../.." && pwd)
config=$(mktemp "$machine/config/.bfm-sim-XXXXXX.yaml")
trap 'rm -f -- "$config"' EXIT
sed 's@policy/sonic/model_decoder_fp16.onnx@policy/sonic/model_decoder.onnx@' "$machine/config/g1.yaml" > "$config"
export G1_CONFIG="$config" SDK_ROOT="$sdk"
"$sdk/output/staging/bin/run_g1.sh" --sim --no-tui "$@"
