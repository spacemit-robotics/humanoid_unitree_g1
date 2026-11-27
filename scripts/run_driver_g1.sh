#!/bin/bash
# Select the standard driver backend without duplicating the machine configuration.
set -euo pipefail
: "${SDK_ROOT:=$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)}"
CONFIG="${G1_CONFIG:-$SDK_ROOT/application/native/humanoid_unitree_g1/config/g1.yaml}"
DRIVER="$SDK_ROOT/output/staging/bin/driver_runtime"
BACKEND_OVERRIDE=""
DRIVER_ARGS=()
SCENE=""
for ARG in "$@"; do
    case "$ARG" in
        --stairs|--office|--dex3|--kitchen|--parkour)
            [[ -z "$SCENE" ]] || { echo "Specify only one simulation scene" >&2; exit 1; }
            case "$ARG" in
                --office) SCENE=scene_office.xml ;;
                --parkour) SCENE=scene_parkour.xml ;;
                --stairs) SCENE=scene_hiking_stairs.xml ;;
                --dex3) SCENE=scene_dex3.xml ;;
                --kitchen) SCENE=scene_kitchen.xml ;;
            esac
            continue ;;
    esac
    if [[ -n "$BACKEND_OVERRIDE" ]]; then
        echo "Specify only one of --sim or --real" >&2
        exit 1
    fi
    case "$ARG" in
        --sim) BACKEND_OVERRIDE=mujoco ;;
        --real) BACKEND_OVERRIDE=whole_body ;;
        --help|-h)
            echo "Usage: run_driver_g1.sh [--sim|--real] [--stairs|--office|--dex3|--kitchen|--parkour]"
            exit 0 ;;
        *) echo "Unknown option: $ARG" >&2; exit 1 ;;
    esac
done
if [[ ! -x "$DRIVER" || ! -f "$CONFIG" ]]; then
    echo "[run_driver_g1] Missing driver_runtime or machine configuration." >&2
    exit 1
fi
BACKEND=$(awk '
    /^driver:[[:space:]]*($|#)/ { in_driver = 1; next }
    in_driver && /^[^[:space:]#]/ { exit }
    in_driver && $1 == "backend:" { gsub(/[" ]/, "", $2); print $2; exit }
' "$CONFIG")
BACKEND="${BACKEND_OVERRIDE:-$BACKEND}"
if [[ "$BACKEND" == mujoco && -n "${G1_SIM_RESTART_SCENE:-}" ]]; then
    SCENE="$G1_SIM_RESTART_SCENE"
    [[ "$SCENE" == *.xml && "$SCENE" != */* ]] || { echo "Invalid restart scene." >&2; exit 1; }
fi
if [[ -n "$BACKEND_OVERRIDE" ]]; then
    DRIVER_ARGS=(--backend "$BACKEND_OVERRIDE")
fi
if [[ -n "$SCENE" ]]; then
    [[ "$BACKEND" == mujoco ]] || { echo "场景选项仅用于仿真。" >&2; exit 1; }
    DRIVER_ARGS+=(--scene "$SCENE")
fi
if [[ "$BACKEND" == "whole_body" ]]; then
    # Serial access is provided by the board's device permissions; do not elevate here.
    # Keep the lock open in driver_runtime and deliver signals directly to it.
    exec 9>/tmp/g1_hardware.lock
    if flock --exclusive --nonblock --conflict-exit-code 75 9; then
        :
    else
        LOCK_STATUS=$?
        if [[ "$LOCK_STATUS" == 75 ]]; then
            echo "[run_driver_g1] 硬件驱动已在运行，无法重复启动。" >&2
            exit 1
        fi
        echo "[run_driver_g1] 无法获取硬件锁（退出码 $LOCK_STATUS）。" >&2
        exit "$LOCK_STATUS"
    fi
fi
exec "$DRIVER" "$CONFIG" "${DRIVER_ARGS[@]}"
