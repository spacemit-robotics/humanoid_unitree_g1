#!/usr/bin/env bash
set -euo pipefail

ROBOT_NAME="humanoid_unitree_g1"
BASE_PATH="/spacemit-ai/model_zoo/rl/${ROBOT_NAME}/"
BASE_URL="https://archive.spacemit.com${BASE_PATH}"
SCRIPT_DIR=$(dirname "$(readlink -f "$0")")
if [[ -z "${SDK_ROOT:-}" ]]; then
  if [[ -f "$SCRIPT_DIR/../../../build/envsetup.sh" ]]; then
    SDK_ROOT=$(cd "$SCRIPT_DIR/../../.." && pwd)
  else
    SDK_ROOT=$(cd "$SCRIPT_DIR/../../../.." && pwd)
  fi
fi
POLICY_DIR="$SDK_ROOT/application/native/${ROBOT_NAME}/policy"
ARCHIVE_FILES=()
K3_ACTOR="bfm_zero/k3/actor_int8.onnx"
K3_DIGEST="71415b8dce3537c39b945bbae3dd1c6713f46b628e8713d8112c164b254a1910"

discover_files() {
  local relative_dir=$1
  local page href child

  if ! page=$(wget -qO- --no-check-certificate "${BASE_URL}${relative_dir}"); then
    echo "[download_models] 无法读取目录：${BASE_URL}${relative_dir}" >&2
    return 1
  fi

  # A cached SONIC index can still list only the old top-level motion folders.
  # Request the two current directories directly, and fail if either is unavailable.
  if [[ "$relative_dir" == sonic/ ]]; then
    discover_files "sonic/references/" || return 1
    discover_files "sonic/planner/" || return 1
  fi

  while IFS= read -r href; do
    # Mirrors use either relative or root-relative links. Only follow direct children.
    href=${href#"${BASE_PATH}${relative_dir}"}
    while [[ "$href" == ./* ]]; do href=${href#./}; done
    child=${href%/}
    case "$child" in
      ""|"."|".."|*/*|*\?*|*\#*) continue ;;
    esac
    if [[ "$relative_dir" == sonic/ ]]; then
      case "$href" in
        */|model_encoder.onnx|planner_sonic.onnx) continue ;;
      esac
    fi
    if [[ "$href" == */ ]]; then
      discover_files "${relative_dir}${href}" || return 1
    else
      ARCHIVE_FILES+=("${relative_dir}${href}")
    fi
  done < <(printf '%s\n' "$page" | grep -oE 'href="[^"]+"' | cut -d'"' -f2)
}

echo "[download_models] 从 SpacemiT 模型库拉取 ${ROBOT_NAME} 模型..."
case "${1:-}" in
  "") discover_files "" ;;
  bfm_zero) discover_files "bfm_zero/"; discover_files "bfm_stick/" ;;
  *) echo "Usage: download_models_g1.sh [bfm_zero]" >&2; exit 1 ;;
esac
if ((${#ARCHIVE_FILES[@]} == 0)); then
  echo "[download_models] archive 中没有可下载文件：$BASE_URL" >&2
  exit 1
fi

echo "[download_models] 发现 ${#ARCHIVE_FILES[@]} 个文件"
mkdir -p "$POLICY_DIR"
downloaded=0
skipped=0
for file in "${ARCHIVE_FILES[@]}"; do
  target="$POLICY_DIR/$file"
  if [[ -s "$target" ]]; then
    ((skipped += 1))
    continue
  fi

  mkdir -p "$(dirname "$target")"
  echo "[download_models] 下载：$file"
  if ! wget -q --show-progress --progress=bar:force:noscroll \
      --no-check-certificate -O "$target.part" "${BASE_URL}${file}"; then
    rm -f "$target.part"
    echo "[download_models] 下载失败：${BASE_URL}${file}" >&2
    exit 1
  fi
  if [[ ! -s "$target.part" ]]; then
    rm -f "$target.part"
    echo "[download_models] 下载文件为空：${BASE_URL}${file}" >&2
    exit 1
  fi
  mv "$target.part" "$target"
  ((downloaded += 1))
done

if [[ $(uname -m) == riscv64 ]]; then
  actor="$POLICY_DIR/$K3_ACTOR"
  if ! printf '%s  %s\n' "$K3_DIGEST" "$actor" | sha256sum --check --status; then
    echo "[download_models] K3 BFM-Zero 模型缺失或校验失败，请移走损坏文件后重新下载：$actor" >&2
    exit 1
  fi
fi
echo "[download_models] 完成：共 ${#ARCHIVE_FILES[@]} 个文件（下载 $downloaded，已存在 $skipped），保存至 $POLICY_DIR"
