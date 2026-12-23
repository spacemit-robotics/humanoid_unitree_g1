#!/bin/bash
# Start the brain process: vla_runtime with the G1 configuration.
: "${SDK_ROOT:=$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)}"
CONFIG="${G1_CONFIG:-$SDK_ROOT/application/native/humanoid_unitree_g1/config/g1.yaml}"
if [[ $(uname -m) == riscv64 ]]; then
    # GR00T's calibrated GGUF pair requires the SpacemiT region backend.
    export GGML_SPACEMIT_BACKEND="${GGML_SPACEMIT_BACKEND:-1}"
fi
exec "$SDK_ROOT/output/staging/bin/vla_runtime" "$CONFIG" "$@"
