# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""The packaged mapping is the upper bound. Local sites can remove capabilities only."""

import json
from pathlib import Path

PROFILE = Path(__file__).resolve().parents[1] / "body.json"
ACTIONS = json.loads(PROFILE.read_text(encoding="utf-8"))["actions"]


def exclusions(profile):
    data = json.loads(profile.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.keys() - {"actions", "disabled"} or data.get("actions", ACTIONS) != ACTIONS:
        raise ValueError("动作映射与内置目录不符，现场配置仅允许禁用动作")
    disabled = data["disabled"]
    if not isinstance(disabled, dict) or any(
        name not in ACTIONS or not isinstance(reason, str) or not reason.strip() for name, reason in disabled.items()
    ):
        raise ValueError("disabled 必须为动作 ID 与非空原因的映射")
    return disabled


def descriptor(name):
    entry = ACTIONS[name]
    item = dict(
        capability_id=name,
        title=entry["title"],
        description=entry["title"] + "一次",
        version="1",
        kind="motion",
        risk_class="normal",
        resumable=False,
        max_duration_s=entry.get("max_duration_s", 30),
        input_schema=dict(type="object", properties={}, additionalProperties=False),
        expected_effects=["skill_completed"],
        available=True,
    )
    if name == "wave":
        item.update(standard_id="gesture.wave", expected_effects=["posture_held"])
    if "confirm" in entry:
        item.update(risk_class="elevated", operator_checks=[entry["confirm"]])
    return item
