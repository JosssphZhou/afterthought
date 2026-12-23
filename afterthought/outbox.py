"""A shared lock serializes producers, hooks and foreground leases across processes."""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .cooldown import COOLDOWN, similar
from .model import compact, digest, encode, label, timestamp
from .paths import private_file, private_root, state_dir
from .redact import redact

MAX_MESSAGES = 128
MAX_RECEIPTS = 512
MAX_BYTES = 2 * 1024 * 1024
LEASE_SECONDS = 300


def _read(path: Path) -> dict:
    try:
        private_file(path, create=False)
    except FileNotFoundError:
        return {"pending": [], "receipts": [], "leases": {}}
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("outbox exceeds size limit")
    data = json.loads(raw)
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("pending"), list)
        or not isinstance(data.get("receipts"), list)
        or not isinstance(data.get("leases"), dict)
    ):
        raise TypeError("invalid outbox")
    return data


def _replace(path: Path, data: dict) -> None:
    raw = encode(data).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("outbox exceeds size limit")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".outbox-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def locked(root: Path, *, now: float, wait: bool = False) -> Iterator[dict]:
    lock = private_root(root) / "outbox.lock"
    private_file(lock)
    path = root / "outbox.json"
    with lock.open("rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        data = _read(path)
        before = encode(data)
        data["pending"] = [m for m in data["pending"] if m["expires"] > now]
        data["leases"] = {k: v for k, v in data["leases"].items() if now < v <= now + LEASE_SECONDS}
        data["receipts"] = [r for r in data["receipts"] if r["at"] <= now < r["expires"]]
        yield data
        data["receipts"] = data["receipts"][-MAX_RECEIPTS:]
        if encode(data) != before:
            _replace(path, data)


def foreground(root: Path, now: float) -> bool:
    """A failed read must not accidentally start expensive background work."""
    try:
        data = _read(root / "outbox.json")
        return any(now < end <= now + LEASE_SECONDS for end in data["leases"].values())
    except (OSError, ValueError, TypeError):
        return True


def enqueue(
    root: str | Path,
    text: str,
    *,
    project: str = "default",
    topic: str = "general",
    ttl: float = 3600,
    now: float | None = None,
) -> bool:
    at = timestamp(time.time() if now is None else now)
    message = compact(redact(text))
    if not message or len(message) > 480 or timestamp(ttl) <= 0:
        raise ValueError("expected 1–480 characters and a positive lifetime")
    channel = digest(label(project), label(topic))
    with locked(state_dir(root), now=at, wait=True) as data:
        for receipt in data["receipts"]:
            if (
                receipt.get("channel") == channel
                and at - receipt["at"] < COOLDOWN
                and similar(receipt["text"], message)
            ):
                return False
        for pending in data["pending"]:
            if pending["channel"] == channel and similar(pending["text"], message):
                return False
        if len(data["pending"]) >= MAX_MESSAGES:
            raise OverflowError("outbox full")
        data["pending"].append(
            {"channel": channel, "project": project, "text": message, "expires": at + ttl}
        )
    return True
