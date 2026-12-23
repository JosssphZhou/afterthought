"""Values shared by the event log, timeline reducers and context hooks."""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from dataclasses import dataclass, field

from .redact import redact


def encode(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def digest(*fields: object) -> str:
    return hashlib.sha256(encode(fields).encode()).hexdigest()[:32]


def timestamp(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or abs(value) > 1e12
        or not math.isfinite(value)
    ):
        raise ValueError("expected finite epoch seconds")
    return float(value)


def compact(text: str) -> str:
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", text).split())


def key(topic: str) -> str:
    return compact(unicodedata.normalize("NFKC", topic)).casefold().strip(" .!?。！？")


def label(value: str) -> str:
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 256
        or compact(value) != value
        or redact(value) != value
    ):
        raise ValueError("expected a nonsensitive, single-line identifier up to 256 characters")
    return value


@dataclass(frozen=True)
class Observation:
    ref: str
    at: float
    kind: str
    topic: str
    summary: str
    details: dict[str, object] = field(default_factory=dict)

    @property
    def topic_key(self) -> str:
        return key(self.topic)


@dataclass(frozen=True)
class Reminder:
    """A candidate needs evidence. Only a ready candidate can reach the hook."""

    kind: str
    topic: str
    text: str
    refs: tuple[str, ...]
    at: float
    priority: int = 0
    reason: str = "ready"

    @property
    def content_id(self) -> str:
        return digest(self.kind, key(self.topic), self.text)

    @property
    def ready(self) -> bool:
        return self.reason == "ready" and bool(self.refs)


def group_by_topic(observations: list[Observation]) -> dict[str, list[Observation]]:
    topics: dict[str, list[Observation]] = {}
    for row in sorted(observations, key=lambda item: (item.at, item.ref)):
        topics.setdefault(row.topic_key, []).append(row)
    return topics
