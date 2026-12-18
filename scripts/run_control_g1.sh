#!/bin/bash
: "${SDK_ROOT:=$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)}"
CONFIG="${G1_CONFIG:-$SDK_ROOT/application/native/humanoid_unitree_g1/config/g1.yaml}"
if [[ -n "${G1_BFM_ZERO_K3:-}" ]]; then
    # The dual INT8 kernel uses the inference caller and one OpenMP worker.
    [[ "$CONFIG" -ef "$G1_BFM_ZERO_K3/g1.yaml" ]] || exit 1
    export LD_LIBRARY_PATH="$G1_BFM_ZERO_K3${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export OMP_NUM_THREADS=2 OMP_DYNAMIC=false OMP_WAIT_POLICY=PASSIVE
    export GOMP_CPU_AFFINITY="7 4" GOMP_SPINCOUNT=4000
fi
exec "$SDK_ROOT/output/staging/bin/control_runtime" "$CONFIG"
