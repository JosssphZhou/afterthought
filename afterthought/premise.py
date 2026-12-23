"""Check assumptions against known facts and notice changes to explicit blockers."""

from __future__ import annotations

from .model import Observation, Reminder, key
from .revisit import compare


def _latest(rows: list[Observation], kinds: tuple[str, ...]) -> Observation | None:
    return next((row for row in reversed(rows) if row.kind in kinds), None)


def evaluate(timeline: list[Observation], topics: dict[str, list[Observation]]) -> list[Reminder]:
    result: list[Reminder] = []
    assumption = _latest(timeline, ("assume", "resolve"))
    if assumption and assumption.kind == "assume":
        subject = key(str(assumption.details.get("requires", assumption.topic)))
        fact = _latest(topics.get(subject, []), ("fact", "block", "decision"))
        missing = fact is None or fact.details.get("verified") is False
        if missing:
            result.append(
                Reminder(
                    "premise",
                    assumption.topic,
                    f"Check {assumption.topic} — no confirmed fact on file.",
                    (assumption.ref,),
                    assumption.at,
                    60,
                )
            )
        elif fact and (
            fact.kind == "block"
            or fact.details.get("available") is False
            or compare(assumption, fact) != "ready"
        ):
            text = f"Verify {assumption.topic} first. Latest evidence — {fact.summary[:110]}"
            result.append(
                Reminder(
                    "premise",
                    assumption.topic,
                    text,
                    (assumption.ref, fact.ref),
                    max(assumption.at, fact.at),
                    90,
                )
            )

    waiting = _latest(timeline, ("wait", "resolve"))
    if waiting and waiting.kind == "wait":
        subject = key(str(waiting.details.get("requires", waiting.topic)))
        signal = _latest(
            topics.get(subject, []), ("block", "unblock", "capability", "counterexample")
        )
        if signal and signal.at > waiting.at:
            reason = (
                "still_blocked"
                if signal.kind in ("block", "counterexample")
                else compare(waiting, signal)
            )
            text = (
                f"{waiting.topic} may be unblocked. Confirm before resuming — {signal.summary[:96]}"
            )
            result.append(
                Reminder(
                    "unblock", waiting.topic, text, (waiting.ref, signal.ref), signal.at, 85, reason
                )
            )
    return result
