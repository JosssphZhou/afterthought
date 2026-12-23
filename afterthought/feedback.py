"""Replay explicit feedback in event time. Feedback never creates fresh evidence."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, replace

from .model import Reminder, key, label, timestamp
from .redact import redact
from .store import Store, audit, invalidate

ACTIONS = ("accept", "ignore", "defer", "reject", "resolve", "reopen", "correct")


@dataclass(frozen=True)
class Feedback:
    action: str
    at: float
    until: float | None = None
    evidence_ref: str | None = None


def record(
    store: Store,
    topic: str,
    action: str,
    *,
    project: str = "default",
    now: float | None = None,
    until: float | None = None,
    evidence_ref: str | None = None,
) -> None:
    at = timestamp(time.time() if now is None else now)
    name = key(redact(topic))
    if action not in ACTIONS or not name or len(name) > 120:
        raise ValueError("invalid feedback action or topic")
    if until is not None and (action != "defer" or timestamp(until) <= at):
        raise ValueError("only deferrals can have a future expiry")
    if action == "correct" and not evidence_ref:
        raise ValueError("correction requires a local evidence ref")
    label(project)
    with store.write() as db:
        if (
            evidence_ref
            and not db.execute(
                "SELECT 1 FROM observations WHERE ref=? AND project=? AND topic_key=?",
                (evidence_ref, project, name),
            ).fetchone()
        ):
            raise ValueError("unknown evidence for this topic")
        db.execute(
            "INSERT INTO feedback_entries VALUES (?, ?, ?, ?, ?, ?)",
            (project, name, action, at, until, evidence_ref),
        )
        if project == "*":
            # Global preferences must retire every already prepared project.
            for (scope,) in db.execute(
                "SELECT project FROM projects WHERE project!='*'"
            ).fetchall():
                invalidate(db, scope, at, "global_feedback")
        invalidate(db, project, at, "feedback")
        audit(db, at, "feedback." + action, None, 1)


def history(db: sqlite3.Connection, project: str, now: float) -> dict[str, list[Feedback]]:
    rows = db.execute(
        """SELECT topic_key, action, occurred_at, until_at, evidence_ref
                         FROM feedback_entries WHERE project IN (?, '*') AND occurred_at<=?
                         ORDER BY occurred_at, rowid""",
        (project, now),
    )
    result: dict[str, list[Feedback]] = {}
    for row in rows:
        result.setdefault(row[0], []).append(Feedback(*row[1:]))
    return result


def gate(item: Reminder, entries: list[Feedback], now: float) -> Reminder:
    if not item.ready:
        return item
    stance = ""
    ignored = 0
    quiet_until = 0.0
    boost = 0
    for entry in entries:
        if entry.at > now:
            continue
        if entry.action == "correct":
            if entry.evidence_ref in item.refs:
                return replace(item, reason="superseded")
        elif entry.action in ("reject", "resolve"):
            stance = entry.action
        elif entry.action == "reopen":
            stance, ignored, quiet_until = "", 0, 0.0
        elif entry.action == "accept":
            ignored, quiet_until, boost = 0, 0.0, 20
        elif entry.action == "ignore":
            ignored += 1
            quiet_until = entry.at + min(7 * 86400, 7200 * 2 ** min(ignored - 1, 7))
            boost = -10 * min(ignored, 4)
        elif entry.action == "defer":
            quiet_until = entry.until if entry.until is not None else float("inf")
    if stance:
        return replace(item, reason=stance)
    if now < quiet_until:
        return replace(item, reason="cooldown")
    return replace(item, priority=item.priority + boost)
