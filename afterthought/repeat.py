"""Fold a topic timeline into independent incidents, retellings and resolutions."""

from __future__ import annotations

from dataclasses import dataclass

from .model import Observation, Reminder, key

KINDS = {"investigate": "investigations", "rework": "rounds of rework", "work": "repeated tasks"}


@dataclass(frozen=True)
class Pattern:
    kind: str
    incidents: tuple[Observation, ...]
    mentions: int
    counterexamples: tuple[Observation, ...]
    resolved_at: float | None

    @property
    def unresolved(self) -> tuple[Observation, ...]:
        return tuple(
            row for row in self.incidents if self.resolved_at is None or row.at > self.resolved_at
        )


def patterns(timeline: list[Observation], *, separation: float = 3600) -> list[Pattern]:
    """A later mention of an old incident must never reopen a fixed problem."""
    ordered = sorted(timeline, key=lambda row: (row.at, row.ref))
    resolutions = [row.at for row in ordered if row.kind == "resolve"]
    counters = tuple(row for row in ordered if row.kind == "counterexample")
    result = []
    for kind in KINDS:
        incidents: dict[str, Observation] = {}
        mentions = 0
        last: Observation | None = None
        for row in ordered:
            if row.kind != kind:
                continue
            mentions += 1
            identifier = key(str(row.details.get("occurrence", "")))
            if row.details.get("retelling") or (identifier and identifier in incidents):
                continue
            if not identifier and last and row.at - last.at < separation:
                continue
            incidents[identifier or row.ref] = row
            last = row
        if mentions:
            result.append(
                Pattern(
                    kind,
                    tuple(incidents.values()),
                    mentions,
                    counters,
                    resolutions[-1] if resolutions else None,
                )
            )
    return result


def evaluate(timeline: list[Observation]) -> list[Reminder]:
    result = []
    for pattern in patterns(timeline):
        active = pattern.unresolved
        if not active:
            continue
        latest = active[-1]
        refs = tuple(row.ref for row in active)
        reason = "ready" if len(active) >= 2 else "one_incident"
        if pattern.counterexamples and pattern.counterexamples[-1].at >= latest.at:
            reason = "counterexample"
            refs += (pattern.counterexamples[-1].ref,)
        earlier = active[0]
        clue = (
            f"Earlier finding — {earlier.summary[:112]}"
            if earlier.summary != earlier.topic
            else "Compare the earlier attempts."
        )
        text = f"{latest.topic} ({len(active)} {KINDS[pattern.kind]}). {clue}"
        result.append(Reminder("repeat", latest.topic, text, refs, latest.at, 70, reason))
    return result
