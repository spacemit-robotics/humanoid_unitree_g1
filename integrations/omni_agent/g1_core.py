# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Launch the stock Omni Agent core with G1's whole-utterance action vocabulary."""

import asyncio
import logging
from pathlib import Path
import sys

from omni_agent.config import Paths, load, plan
from robot_brain import core
from robot_brain.component import serve
from robot_brain.fast import ACT, SLOW, Decision, FastBrain, bare, numbers

from g1_runtime.catalog import ACTIONS

# The stock site table reserves these spellings for generic grammar or dismissal.
# Keep the exceptions local to G1. All other spellings use core.fast.phrases.
ALIASES = {
    "wave": ("高举挥手", "挥手", "挥挥手", "打招呼", "打个招呼", "给大家挥挥手", "挥手打招呼", "招招手"),
    "wave_chest": ("胸前挥手", "在胸前挥挥手", "胸前挥挥手", "在胸前挥手", "胸口挥手", "胸前招手"),
    "greeting": ("挥手鼓掌飞吻", "挥挥手鼓掌飞吻", "挥手鼓掌送飞吻", "挥手鼓掌加飞吻"),
    "reach_right": ("右手向前伸", "右臂向前伸", "向前伸右手", "把右手往前伸"),
    "raise_hands": ("双手举起来",),
    "akimbo": ("叉腰站立",),
    "lean": ("前倾站立",),
    "standing": ("平稳站立",),
    "standby": ("待命",),
}


def vocabulary(fast):
    phrases = {word: "body:" + name for name, words in ALIASES.items() for word in words}
    direct = {"body:" + name for name, entry in ACTIONS.items() if "confirm" not in entry}
    seen = {}
    for word, target in (*phrases.items(), *fast.phrases.items()):
        key = numbers.normalize(bare(word))
        if target != "stop" and target not in direct:
            raise ValueError(f"不支持快脑直达 {target}")
        if seen.setdefault(key, target) != target:
            raise ValueError(f"G1 口令冲突 {word}")
    if any(numbers.normalize(bare(word)) in seen for word in fast.misheard):
        raise ValueError("听错表不能覆盖 G1 口令")
    return {**phrases, **fast.phrases}


class G1FastBrain(FastBrain):
    def dismisses(self, text):
        # G1 has an explicit standby pose. Preserve all other dismissal commands.
        return bare(text) != "待命" and super().dismisses(text)

    def decide(self, text):
        return self._whole_action(super().decide(text))

    def fallback(self, decision, why=""):
        # A failed or low-confidence judge must not re-enable substring actions.
        return self._whole_action(super().fallback(decision, why))

    def _whole_action(self, decision):
        if decision.kind == ACT and bare(decision.text) not in self.phrases:
            return Decision(SLOW, decision.text, "G1 动作需要完整口令")
        return decision


def build_core(root):
    site, _ = load(root / "robot.toml")
    launch = plan(site, Paths(root))
    if launch.problems:
        raise ValueError("\n".join(launch.problems))
    config = core.load_config(launch.procs["core"].config)
    fast = config.fast

    def make_fast(catalog, judge):
        return G1FastBrain(catalog, judge, labels=fast.judge_labels, phrases=vocabulary(fast),
                           misheard={} if config.text_socket else fast.misheard, beyond=fast.beyond)

    return core.build(config, fast=make_fast)


async def main(root):
    brain = build_core(root)
    problems = brain.ops.preflight()
    if problems:
        raise SystemExit("\n".join(problems))
    await serve(brain.components())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    asyncio.run(main(Path(sys.argv[1])))
