"""Opt-in local event sources with JSON-serializable, content-free cursors."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Protocol, runtime_checkable

from .model import digest, timestamp


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    event_id: str
    occurred_at: float
    source_type: str
    body: str
    locator_uri: str
    project: str = "default"
    metadata: dict[str, object] = field(default_factory=dict)


@runtime_checkable
class EventSourceProvider(Protocol):
    @property
    def source_id(self) -> str: ...

    def collect(
        self, *, since_ts: float, until_ts: float, cursor: dict, limit: int
    ) -> list[SourceRecord]:
        """Advance cursor in place. The caller commits it alongside the records."""
        ...


def _timestamp(value: object) -> float:
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.timestamp()
    elif isinstance(value, (int, float)):
        return timestamp(value)
    raise ValueError("expected epoch seconds or a timestamp with a time zone")


@contextmanager
def _regular(path: str | Path, parent: int | None = None) -> Iterator[BinaryIO]:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("expected a regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


@dataclass(frozen=True)
class _Source:
    path: Path
    source_id: str = field(kw_only=True)
    project: str = field(default="default", kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path).expanduser())


class _FileSource(_Source):
    suffix: str

    def _files(self) -> Iterator[tuple[str, BinaryIO]]:
        # Keep directory descriptors open while reading so directory renames
        # cannot redirect a child lookup to a symlink outside the tree.
        if self.path.is_symlink():
            return
        if not self.path.is_dir():
            with _regular(self.path) as stream:
                yield digest(self.path.name), stream
            return
        for root, dirs, files, parent in os.fwalk(self.path, follow_symlinks=False):
            dirs[:] = sorted(d for d in dirs if d != ".git")
            for name in sorted(files):
                if name.lower().endswith(self.suffix):
                    try:
                        with _regular(name, parent) as stream:
                            relative = (Path(root) / name).relative_to(self.path)
                            yield digest(str(relative)), stream
                    except (OSError, ValueError):
                        continue

    def collect(
        self, *, since_ts: float, until_ts: float, cursor: dict, limit: int
    ) -> list[SourceRecord]:
        if limit <= 0 or since_ts > until_ts:
            return []
        files = dict(cursor.get("files", {}))
        visited: set[str] = set()
        records: list[SourceRecord] = []
        for key, stream in self._files():
            visited.add(key)
            state = dict(files.get(key, {}))
            batch = self._scan(stream, key, state, since_ts, until_ts, limit - len(records))
            files[key] = state
            records.extend(batch)
            if len(records) == limit:
                break
        else:
            files = {k: files[k] for k in visited}
        cursor["files"] = files
        return records

    def _scan(
        self, stream: BinaryIO, key: str, state: dict, since: float, until: float, limit: int
    ) -> list[SourceRecord]:
        raise NotImplementedError


class MarkdownNotesProvider(_FileSource):
    """Emit new or edited paragraphs, including multiple identical paragraphs."""

    suffix = ".md"
    max_bytes = 8 * 1024 * 1024

    def _scan(
        self, stream: BinaryIO, key: str, state: dict, since: float, until: float, limit: int
    ) -> list[SourceRecord]:
        def revision(stat_info: os.stat_result) -> str:
            return digest(
                stat_info.st_dev,
                stat_info.st_ino,
                stat_info.st_mtime_ns,
                stat_info.st_ctime_ns,
                stat_info.st_size,
            )

        info = os.fstat(stream.fileno())
        version = revision(info)
        if state.get("version") == version or not since <= info.st_mtime <= until:
            return []
        if info.st_size > self.max_bytes:
            return []
        try:
            content = stream.read(self.max_bytes + 1).decode("utf-8-sig")
        except UnicodeError:
            return []
        if version != revision(os.fstat(stream.fileno())):
            return []

        previous = set(state.get("parts", []))
        current: list[str] = []
        counts: Counter[str] = Counter()
        records: list[SourceRecord] = []
        paragraphs = re.split(r"\n[ \t]*\n", content.replace("\r\n", "\n"))
        for number, paragraph in enumerate(paragraphs):
            body = paragraph.strip()
            if not body:
                continue
            counts[body] += 1
            part = digest(body, counts[body])
            current.append(part)
            if part in previous:
                continue
            if len(records) == limit:
                # Retain old fingerprints for the rest of this file until
                # we reach the end, even if another edit happens mid-page.
                state["parts"] = sorted(previous.union(current[:-1]))
                return records
            records.append(
                SourceRecord(
                    self.source_id,
                    digest(key, info.st_mtime_ns, part),
                    info.st_mtime,
                    "note",
                    body,
                    f"note:{key}#{number}",
                    self.project,
                )
            )
        state.update(version=version, parts=current)
        return records


def _message(row: dict) -> tuple[str, str, dict] | None:
    """Use only visible text. Ignore tool calls, outputs, and internal events."""
    flags = ("isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly")
    if any(row.get(k) for k in flags):
        return None
    kind = row.get("type")
    metadata = {}
    if kind == "response_item":  # Codex
        item = row.get("payload")
        if not isinstance(item, dict) or item.get("type") != "message":
            return None
        role, body = item.get("role"), item.get("content")
    elif kind in ("USER_INPUT", "PLANNER_RESPONSE"):  # AGY
        role = "user" if kind == "USER_INPUT" else "assistant"
        if row.get("source") not in (None, "USER_EXPLICIT" if role == "user" else "MODEL"):
            return None
        body = row.get("content")
        if role == "user" and isinstance(body, str):
            _, start, rest = body.partition("<USER_REQUEST>")
            if start:
                body, end, _ = rest.partition("</USER_REQUEST>")
                if not end:
                    return None
            elif "<ADDITIONAL_METADATA>" in body:
                return None
    elif kind not in (None, "user", "assistant", "message", "chat"):
        return None
    elif isinstance(row.get("message"), dict):  # Claude Code
        item = row["message"]
        role, body = item.get("role", kind), item.get("content")
        origin = row.get("origin")
        if role == "user" and (
            isinstance(origin, dict)
            and origin.get("kind") not in (None, "", "human")
            or row.get("promptSource") not in (None, "typed", "queued", "suggestion_accepted")
        ):
            return None
    else:
        role = row.get("role", kind)
        body = row.get("content", row.get("body", row.get("text", row.get("message"))))
        if isinstance(row.get("metadata"), dict):
            metadata = row["metadata"]

    if role not in ("user", "assistant"):
        return None
    if isinstance(body, list):
        expected = "input_text" if role == "user" else "output_text"
        body = "\n".join(
            part["text"]
            for part in body
            if isinstance(part, dict)
            and part.get("type") in ("text", expected)
            and isinstance(part.get("text"), str)
        )
    if not isinstance(body, str) or not body.strip():
        return None
    system_prefixes = ("# AGENTS.md instructions", "<environment_context>")
    if role == "user" and body.lstrip().startswith(system_prefixes):
        return None
    return role, body.strip(), metadata


def _anchor(stream: BinaryIO, offset: int) -> str:
    """Detect in-place rotation even if the replacement log is already larger."""
    start = max(0, offset - 4096)
    stream.seek(start)
    return hashlib.sha256(stream.read(offset - start)).hexdigest()


class TranscriptJsonlProvider(_FileSource):
    """Read complete JSON lines. Hold incomplete writes until the final newline."""

    suffix = ".jsonl"
    max_bytes = 1024 * 1024

    def _scan(
        self, stream: BinaryIO, key: str, state: dict, since: float, until: float, limit: int
    ) -> list[SourceRecord]:
        info = os.fstat(stream.fileno())
        identity = [info.st_dev, info.st_ino]
        offset = state.get("offset", 0)
        if (
            state.get("file") != identity
            or offset > info.st_size
            or state.get("anchor") != _anchor(stream, offset)
        ):
            offset = 0
            state.clear()
        # A future timestamp must not hide later lines with valid timestamps.
        future = dict(state.get("future", {}))
        due = sorted((int(pos) for pos, t in future.items() if t <= until), reverse=True)
        records: list[SourceRecord] = []
        while len(records) < limit and (due or offset < info.st_size):
            pos = due.pop() if due else offset
            stream.seek(pos)
            line = stream.readline(min(self.max_bytes + 1, info.st_size - pos))
            oversized = len(line) > self.max_bytes
            while len(line) > self.max_bytes and not line.endswith(b"\n"):
                remaining = info.st_size - stream.tell()
                line = stream.readline(min(self.max_bytes + 1, remaining))
            if not line.endswith(b"\n"):
                break
            fallback = future.pop(str(pos), info.st_mtime)
            offset = max(offset, stream.tell())
            if oversized:
                continue
            try:
                row = json.loads(line.decode("utf-8"))
                if not isinstance(row, dict):
                    continue
                message = _message(row)
                if message is None:
                    continue
                times = ("timestamp", "created_at", "occurred_at")
                stamp = _timestamp(next((row[k] for k in times if k in row), fallback))
                if stamp > until:
                    future[str(pos)] = stamp
                    continue
                if stamp < since:
                    continue
                role, body, metadata = message
                event_id = digest(key, row.get("uuid") or row.get("id") or pos, stamp, row)
            except (ValueError, OverflowError, RecursionError, OSError):
                continue
            records.append(
                SourceRecord(
                    self.source_id,
                    event_id,
                    stamp,
                    "chat",
                    body,
                    f"chat:{key}#{pos}",
                    self.project,
                    {**metadata, "role": role},
                )
            )
        state.update(file=identity, offset=offset, anchor=_anchor(stream, offset), future=future)
        return records


class GitActivityProvider(_Source):
    """Page through commits reachable from a local work tree's HEAD."""

    def _git(self, *args: str, allow_empty: bool = False) -> bytes:
        # Keep caller repository overrides, pagers and network fetches out.
        env = {
            "PATH": os.getenv("PATH", os.defpath),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
        result = subprocess.run(
            [
                "git",
                "--no-pager",
                "--no-replace-objects",
                "--git-dir=.git",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=/dev/null",
                *args,
            ],
            cwd=self.path,
            env=env,
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=15,
        )
        if allow_empty and result.returncode == 1:
            return b""
        if result.returncode:
            raise ValueError("cannot read local Git history")
        return result.stdout

    def collect(
        self, *, since_ts: float, until_ts: float, cursor: dict, limit: int
    ) -> list[SourceRecord]:
        if limit <= 0 or since_ts > until_ts:
            return []
        if self.path.is_symlink() or (self.path / ".git").is_symlink():
            raise ValueError("select the work tree directly")
        head = self._git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", allow_empty=True)
        if not head:
            return []

        # Finish the current snapshot before visiting newer commits. Counting
        # offsets against a moving HEAD can otherwise skip or repeat rows.
        snapshot = cursor.get("snapshot") or head.decode().strip()
        base = cursor.get("head")
        offset = cursor.get("offset", 0)
        lower = cursor["lower"] if cursor.get("snapshot") else max(0, int(since_ts))
        future = dict(cursor.get("future", {}))
        if any(
            not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha)
            for sha in [snapshot, *future] + ([base] if base else [])
        ):
            raise ValueError("invalid Git cursor")
        selected = []
        for sha, stamp in list(future.items()):
            if stamp <= until_ts:
                del future[sha]
                if stamp >= since_ts:
                    selected.append(sha)
                    if len(selected) == limit:
                        break
        while snapshot != base and len(selected) < limit:
            page_size = max(128, limit - len(selected))
            page = self._git(
                "rev-list",
                "--timestamp",
                "--topo-order",
                f"--skip={offset}",
                f"--max-count={page_size + 1}",
                f"--since-as-filter=@{lower} +0000",
                snapshot,
                *([f"^{base}"] if base else []),
                "--",
            ).splitlines()
            start = offset
            for row in page[:page_size]:
                when, sha = row.decode().split()
                offset += 1
                stamp = int(when)
                if stamp > until_ts:
                    future[sha] = stamp
                elif stamp >= since_ts:
                    selected.append(sha)
                    if len(selected) == limit:
                        break
            if offset - start == len(page):
                base, offset = snapshot, 0
                break

        records: list[SourceRecord] = []
        if selected:
            raw = self._git(
                "log",
                "--no-walk=unsorted",
                "--no-show-signature",
                "--no-patch",
                "--no-notes",
                "--encoding=UTF-8",
                "--format=%H%x00%ct%x00%B",
                "-z",
                *selected,
                "--",
            )
            fields = raw.removesuffix(b"\0").split(b"\0")
            for i in range(0, len(fields), 3):
                sha, raw_time, message = fields[i : i + 3]
                commit = sha.decode()
                body = message.decode("utf-8", errors="replace").strip()
                if body:
                    records.append(
                        SourceRecord(
                            self.source_id,
                            commit,
                            float(raw_time),
                            "git",
                            body,
                            f"git:{commit}",
                            self.project,
                            {"commit": commit},
                        )
                    )
        cursor.update(
            head=base,
            snapshot=snapshot if snapshot != base else None,
            lower=lower,
            offset=offset,
            future=future,
        )
        return records
