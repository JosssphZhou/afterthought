"""Background projections and the small, read-only query used by prompt hooks."""

from __future__ import annotations

import re
import sqlite3
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from . import feedback, premise, repeat, revisit
from .model import Observation, Reminder, group_by_topic, key, label, timestamp
from .outbox import foreground
from .paths import state_dir
from .providers import PresenceProbe
from .store import Store, audit, observations, readonly, revision

PACK_TTL = 3600
MAX_LIFETIME = 12 * 3600
HOT_ITEMS, HOT_CHARS = 8, 1200
DELTA_ITEMS, DELTA_CHARS = 4, 600


@dataclass(frozen=True)
class Pack:
    status: str
    items: tuple[Reminder, ...] = ()
    expires_at: float = 0


def _summary(row: Observation) -> str:
    return row.summary if row.summary == row.topic else f"{row.topic} — {row.summary}"


def _ordinary(rows: list[Observation]) -> list[Reminder]:
    # A resolution closes earlier items on this exact topic only.
    latest = next(
        (
            row
            for row in reversed(rows)
            if row.kind in ("resolve", "commitment", "decision", "routine")
        ),
        None,
    )
    if latest is None or latest.kind == "resolve":
        return []
    lead = {"commitment": "Still open", "decision": "Previous decision", "routine": ""}
    summary = _summary(latest)
    text = f"{lead[latest.kind]} — {summary}" if lead[latest.kind] else summary
    return [
        Reminder(
            latest.kind,
            latest.topic,
            text[:240],
            (latest.ref,),
            latest.at,
            {"commitment": 50, "decision": 40, "routine": 10}[latest.kind],
        )
    ]


def project_candidates(
    rows: list[Observation],
    preferences: dict[str, list[feedback.Feedback]],
    now: float,
    *,
    denoise_at: Callable[[], float | None] | None = None,
) -> list[Reminder] | None:
    """Return None if a background pass lost permission to continue."""
    topics = group_by_topic(rows)
    candidates = []
    for name, timeline in topics.items():
        signals = repeat.evaluate(timeline)
        signals.extend(revisit.evaluate(timeline, topics))
        signals.extend(premise.evaluate(timeline, topics))
        signals.extend(_ordinary(timeline))
        for item in signals:
            item = feedback.gate(item, preferences.get(name, []), now)
            if item.ready and denoise_at is not None and item.kind == "routine":
                from .llm import decide

                prior = next(
                    (
                        row
                        for row in reversed(timeline)
                        if row.kind in ("routine", "resolve") and row.at < item.at
                    ),
                    None,
                )
                previous = _summary(prior) if prior and prior.kind == "routine" else None
                allowed_at = denoise_at()
                if allowed_at is None:
                    return None
                decision = decide(item.text, previous=previous, now=allowed_at)
                if not decision.deliver:
                    item = replace(item, reason=decision.reason)
            candidates.append(item)
    return sorted(candidates, key=lambda c: (-c.priority, -c.at, c.content_id))


def _bounded(items: Iterable[Reminder], budget: int, limit: int) -> tuple[Reminder, ...]:
    selected: list[Reminder] = []
    counts: Counter[str] = Counter()
    ids: set[str] = set()
    for item in items:
        if not item.ready or item.content_id in ids or counts[item.kind] >= 2:
            continue
        cost = len(item.text) + int(bool(selected))
        if cost > budget:
            continue
        selected.append(item)
        counts[item.kind] += 1
        ids.add(item.content_id)
        budget -= cost
        if len(selected) == limit:
            break
    return tuple(selected)


def _publish(
    db: sqlite3.Connection,
    project: str,
    version: int,
    now: float,
    expires: float,
    candidates: list[Reminder],
    selected: tuple[Reminder, ...],
) -> None:
    old = dict(db.execute("SELECT content_id, reason FROM evaluations WHERE project=?", (project,)))
    db.execute("DELETE FROM prebrief_packs WHERE project=?", (project,))
    db.execute("DELETE FROM evaluations WHERE project=?", (project,))
    changes = []
    for item in candidates:
        cid = item.content_id
        previous = old.pop(cid, None)
        if previous != item.reason:
            changes.append((project, now, cid, previous, item.reason))
        db.execute(
            "INSERT INTO evaluations VALUES (?, ?, ?, ?, ?, ?)",
            (project, cid, item.kind, item.topic, item.reason, item.priority),
        )
        db.executemany(
            "INSERT INTO reminder_targets VALUES (?, ?, ?)",
            [(project, cid, ref) for ref in dict.fromkeys(item.refs)],
        )
    changes.extend((project, now, cid, prev, "retired") for cid, prev in old.items())
    db.executemany("INSERT INTO transitions VALUES (?, ?, ?, ?, ?)", changes)
    db.execute("INSERT INTO prebrief_packs VALUES (?, ?, ?, ?)", (project, version, now, expires))
    db.executemany(
        "INSERT INTO prebrief_items VALUES (?, ?, ?, ?, ?)",
        [(project, i, item.content_id, item.text, item.at) for i, item in enumerate(selected)],
    )
    audit(db, now, "prepare", None, len(selected))


