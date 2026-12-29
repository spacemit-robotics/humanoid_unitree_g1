# Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
# SPDX-License-Identifier: Apache-2.0
"""Launch the stock Omni Agent core with G1's whole-utterance action vocabulary."""

import asyncio
import logging
from pathlib import Path
import socket
import sys

from omni_agent.config import Paths, load, plan
from robot_brain import core
from robot_brain.component import serve
from robot_brain.envelope import Reply
from robot_brain.fast import ACT, ASK, SLOW, STOP, Decision, FastBrain, bare, numbers
from robot_brain.senses.voice import VoicePort

from g1_runtime.activity import publish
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


class MonitoredVoice(VoicePort):
    """Observe the existing controller connection after normal VoiceKit processing."""

    def __init__(self, senses, config, sender, planner):
        super().__init__(senses, config)
        self.sender = sender
        self.planner = planner
        self.wake_id = None
        self.reported = None

    def report(self, kind, text):
        publish(self.sender, kind, text)

    def _reset(self):
        super()._reset()
        self._clear_activity()

    def _clear_activity(self):
        self.wake_id = self.reported = None
        self.report("clear", "")

    def _handle(self, name, data):
        super()._handle(name, data)
        if not isinstance(data, dict):
            return
        wake = data.get("wake_id")
        if name == "wake" and data.get("source") in ("kws", "hid"):
            self.wake_id = wake
            self.reported = None
            self.report("stage", "已唤醒")
        elif name == "hearing" and type(data.get("ok")) is bool:
            if not data["ok"]:
                self._clear_activity()
            self.report("stage", "收音恢复" if data["ok"] else "收音中断")
        elif wake and wake == self.wake_id:
            if name == "listening.start":
                self.report("stage", "正在听")
            elif name == "listening.end":
                self.report("stage", "识别中" if data.get("enqueued") else "识别队列已满")
            elif name == "asr.final":
                text, raw = data.get("text"), data.get("raw_text")
                if raw and (raw != text or data.get("dropped")):
                    self.report("raw", raw)
                if data.get("dropped") or not text:
                    self.report("stage", "识别失败" if data.get("error") else "未提取到口令")
                else:
                    self.report("heard", text)
                    self.reported = text


class G1FastBrain(FastBrain):
    monitor = None

    def dismisses(self, text):
        # Called only after admission. Never mirror unprompted background ASR.
        if self.monitor:
            if self.monitor.reported != text:
                self.monitor.report("heard", text)
            self.monitor.reported = None
        # G1 has an explicit standby pose. Preserve all other dismissal commands.
        return bare(text) != "待命" and super().dismisses(text)

    def decide(self, text):
        decision = self._whole_action(super().decide(text))
        if self.monitor:
            if decision.kind == ACT:
                intent = "快脑 · " + "、".join(match.cap.title for match in decision.matches)
            elif decision.kind == ASK:
                intent = "等待意图判断"
            elif decision.kind == STOP:
                intent = "快脑 · 叫停"
            else:
                intent = "转交慢脑" if self.monitor.planner.online else "未匹配快脑，慢脑离线"
            self.monitor.report("intent", intent)
        return decision

    def fallback(self, decision, why=""):
        # A failed or low-confidence judge must not re-enable substring actions.
        return self._whole_action(super().fallback(decision, why))

    def _whole_action(self, decision):
        if decision.kind == ACT and bare(decision.text) not in self.phrases:
            return Decision(SLOW, decision.text, "G1 动作需要完整口令")
        return decision


NAVIGATION = "body:navigate_place"


def single_navigation(arbiter, args):
    """G1 navigation needs no confirmation, so a proposal carries one destination and never chains."""
    raw = args.get("steps")
    if not isinstance(raw, list) or not any(
            isinstance(step, dict) and step.get("capability_id") == NAVIGATION for step in raw):
        return None
    task = arbiter._current(args)
    if task is None:
        return None  # stale or unknown plan: the core answers it
    if len(raw) != 1:
        return Reply.error("denied", "一次导航请求只能有一个目的地")
    if any(step.capability_id == NAVIGATION for step in task.steps.values()):
        return Reply.error("denied", "本次请求已经导航过一次，请重新说明目的地")
    if any(not step.ended and step.capability_id == NAVIGATION
           for other in arbiter.tasks.tasks.values() for step in other.steps.values()):
        return Reply.error("busy", "已有导航在执行，请先停止或等它结束")
    return None


def build_core(root, sender=None):
    site, _ = load(root / "robot.toml")
    launch = plan(site, Paths(root))
    if launch.problems:
        raise ValueError("\n".join(launch.problems))
    config = core.load_config(launch.procs["core"].config)
    # Site configs may predate navigation.toml: never let whole-utterance phrases start navigation.
    fast_exclude = config.exclude.setdefault("fast", [])
    if NAVIGATION not in fast_exclude:
        config.exclude["fast"] = [*fast_exclude, NAVIGATION]
    fast = config.fast

    def make_fast(catalog, judge):
        return G1FastBrain(catalog, judge, labels=fast.judge_labels, phrases=vocabulary(fast),
                           misheard={} if config.text_socket else fast.misheard, beyond=fast.beyond)

    brain = core.build(config, fast=make_fast)
    propose = brain.arbiter._propose

    def guarded(args):
        return single_navigation(brain.arbiter, args) or propose(args)

    brain.arbiter._propose = guarded
    if sender is not None and brain.senses.voice:
        voice = MonitoredVoice(brain.senses, brain.senses.voice.config, sender, brain.planner)
        brain.senses.voice = brain.fast.monitor = voice
        brain.senses.mouth.append(lambda text, meta: voice.report("reply", text))
    return brain


async def main(root, sender=None):
    brain = build_core(root, sender)
    problems = brain.ops.preflight()
    if problems:
        raise SystemExit("\n".join(problems))
    await serve(brain.components())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if len(sys.argv) == 3:
        with socket.socket(fileno=int(sys.argv[2])) as channel:
            channel.setblocking(False)
            asyncio.run(main(Path(sys.argv[1]), channel))
    else:
        asyncio.run(main(Path(sys.argv[1])))
