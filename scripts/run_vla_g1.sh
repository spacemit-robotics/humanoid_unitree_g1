#!/bin/bash
# Start the brain process: vla_runtime with the G1 configuration.
: "${SDK_ROOT:=$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)}"
CONFIG="${G1_CONFIG:-$SDK_ROOT/application/native/humanoid_unitree_g1/config/g1.yaml}"
exec "$SDK_ROOT/output/staging/bin/vla_runtime" "$CONFIG" "$@"
