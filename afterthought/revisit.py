"""Revisit a recorded decision only when a later, comparable fact changes its premise."""

from __future__ import annotations

import operator

from .model import Observation, Reminder, key

_OPS = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "=": operator.eq,
    "==": operator.eq,
}


def compare(idea: Observation, event: Observation) -> str:
    """Return an explanation for every blocked promotion, including missing units."""
    expected, actual = idea.details, event.details
    if expected.get("source_kind", "decision") != "decision":
        return "not_a_decision"
    if actual.get("source_kind", "fact") != "fact" or actual.get("verified") is False:
        return "unverified"
    if actual.get("available") is False:
        return "still_blocked"
    for field in ("condition", "context", "metric", "unit"):
        if field in expected:
            if field not in actual:
                return "missing_context"
            if key(str(expected[field])) != key(str(actual[field])):
                return "incomparable"
    if "invalid_value" in expected or "invalid_value" in actual:
        return "missing_value"
    if any(name in expected for name in ("op", "metric", "value", "unit")):
        target, measured = expected.get("value"), actual.get("value")
        op = _OPS.get(str(expected.get("op", "==")))
        if not op or target is None or measured is None:
            return "missing_value"
        if isinstance(target, str) or isinstance(measured, str):
            if op is not operator.eq or not (isinstance(target, str) and isinstance(measured, str)):
                return "incomparable"
            return "ready" if measured == target else "threshold_not_met"
        if not isinstance(measured, (int, float)) or not isinstance(target, (int, float)):
            return "missing_value"
        if not expected.get("metric") or not expected.get("unit"):
            return "missing_context"
        if not op(measured, target):
            return "threshold_not_met"
    return "ready"


def evaluate(timeline: list[Observation], topics: dict[str, list[Observation]]) -> list[Reminder]:
    decisions = [row for row in timeline if row.kind in ("defer", "resolve", "decision")]
    if not decisions or decisions[-1].kind != "defer":
        return []
    idea = decisions[-1]
    need = key(str(idea.details.get("requires", idea.topic)))
    seen: set[str] = set()
    events: list[Observation] = []
    for row in topics.get(need, []):
        if row.kind not in ("capability", "block", "counterexample"):
            continue
        fingerprint = str(row.details.get("announcement", row.ref))
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        if row.at > idea.at:
            events.append(row)
    if not events:
        return []
    latest = events[-1]
    reason = "counterexample" if latest.kind != "capability" else compare(idea, latest)
    clue = latest.summary[:112].rstrip(".")
    text = f"Revisit {idea.topic}? {clue}. Check the original constraint."
    return [Reminder("revisit", idea.topic, text, (idea.ref, latest.ref), latest.at, 65, reason)]
