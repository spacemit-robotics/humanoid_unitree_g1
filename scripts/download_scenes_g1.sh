#!/usr/bin/env bash
# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
# Install the optional MuJoCo task scenes alongside the G1 model.
set -euo pipefail

if [[ ${1:-} != locomanilab || $# -gt 2 ]]; then
    echo "Usage: download_scenes_g1.sh locomanilab [local.tar.gz]" >&2
    exit 2
fi

root=${SDK_ROOT:-$(dirname "$(readlink -f "$0")")}
root=$(realpath "$root")
while [[ "$root" != / && ! -f "$root/build/envsetup.sh" ]]; do
    root=$(dirname "$root")
done
resources="$root/application/native/humanoid_unitree_g1/resources"
if [[ ! -f "$resources/xml/g1_29dof_dex3_rev_1_0.xml" ]]; then
    echo "找不到 G1 Dex3 模型，请检查 SDK_ROOT 和机型版本。" >&2
    exit 1
fi

name=LocoManiLab-v1.0.tar.gz
url="https://archive.spacemit.com/spacemit-ai/model_zoo/assets/scenes/humanoid_unitree_g1/$name"
digest=596cfd5805af4cd7e7525e1d800d36594235fe4ef46fef47987e6f6850fbf162
checksums=scenes/locomanilab/SHA256SUMS
verify() (
    cd "$1" || exit 1
    echo "70a4dd54785609ea08c7d08d41ac9cb9557b652ad8f6e5e3debf94ccca863be9  $checksums" | sha256sum --check --quiet - &&
        sha256sum --check --quiet --strict "$checksums"
)

exec 9< "$resources"
flock 9
if [[ $# == 1 ]] && verify "$resources" >/dev/null 2>&1; then
    echo "$name 已安装并通过校验。"
    exit 0
fi
tmp=$(mktemp -d "$resources/.locomanilab.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
if [[ $# == 2 ]]; then
    cp -- "$2" "$tmp/$name"
else
    curl --fail --location --retry 3 --output "$tmp/$name" "$url"
fi
(
    cd "$tmp"
    echo "$digest  $name" | sha256sum --check --quiet -
    tar --no-same-owner -xzf "$name"
)
verify "$tmp"
mkdir -p "$resources/scenes"
cp -R --remove-destination "$tmp/scenes/locomanilab" "$resources/scenes/"
cp --remove-destination "$tmp"/xml/scene_lml_*.xml "$resources/xml/"
verify "$resources"
echo "$name 已安装到 $resources"