def prepare(
    store: Store,
    project: str = "default",
    *,
    now: float | None = None,
    ttl: float = PACK_TTL,
    probe: PresenceProbe | None = None,
    denoise: bool = False,
) -> Pack:
    """Analyze a point-in-time snapshot. Recheck the generation before publishing."""
    at = timestamp(time.time() if now is None else now)
    label(project)
    if not 0 < timestamp(ttl) <= MAX_LIFETIME:
        raise ValueError("brief lifetime must be positive and at most twelve hours")

    def busy(when: float) -> bool:
        return foreground(store.root, when) or (
            probe is not None and probe.check(when).status != "free"
        )

    if busy(at):
        return Pack("busy")
    with store.read() as db:
        paused, generation = db.execute("SELECT paused, generation FROM control_state").fetchone()
        if paused:
            return Pack("paused")
        version = revision(db, project)
        global_version = revision(db, "*")
        rows = observations(db, project, at)
        preferences = feedback.history(db, project, at)

    def current_snapshot(connection: sqlite3.Connection) -> bool:
        current = connection.execute("SELECT generation FROM control_state").fetchone()[0]
        return (
            current == generation
            and revision(connection, project) == version
            and revision(connection, "*") == global_version
        )

    def denoise_at() -> float | None:
        # A request may outlast a policy change or the start of a downtime window.
        # Release the read transaction before calling the model.
        with store.read() as connection:
            if not current_snapshot(connection):
                return None
        when = time.time() if now is None else at
        return None if when >= at + ttl or busy(when) else when

    evaluated = project_candidates(
        rows, preferences, at, denoise_at=denoise_at if denoise else None
    )
    finished = time.time() if now is None else at
    if busy(finished):
        return Pack("busy")
    if evaluated is None or finished >= at + ttl:
        return Pack("stale")
    selected = _bounded(evaluated, HOT_CHARS, HOT_ITEMS)
    with store.write() as db:
        existing = db.execute(
            "SELECT prepared_at FROM prebrief_packs WHERE project=?", (project,)
        ).fetchone()
        if not current_snapshot(db) or (existing and existing[0] > at):
            return Pack("stale")
        db.execute("INSERT OR IGNORE INTO projects VALUES (?, ?)", (project, version))
        db.execute("DELETE FROM prebrief_packs WHERE expires_at<=?", (finished,))
        _publish(db, project, version, at, at + ttl, evaluated, selected)
    return Pack("prepared", selected, at + ttl)


_FILLER = frozenset(
    [
        "and",
        "are",
        "can",
        "for",
        "from",
        "how",
        "into",
        "please",
        "the",
        "this",
        "what",
        "with",
        "you",
        "your",
    ]
)
_IDEOGRAPHS = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7a3]+")
_WORDS = re.compile(r"[^\W_]+")


def _matches(topic: str, prompt: str) -> bool:
    """Match the topic itself, never boilerplate in a generated reminder."""
    name = key(topic)
    for phrase in _IDEOGRAPHS.findall(name):
        if len(phrase) >= 2 and phrase in prompt:
            return True
    words = {
        w for w in _WORDS.findall(_IDEOGRAPHS.sub(" ", name)) if len(w) >= 3 and w not in _FILLER
    }
    query = _WORDS.findall(_IDEOGRAPHS.sub(" ", prompt))
    return bool(words.intersection(query)) or (len(name) >= 2 and name == prompt)


def delta(
    db: sqlite3.Connection,
    project: str,
    now: float,
    *,
    topics: Iterable[str] = (),
    prompt: str | None = None,
    delivered_ids: Iterable[str] = (),
    budget: int = DELTA_CHARS,
) -> tuple[Reminder, ...]:
    terms = {key(term) for term in topics if key(term)}
    hint = key(prompt) if prompt is not None else None
    seen = set(delivered_ids)
    rows = db.execute(
        """
        SELECT i.content_id, e.kind, e.topic, i.summary, i.occurred_at, e.priority
        FROM prebrief_items i
          JOIN evaluations e USING(project, content_id)
          JOIN prebrief_packs p USING(project)
          JOIN projects s USING(project)
        WHERE i.project=? AND p.revision=s.revision AND e.reason='ready'
          AND p.prepared_at<=? AND p.expires_at>? AND (SELECT paused FROM control_state)=0
        ORDER BY i.position LIMIT ?
    """,
        (project, now, now, HOT_ITEMS),
    )
    result = []
    for cid, kind, topic, summary, occurred, priority in rows:
        if hint is not None and not _matches(topic, hint):
            continue
        if cid in seen or (terms and not any(t in key(f"{topic} {summary}") for t in terms)):
            continue
        refs = db.execute(
            """SELECT ref FROM reminder_targets WHERE project=? AND content_id=?
                             ORDER BY ref LIMIT 8""",
            (project, cid),
        )
        item = Reminder(kind, topic, summary, tuple(r[0] for r in refs), occurred, priority)
        if item.content_id == cid:
            result.append(item)
    return _bounded(result, min(DELTA_CHARS, budget), DELTA_ITEMS)


def read_delta(
    path: str | Path | None = None,
    project: str = "default",
    *,
    topics: Iterable[str] = (),
    delivered_ids: Iterable[str] = (),
    budget: int = DELTA_CHARS,
    now: float | None = None,
) -> tuple[Reminder, ...]:
    """A cache miss is empty. No collection, inference, writes or acknowledgments."""
    at = timestamp(time.time() if now is None else now)
    try:
        with readonly(state_dir(path)) as db:
            return delta(db, project, at, topics=topics, delivered_ids=delivered_ids, budget=budget)
    except (FileNotFoundError, sqlite3.OperationalError):
        return ()
