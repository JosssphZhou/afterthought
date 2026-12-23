"""Public plugin contracts and built-in file and Git providers."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from .redact import redact
from .sources import (
    EventSourceProvider,
    GitActivityProvider,
    MarkdownNotesProvider,
    SourceRecord,
    TranscriptJsonlProvider,
    _regular,
    _timestamp,
)

__all__ = [
    "Digest",
    "DigestDropProvider",
    "EventSourceProvider",
    "FileDigestDropProvider",
    "FileFlagProbe",
    "GitActivityProvider",
    "MarkdownNotesProvider",
    "PresenceProbe",
    "PresenceSignal",
    "SourceRecord",
    "TranscriptJsonlProvider",
]

Presence = Literal["free", "busy", "recently_ended", "unknown"]


@dataclass(frozen=True)
class PresenceSignal:
    status: Presence
    source: str
    reason: str = ""


@runtime_checkable
class PresenceProbe(Protocol):
    def check(self, now_ts: float) -> PresenceSignal: ...


@dataclass(frozen=True)
class Digest:
    source: str
    id: str
    text: str
    expires_at: float
    source_uri: str

    @property
    def key(self) -> str:
        return f"drop:{self.source}:{self.id}"


@runtime_checkable
class DigestDropProvider(Protocol):
    def read(self, *, now_ts: float, seen: set[str], budget: int) -> list[Digest]: ...


def _read_json(path: Path | str, parent: int | None = None) -> dict:
    with _regular(path, parent) as stream:
        info = os.fstat(stream.fileno())
        if info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("expected an owned file without hard links")
        raw = stream.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("file exceeds 64 KiB")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("expected a JSON object")
    return data


def _line(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("expected a printable line")
    return value.strip()


@dataclass(frozen=True)
class FileFlagProbe:
    """A missing, expired or unreadable signal means unknown."""

    path: Path

    def check(self, now_ts: float) -> PresenceSignal:
        try:
            data = _read_json(self.path)
            if "expires_at" in data and _timestamp(data["expires_at"]) <= now_ts:
                return PresenceSignal("unknown", "file", "expired")
            status = data.get("status")
            if status in ("free", "busy", "recently_ended", "unknown"):
                reason = redact(_line(data["reason"])) if data.get("reason") else ""
                return PresenceSignal(status, "file", reason)
        except (OSError, TypeError, ValueError, OverflowError, RecursionError):
            pass
        return PresenceSignal("unknown", "file", "unavailable")


@contextmanager
def _directory(path: Path | str, parent: int | None = None) -> Iterator[int]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _digest(source: str, data: dict) -> Digest:
    identifier = data.get("id")
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", identifier):
        raise ValueError("invalid digest id")
    lines = data.get("lines")
    if not isinstance(lines, list) or not lines:
        raise ValueError("expected a nonempty list of lines")
    heading = _line(data.get("heading"))
    text = redact("\n".join([heading, *(_line(line) for line in lines)]))
    return Digest(
        source, identifier, text, _timestamp(data.get("expires_at")), _line(data.get("source_uri"))
    )


@dataclass(frozen=True)
class FileDigestDropProvider:
    """Read complete, trusted-producer snapshots without opening their locators."""

    state_dir: Path

    def read(self, *, now_ts: float, seen: set[str], budget: int) -> list[Digest]:
        if budget <= 0:
            return []
        items: list[Digest] = []
        texts: set[str] = set()
        try:
            with _directory(self.state_dir) as root, _directory("drops", root) as drops:
                for source in sorted(os.listdir(drops)):
                    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", source):
                        continue
                    try:
                        with _directory(source, drops) as directory:
                            item = _digest(source, _read_json("ready.json", directory))
                    except (OSError, TypeError, ValueError, OverflowError, RecursionError):
                        continue
                    if item.expires_at <= now_ts or item.key in seen or item.text in texts:
                        continue
                    cost = len(item.text) + int(bool(items))
                    if cost <= budget:
                        items.append(item)
                        texts.add(item.text)
                        budget -= cost
                        if not budget:
                            break
        except OSError:
            return []
        return items
