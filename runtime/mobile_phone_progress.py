"""Bounded evidence feedback, not a phone goal verifier or an action runner."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json


PHONE_PROGRESS_STOP_CODE = "mobile.device_read.phone_progress_stalled"
PHONE_PROGRESS_STOP_MESSAGE = (
    "手机操作已停止：连续观察或多种尝试仍未取得新的可核实信息，目标尚未确认完成。"
    "请核对当前页面并说明下一步，或由你接管；我不会继续更换坐标或自动重放动作。"
)
MAX_EVIDENCE_STATES = 32
WARN_REPEATED_OBSERVATIONS = 3
STOP_REPEATED_OBSERVATIONS = 8
STOP_MULTI_STRATEGY_REPEATS = 6
WARN_UNOBSERVED_ACTIONS = 3
STOP_UNOBSERVED_ACTIONS = 6
STOP_READ_FAILURES = 6


def observation_fingerprint(operation, output):
    """Ignore issued refs, window IDs and layout jitter; retain no screen text."""
    if operation == "screenshot":
        value = ["visual", output["sha256"], output["width"], output["height"]]
    elif operation == "ui_observe":
        window = output["window"]
        value = ["semantic", window["package_name"], window["rotation"], output["truncated"],
            [{key: node[key] for key in ("role", "label", "enabled", "checked", "focused", "scrollable", "actions")}
                for node in output["nodes"]]]
    else:
        return None
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return ("visual" if operation == "screenshot" else "semantic", hashlib.sha256(raw.encode("utf-8")).hexdigest())


class PhoneProgress:
    """One already-authenticated Run/task. New UI information is not goal progress.

    Only validated native observations affect novelty. Tool success, a new ref,
    a model-declared plan/node, and a changed operation description cannot reset it.
    """
    def __init__(self):
        self.seen = OrderedDict()
        self.sources = set()
        self.last = None
        self.repeated = 0
        self.unobserved_actions = 0
        self.actions_without_new_information = 0
        self.read_failures = 0
        self.strategies = set()
        self.stopped = False

    def record(self, operation, arguments, output, *, no_effect=False):
        event = "no_observation"
        action_completed = False
        missing_after_action = False
        observed = None
        observed_operation = operation
        if no_effect:
            self.read_failures += 1
            event = "explicit_no_effect_or_unavailable_read"
        elif operation in {"screenshot", "ui_observe"}:
            observed = output
        else:
            combined = "action_result" in output
            action_completed = not combined or output["action_result"]["status"] == "succeeded"
            if action_completed:
                self.unobserved_actions += 1
                self.actions_without_new_information += 1
                self.strategies.add("ui_action." + arguments["action"] if operation == "ui_action" else operation)
                event = "action_receipt_only"
            if combined:
                receipt = output["observation"]
                if receipt["status"] == "succeeded":
                    observed, observed_operation = receipt["output"], "ui_observe"
                else:
                    self.read_failures += 1
                    missing_after_action = action_completed
                    event = "completed_action_observation_unavailable" if action_completed else "action_not_completed"
        if observed is not None:
            evidence = observation_fingerprint(observed_operation, observed)
            self.unobserved_actions = self.read_failures = 0
            if evidence in self.seen:
                self.repeated += 1
                event = "same_visible_evidence" if evidence == self.last else "revisited_visible_evidence"
                self.seen.move_to_end(evidence)
            else:
                source = evidence[0]
                event = "first_observation_for_source" if source not in self.sources else "new_visible_information"
                if source in self.sources:
                    self.repeated = self.actions_without_new_information = 0
                    self.strategies.clear()
                self.sources.add(source)
                self.seen[evidence] = None
                while len(self.seen) > MAX_EVIDENCE_STATES:
                    self.seen.popitem(last=False)
            self.last = evidence
        self.stopped = self.stopped or (self.repeated >= STOP_REPEATED_OBSERVATIONS
            or self.repeated >= STOP_MULTI_STRATEGY_REPEATS and len(self.strategies) >= 2
            or self.unobserved_actions >= STOP_UNOBSERVED_ACTIONS or self.read_failures >= STOP_READ_FAILURES)
        warning = (self.repeated >= WARN_REPEATED_OBSERVATIONS
            or self.unobserved_actions >= WARN_UNOBSERVED_ACTIONS or self.read_failures >= WARN_REPEATED_OBSERVATIONS)
        if not (self.stopped or warning or missing_after_action or no_effect):
            return None
        if self.stopped:
            guidance = PHONE_PROGRESS_STOP_MESSAGE
        elif missing_after_action:
            guidance = ("原动作已经成功，但后置观察不可用；动作不能重做。先独立取得当前页面的真实只读观察，"
                "再核对目标。权限、受保护或敏感拒绝不能改用截图绕过；Unknown不能自动重放。")
        else:
            guidance = ("工具成功或页面变化不等于目标进展。当前观察重复、动作结果缺少复核或读取持续失败；"
                "先核对原回执和当前目标，使用新的有效引用并调整策略，不重复旧参数或不断换坐标。"
                "需要等待时说明具体可见变化和停止条件；仍无新信息就停止并询问用户。权限拒绝不能视觉绕行。")
        return {"schema_version": "phone-progress-v1", "task_scope": "current_run_root_event",
            "event": event, "state": "stopped" if self.stopped else "adjust_required",
            "stopped": self.stopped, "stop_code": PHONE_PROGRESS_STOP_CODE if self.stopped else None,
            "goal_verified": False, "action_completed": action_completed,
            "action_replay_allowed": False, "repeated_observations": self.repeated,
            "actions_without_new_information": self.actions_without_new_information,
            "unobserved_actions": self.unobserved_actions, "consecutive_read_failures": self.read_failures,
            "strategy_count": len(self.strategies), "guidance": guidance}
