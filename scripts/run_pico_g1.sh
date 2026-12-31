#!/bin/bash
# Start PICO whole-body teleoperation: pico_runtime with the G1 configuration.
: "${SDK_ROOT:=$(cd "$(dirname "$(readlink -f "$0")")/../../.." && pwd)}"
CONFIG=$(readlink -f "${G1_CONFIG:-$SDK_ROOT/application/native/humanoid_unitree_g1/config/g1.yaml}")
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/humanoid-operator/g1"
umask 077
mkdir -p "$STATE" || exit 1
# brain_runtime can name one brain process and g1.yaml names vla_runtime, so this process gets its own copy.
# Each configuration has a separate copy. It is replaced as a whole, because another process may be reading it.
CONFIG=$(python3 -c '
import hashlib
import os
import pathlib
import sys
import yaml

config = pathlib.Path(sys.argv[1])
settings = yaml.safe_load(config.read_text(encoding="utf-8"))
settings["brain_runtime"] = {"source": "pico", "planner": "pico_teleop"}
log = settings.get("logging", {})
if "directory" in log:
    log["directory"] = str((config.parent / log["directory"]).resolve())
log["artifacts"] = [str((config.parent / path).resolve()) for path in log.get("artifacts", [])]
name = "g1-pico-" + hashlib.sha256(str(config).encode()).hexdigest()[:12]
copy = pathlib.Path(sys.argv[2], name + ".yaml")
part = copy.with_suffix(f".{os.getpid()}")
part.write_text(yaml.safe_dump(settings, sort_keys=False, allow_unicode=True), encoding="utf-8")
part.replace(copy)
print(copy)
' "$CONFIG" "$STATE") || exit 1
exec "$SDK_ROOT/output/staging/bin/pico_runtime" "$CONFIG" "$@"
