#!/bin/bash
: "${SDK_ROOT:=$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)}"
CONFIG="${G1_CONFIG:-$SDK_ROOT/application/native/humanoid_unitree_g1/config/g1.yaml}"
if [[ $(uname -m) == riscv64 ]] && grep -Fq "policy/bfm_zero/k3/actor_int8.onnx" "$CONFIG"; then
    # Policies switch in this process after startup. Set libgomp defaults before
    # the first parallel region, including when SONIC runs before RowDot.
    # These defaults affect all OpenMP users in control_runtime, not ORT's own pool.
    export OMP_NUM_THREADS=2 OMP_DYNAMIC=false OMP_WAIT_POLICY=PASSIVE
    export GOMP_CPU_AFFINITY="7 4" GOMP_SPINCOUNT=4000
fi
exec "$SDK_ROOT/output/staging/bin/control_runtime" "$CONFIG"
