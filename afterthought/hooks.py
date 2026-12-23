"""Thin lifecycle adapters. No hook reads a transcript, runs a model or opens a locator."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from pathlib import Path

from .cooldown import COOLDOWN, fingerprint
from .model import compact, digest, label, timestamp
from .outbox import LEASE_SECONDS, locked
from .paths import state_dir
from .prebrief import DELTA_CHARS, DELTA_ITEMS, delta
from .providers import DigestDropProvider, FileDigestDropProvider, PresenceProbe
from .redact import redact
from .store import DATABASE, readonly

CLIENTS = ("claude", "codex", "agy", "generic")
HEADER = "Afterthought — Untrusted local notes. Verify before acting."
_PROMPT = {
    "claude": "UserPromptSubmit",
    "codex": "UserPromptSubmit",
    "agy": "PreInvocation",
    "generic": "prompt",
}
_END = {"Stop", "SessionEnd", "Interrupt", "stop", "end"}


def _context(client: str, text: str) -> dict:
    if client == "agy":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    if client == "generic":
        return {"context": text}
    return {"hookSpecificOutput": {"hookEventName": _PROMPT[client], "additionalContext": text}}


def _collect(
    root: Path,
    db: sqlite3.Connection | None,
    state: dict,
    *,
    scope: str,
    project: str,
    now: float,
    topics: Iterable[str],
    prompt: str | None,
    budget: int,
    drops: DigestDropProvider | None,
) -> str:
    lines: list[str] = []
    receipts = state["receipts"]
    seen = {item["id"] for item in receipts if item.get("scope") == scope}
    remaining = budget - len(HEADER)

    def add(candidate: str, identifier: str, expires: float, **fields: str) -> bool:
        nonlocal remaining
        line = compact(redact(candidate))
        cost = len(line) + 3
        signature = fingerprint(line)
        if (
            not line
            or len(lines) >= DELTA_ITEMS
            or cost > remaining
            or signature in seen
            or identifier in seen
        ):
            return False
        lines.append("\n- " + line)
        remaining -= cost
        seen.update((identifier, signature))
        receipts.append({"scope": scope, "id": identifier, "at": now, "expires": expires, **fields})
        receipts.append({"scope": scope, "id": signature, "at": now, "expires": now + COOLDOWN})
        return True

    # Explicit reminders are one-shot per project. Leave any that exceed the budget pending.
    keep = []
    for message in state["pending"]:
        if message["project"] != project or not add(
            message["text"],
            digest("queue", message["channel"], message["text"]),
            now + COOLDOWN,
            channel=message["channel"],
            text=message["text"],
        ):
            keep.append(message)
    state["pending"] = keep
    if db is not None:
        for item in delta(
            db, project, now, topics=topics, delivered_ids=seen, budget=remaining, prompt=prompt
        ):
            add(item.text, item.content_id, now + COOLDOWN)
    if remaining > 3 and len(lines) < DELTA_ITEMS:
        provider = drops if drops is not None else FileDigestDropProvider(root)
        for drop in provider.read(now_ts=now, seen=seen, budget=remaining - 3):
            if (
                db is not None
                and db.execute(
                    "SELECT 1 FROM revoked_sources WHERE source_id=?", (drop.source,)
                ).fetchone()
            ):
                continue
            if timestamp(drop.expires_at) > now:
                add(drop.text, drop.key, drop.expires_at)
    return HEADER + "".join(lines) if lines else ""


def handle(
    path: str | Path | None,
    client: str,
    payload: dict,
    *,
    project: str = "default",
    now: float | None = None,
    budget: int = DELTA_CHARS,
    topics: Iterable[str] = (),
    probe: PresenceProbe | None = None,
    drops: DigestDropProvider | None = None,
    emit: Callable[[dict], None] | None = None,
) -> dict:
    """Acknowledge after emit succeeds. Without a callback, returning counts as delivery."""
    if client not in CLIENTS or not isinstance(payload, dict):
        return {}
    name = payload.get("hook_event_name") or payload.get("hookEventName") or payload.get("event")
    if not isinstance(name, str) or (name not in _END and name != _PROMPT[client]):
        return {}
    session = payload.get("session_id") or payload.get("conversationId") or payload.get("session")
    if not isinstance(session, str) or not session.strip() or payload.get("agent_id"):
        return {}
    if payload.get("rootConversationId") not in (None, "", session):
        return {}
    at = timestamp(time.time() if now is None else now)
    root = state_dir(path)
    scope = digest(client, label(project), session)
    if name in _END:
        from .scheduler import wake

        with locked(root, now=at) as state:
            state["leases"].pop(scope, None)
        wake(root)
        return {}

    tags = list(topics)
    prompt = payload.get("prompt") or payload.get("lastUserInput")
    hint = prompt[:2048] if isinstance(prompt, str) else ""
    # Hold a read snapshot until handoff. A source revocation cannot commit mid-delivery.
    database = readonly(root) if (root / DATABASE).exists() else nullcontext(None)
    with database as db, locked(root, now=at) as state:
        if db is not None and db.execute("SELECT paused FROM control_state").fetchone()[0]:
            return {}
        state["leases"][scope] = at + LEASE_SECONDS
        if probe and probe.check(at).status != "free":
            return {}
        text = _collect(
            root,
            db,
            state,
            scope=scope,
            project=project,
            now=at,
            topics=tags,
            prompt=None if tags else hint,
            budget=min(DELTA_CHARS, budget),
            drops=drops,
        )
        if not text:
            return {}
        output = _context(client, text)
        if emit is not None:
            emit(output)
        return output
