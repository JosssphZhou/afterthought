"""SQLite is the source of truth. A page of events and its cursor commit together."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from .extract import extract
from .model import Observation, digest, encode, key, label, timestamp
from .paths import private_file, private_root, state_dir
from .redact import redact

if TYPE_CHECKING:
    from .providers import EventSourceProvider, SourceRecord

DATABASE = "memory.sqlite3"


class CursorChanged(RuntimeError):
    """A concurrent collector has advanced this source. Retry from a fresh snapshot."""


@contextmanager
def readonly(root: Path, *, timeout: float = 0.05) -> Iterator[sqlite3.Connection]:
    """No initialization, journal setup, file creation or write fallback on this path."""
    path = private_root(root, create=False) / DATABASE
    private_file(path, create=False)
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=timeout)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db
    finally:
        db.close()


def audit(db: sqlite3.Connection, now: float, action: str, source: str | None, count: int) -> None:
    db.execute("INSERT INTO audit_log VALUES (?, ?, ?, ?)", (now, action, source, count))


def revision(db: sqlite3.Connection, project: str) -> int:
    row = db.execute("SELECT revision FROM projects WHERE project=?", (project,)).fetchone()
    return row[0] if row else 0


def invalidate(db: sqlite3.Connection, project: str, now: float, reason: str) -> None:
    db.execute(
        """INSERT INTO projects VALUES (?, 1)
                  ON CONFLICT(project) DO UPDATE SET revision=revision+1""",
        (project,),
    )
    db.execute("DELETE FROM prebrief_packs WHERE project=?", (project,))
    db.execute("INSERT INTO prebrief_invalidations VALUES (?, ?, ?)", (project, now, reason))


def check_source(db: sqlite3.Connection, source_id: str) -> bool:
    if db.execute("SELECT 1 FROM revoked_sources WHERE source_id=?", (source_id,)).fetchone():
        raise PermissionError("source is revoked")
    return not db.execute("SELECT paused FROM control_state").fetchone()[0]


def _checkpoint(db: sqlite3.Connection, source_id: str) -> tuple[dict, int]:
    row = db.execute("SELECT cursor FROM source_cursors WHERE source_id=?", (source_id,)).fetchone()
    generation = db.execute("SELECT generation FROM control_state").fetchone()[0]
    return (json.loads(row[0]) if row else {}, generation)


def observations(db: sqlite3.Connection, project: str, now: float) -> list[Observation]:
    rows = db.execute(
        """SELECT ref, occurred_at, kind, topic, summary, details FROM observations
                         WHERE project=? AND occurred_at<=? AND kind!='note'
                         ORDER BY occurred_at, ref""",
        (project, now),
    )
    return [Observation(row[0], row[1], row[2], row[3], row[4], json.loads(row[5])) for row in rows]


class Store:
    def __init__(self, path: str | Path | None = None):
        self.root = private_root(state_dir(path))
        self.path = self.root / DATABASE
        private_file(self.path)
        with self._connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            elif version != 1:
                raise ValueError("unsupported state schema")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        private_file(self.path, create=False)
        db = sqlite3.connect(self.path, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            yield db
        finally:
            db.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def read(self):
        return readonly(self.root, timeout=2)

    def status(self) -> dict:
        tables = (
            "turn_events",
            "observations",
            "source_cursors",
            "revoked_sources",
            "feedback_entries",
            "prebrief_packs",
            "failure_logs",
        )
        with self.read() as db:
            counts = {
                name: db.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in tables
            }
            return {
                "paused": bool(db.execute("SELECT paused FROM control_state").fetchone()[0]),
                **counts,
            }

    def set_paused(self, paused: bool, *, now: float | None = None) -> None:
        at = timestamp(time.time() if now is None else now)
        with self.write() as db:
            if bool(db.execute("SELECT paused FROM control_state").fetchone()[0]) == paused:
                return
            db.execute("UPDATE control_state SET paused=?, generation=generation+1", (paused,))
            if paused:
                db.execute("INSERT INTO spool_skip_ranges VALUES (?, NULL)", (at,))
            else:
                db.execute("UPDATE spool_skip_ranges SET ended=? WHERE ended IS NULL", (at,))
            db.execute("DELETE FROM prebrief_packs")
            audit(db, at, "pause" if paused else "resume", None, 0)

    def cursor(self, source_id: str) -> dict:
        with self.read() as db:
            return _checkpoint(db, source_id)[0]

    def search(self, query: str, *, project: str = "default", limit: int = 20) -> list[dict]:
        with self.read() as db:
            rows = db.execute(
                """SELECT ref, occurred_at, kind, topic, summary FROM observations
                                 WHERE project=? ORDER BY occurred_at DESC, ref""",
                (project,),
            )
            matches = []
            term = key(query)
            for row in rows:
                if term in key(f"{row['topic']} {row['summary']}"):
                    matches.append(dict(row))
                    if len(matches) >= max(1, min(limit, 200)):
                        break
            return matches

    def ref(self, ref: str) -> dict | None:
        with self.read() as db:
            row = db.execute("SELECT * FROM source_refs WHERE ref=?", (ref,)).fetchone()
            return dict(row) if row else None

    def record(self, record: SourceRecord, *, now: float | None = None) -> bool:
        return bool(self._save(record.source_id, [record], now=time.time() if now is None else now))

    def _save(
        self,
        source_id: str,
        rows: list[SourceRecord],
        *,
        now: float,
        checkpoint: tuple[dict, int] | None = None,
        cursor: dict | None = None,
        use_model: bool = False,
        can_continue: Callable[[], bool] | None = None,
    ) -> int:
        at = timestamp(now)
        label(source_id)
        # No network or provider code runs while a SQLite transaction is held.
        with self.read() as db:
            if not check_source(db, source_id):
                return 0
            skips = db.execute("SELECT started, ended FROM spool_skip_ranges").fetchall()
            generation = _checkpoint(db, source_id)[1]
        if checkpoint is not None and checkpoint[1] != generation:
            raise CursorChanged("collection policy changed before extraction")
        if cursor is not None and (checkpoint is None or cursor != checkpoint[0]):
            serialized = encode(cursor)
            if redact(serialized) != serialized:
                raise ValueError("cursor contains a sensitive field")
        prepared = []
        seen: dict[str, str] = {}
        for row in rows:
            if row.source_id != source_id:
                raise ValueError("provider changed source identity")
            label(row.project)
            label(row.event_id)
            label(row.source_type)
            when = timestamp(row.occurred_at)
            if any(start <= when and (end is None or when < end) for start, end in skips):
                continue
            fingerprint = digest(row.project, when, row.body, row.metadata, row.source_type)
            if row.event_id in seen:
                if seen[row.event_id] != fingerprint:
                    raise ValueError("event id reused with different content")
                continue
            seen[row.event_id] = fingerprint
            if use_model:
                # Recheck between inference calls. A stop or revoke must not wait for a page.
                if can_continue is not None and not can_continue():
                    return 0
                with self.read() as db:
                    if not check_source(db, source_id):
                        return 0
                    if (
                        db.execute("SELECT generation FROM control_state").fetchone()[0]
                        != generation
                    ):
                        raise CursorChanged("collection policy changed during extraction")
                    prior = db.execute(
                        "SELECT content_digest FROM turn_events WHERE source_id=? AND event_id=?",
                        (source_id, row.event_id),
                    ).fetchone()
                    if prior:
                        if prior[0] != fingerprint:
                            raise ValueError("event id reused with different content")
                        continue
            prepared.append((row, fingerprint, extract(row, use_model=use_model, now=time.time())))

        if can_continue is not None and not can_continue():
            return 0
        with self.write() as db:
            if not check_source(db, source_id):
                return 0
            current = _checkpoint(db, source_id)
            if generation != current[1] or (checkpoint is not None and current != checkpoint):
                raise CursorChanged("source or collection policy changed during ingestion")
            changed = set()
            count = 0
            for event, fingerprint, signals in prepared:
                old = db.execute(
                    """SELECT content_digest FROM turn_events
                                    WHERE source_id=? AND event_id=?""",
                    (source_id, event.event_id),
                ).fetchone()
                if old:
                    if old[0] != fingerprint:
                        raise ValueError("event id reused with different content")
                    continue
                db.execute(
                    "INSERT INTO turn_events VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        source_id,
                        event.event_id,
                        event.source_type,
                        event.occurred_at,
                        event.project,
                        fingerprint,
                    ),
                )
                for item in signals:
                    db.execute(
                        "INSERT INTO source_refs VALUES (?, ?, ?, ?)",
                        (item.ref, source_id, event.event_id, redact(event.locator_uri)),
                    )
                    db.execute(
                        "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            item.ref,
                            event.project,
                            item.at,
                            item.kind,
                            item.topic,
                            item.topic_key,
                            item.summary,
                            encode(item.details),
                        ),
                    )
                    if item.kind != "note":
                        changed.add(event.project)
                count += 1
            for project in changed:
                invalidate(db, project, at, "ingest")
            if cursor is not None and (cursor != current[0] or count):
                db.execute(
                    """INSERT INTO source_cursors VALUES (?, ?, ?, ?)
                              ON CONFLICT(source_id) DO UPDATE SET cursor=excluded.cursor,
                              updated_at=excluded.updated_at, processed=processed+excluded.processed""",
                    (source_id, encode(cursor), at, count),
                )
            if count:
                audit(db, at, "ingest", source_id, count)
            return count

    def revoke(self, source_id: str, *, now: float | None = None) -> int:
        """Delete live records and dependent materializations. Keep an id-only tombstone."""
        label(source_id)
        at = timestamp(time.time() if now is None else now)
        with self.write() as db:
            if db.execute(
                "SELECT 1 FROM revoked_sources WHERE source_id=?", (source_id,)
            ).fetchone():
                return 0
            projects = db.execute(
                "SELECT DISTINCT project FROM turn_events WHERE source_id=?", (source_id,)
            ).fetchall()
            for (project,) in projects:
                invalidate(db, project, at, "revoked")
                db.execute("DELETE FROM evaluations WHERE project=?", (project,))
            removed = db.execute("DELETE FROM turn_events WHERE source_id=?", (source_id,)).rowcount
            db.execute("DELETE FROM source_cursors WHERE source_id=?", (source_id,))
            db.execute("DELETE FROM failure_logs WHERE source_id=?", (source_id,))
            db.execute("INSERT INTO revoked_sources VALUES (?, ?, ?)", (source_id, at, removed))
            audit(db, at, "revoke", source_id, removed)
            return removed


def ingest(
    store: Store,
    provider: EventSourceProvider,
    *,
    since_ts: float = 0,
    until_ts: float | None = None,
    limit: int = 100,
    use_model: bool = False,
    can_continue: Callable[[], bool] | None = None,
) -> int:
    """Read one page. A failed or interrupted page never advances the checkpoint."""
    source = label(provider.source_id)
    until = timestamp(time.time() if until_ts is None else until_ts)
    if timestamp(since_ts) > until or not 1 <= limit <= 10_000:
        raise ValueError("invalid time window or page size")
    with store.read() as db:
        if not check_source(db, source):
            return 0
        checkpoint = _checkpoint(db, source)
    cursor = json.loads(encode(checkpoint[0]))
    try:
        rows = provider.collect(since_ts=since_ts, until_ts=until, cursor=cursor, limit=limit)
        if len(rows) > limit or any(not since_ts <= r.occurred_at <= until for r in rows):
            raise ValueError("provider violated its page bounds")
        return store._save(
            source,
            rows,
            now=until,
            checkpoint=checkpoint,
            cursor=cursor,
            use_model=use_model,
            can_continue=can_continue,
        )
    except CursorChanged:
        raise
    except Exception as exc:
        # Provider exception messages may contain local paths or raw content.
        with store.write() as db:
            if not db.execute(
                "SELECT 1 FROM revoked_sources WHERE source_id=?", (source,)
            ).fetchone():
                db.execute(
                    "INSERT INTO failure_logs VALUES (?, ?, ?, ?)",
                    (source, until, type(exc).__name__, until + 60),
                )
        raise
