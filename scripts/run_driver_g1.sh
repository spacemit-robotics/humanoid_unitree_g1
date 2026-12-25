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
        --stairs|--office|--locomanilab|--dex3|--kitchen|--lml=*|--parkour)
            [[ -z "$SCENE" ]] || { echo "Specify only one simulation scene" >&2; exit 1; }
            case "$ARG" in
                --office) SCENE=scene_office.xml ;;
                --locomanilab) SCENE=scene_locomanilab.xml ;;
                --parkour) SCENE=scene_parkour.xml ;;
                --stairs) SCENE=scene_hiking_stairs.xml ;;
                --dex3) SCENE=scene_dex3.xml ;;
                --kitchen) SCENE=scene_lml_ithor_kitchen_open_fridge_13.xml ;;
                --lml=*)
                    TASK="${ARG#--lml=}"
                    [[ "$TASK" =~ ^[a-z0-9_]+$ ]] || { echo "无效的场景名称。" >&2; exit 1; }
                    SCENE="scene_lml_${TASK}.xml" ;;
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
            echo "Usage: run_driver_g1.sh [--sim|--real] [--stairs|--office|--locomanilab|--dex3|--kitchen|--lml=TASK|--parkour]"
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
MACHINE="$SDK_ROOT/application/native/humanoid_unitree_g1"
# The one-click and split launchers share the same optional Tab entry.
if [[ "$BACKEND" == mujoco ]]; then
    XML_DIR="$MACHINE/resources/xml"
    PACK="$MACHINE/resources/scenes/locomanilab/manifest.json"
    ROOM="$XML_DIR/scene_locomanilab.xml"
    BUILDER="$(dirname "$(readlink -f "$0")")/prepare_locomanilab_scene.py"
    if [[ -f "$PACK" && ( ! -f "$ROOM" || "$PACK" -nt "$ROOM" ||
          "$XML_DIR/scene_lml_holodeck_open_drawer_117.xml" -nt "$ROOM" ||
          "$XML_DIR/scene_lml_holodeck_close_drawer_117.xml" -nt "$ROOM" || "$BUILDER" -nt "$ROOM" ) ]]; then
        if ! python3 "$BUILDER" "$XML_DIR" && [[ "$SCENE" == scene_locomanilab.xml ]]; then
            exit 1
        fi
    fi
    if [[ "$SCENE" == scene_locomanilab.xml && ! -f "$ROOM" ]]; then
        echo "请先运行 download_scenes_g1.sh locomanilab 安装移动操作场景。" >&2
        exit 1
    fi
fi
if [[ -n "$SCENE" ]]; then
    [[ "$BACKEND" == mujoco ]] || { echo "场景选项仅用于仿真。" >&2; exit 1; }
    if [[ "$SCENE" == scene_lml_* && "$CONFIG" == "$MACHINE/config/g1.yaml" ]]; then
        if [[ "$SCENE" == scene_lml_ithor_kitchen_open_fridge_13.xml &&
              ! -f "$XML_DIR/$SCENE" && -f "$XML_DIR/scene_kitchen.xml" ]]; then
            SCENE=scene_kitchen.xml
        fi
        if [[ ! -f "$XML_DIR/$SCENE" ]]; then
            echo "缺少 $SCENE，请先运行 download_scenes_g1.sh locomanilab 并检查任务名。" >&2
            exit 1
        fi
    fi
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
