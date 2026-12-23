"""Command-line entry points. Hook stdout is reserved for the host's JSON response."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from dataclasses import asdict
from pathlib import Path

from . import feedback, hooks, prebrief
from .demo import demo
from .model import digest, encode
from .outbox import enqueue
from .paths import state_dir
from .providers import (
    FileFlagProbe,
    GitActivityProvider,
    MarkdownNotesProvider,
    TranscriptJsonlProvider,
)
from .scheduler import Scheduler
from .store import Store, ingest

SOURCES = {
    "markdown": MarkdownNotesProvider,
    "git": GitActivityProvider,
    "jsonl": TranscriptJsonlProvider,
}


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--state-dir", type=Path, help="dedicated private state directory")
    common.add_argument("--project", help="project scope, default: default")
    root = argparse.ArgumentParser(
        prog="afterthought", parents=[common], description="Quiet local memory for coding agents."
    )
    commands = root.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        return commands.add_parser(name, help=help_text, description=help_text, parents=[common])

    command("demo", "Run a complete offline example in disposable state.")
    command("status", "Show local counts and pause state.")
    command("audit", "List recent operations without event bodies.")
    command("pause", "Pause collection and delivery. Skip records dated within this interval.")
    command("resume", "Resume collection and delivery.")
    command("explain", "Show the latest evaluations and their local evidence references.")
    revoke = command("revoke", "Remove imported records and permanently block this source ID.")
    revoke.add_argument("source_id")

    query = command("query", "Search redacted observations in this project.")
    query.add_argument("text", nargs="?", default="")
    query.add_argument("--limit", type=int, default=20)
    ref = command("ref", "Show the local locator for one evidence reference.")
    ref.add_argument("ref")
    collect = command("ingest", "Collect one page from an explicitly selected source.")
    collect.add_argument("kind", choices=SOURCES)
    collect.add_argument("path", type=Path)
    collect.add_argument("--source-id")
    collect.add_argument("--limit", default=100, type=int)
    collect.add_argument("--since", type=float, default=0, help="lower time bound in epoch seconds")
    collect.add_argument("--until", type=float, help="upper time bound in epoch seconds")
    prep = command("prepare", "Refresh the project brief while idle.")
    prep.add_argument("--ttl", type=float, default=prebrief.PACK_TTL)
    read = command("brief", "Read the fresh part of a prepared brief without changing state.")
    read.add_argument("--seen", action="append", default=[], metavar="CONTENT_ID")
    write = command("feedback", "Record a preference for a topic.")
    write.add_argument("action", choices=feedback.ACTIONS)
    write.add_argument("topic")
    write.add_argument("--ref", help="local evidence reference for a correction")
    write.add_argument("--for-seconds", type=float, help="deferral duration")
    queue = command("enqueue", "Queue one private note for the next eligible prompt.")
    queue.add_argument("text")
    queue.add_argument("--topic", default="general")
    queue.add_argument("--ttl", type=float, default=3600)
    hook = command("hook", "Read a lifecycle event from stdin and reply with JSON.")
    hook.add_argument("client", choices=hooks.CLIENTS)
    watch = command("watch", "Collect and refresh in this process until interrupted.")
    watch.add_argument("--once", action="store_true", help="run one pass then exit")
    watch.add_argument("--interval", type=int, default=60, help="collection interval in seconds")
    watch.add_argument(
        "--prepare-interval", type=int, default=300, help="refresh interval in seconds"
    )
    for kind in SOURCES:
        watch.add_argument("--" + kind, action="append", type=Path, default=[], metavar="PATH")
    for sub in (read, hook):
        sub.add_argument("--topic", action="append", default=[])
        sub.add_argument("--budget", type=int, default=prebrief.DELTA_CHARS, help="character limit")
    for sub in (hook, prep, watch):
        sub.add_argument("--presence-file", type=Path, help="only proceed on a fresh free signal")
    for sub in (collect, watch):
        sub.add_argument(
            "--extract", action="store_true", help="let a configured local model read untagged text"
        )
    for sub in (prep, watch):
        sub.add_argument(
            "--denoise",
            action="store_true",
            help="let a configured local model filter routine updates",
        )
    return root


def _print(value: object) -> None:
    print(encode(value), flush=True)


def _hook(args: argparse.Namespace, path: Path, project: str, probe: FileFlagProbe | None) -> int:
    sent = False

    def emit(output: dict) -> None:
        nonlocal sent
        _print(output)
        sent = True

    try:
        raw = sys.stdin.buffer.read(262_145)
        if len(raw) <= 262_144:
            hooks.handle(
                path,
                args.client,
                json.loads(raw),
                project=project,
                topics=args.topic,
                budget=args.budget,
                probe=probe,
                emit=emit,
            )
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, RecursionError, OverflowError):
        # A damaged cache, malformed host payload or busy lock must not block the user's turn.
        pass
    if not sent:
        _print({})
    return 0


def _source(kind: str, path: Path, project: str, identifier: str | None = None):
    name = identifier or f"{kind}-{digest(project, str(path.expanduser().absolute()))[:12]}"
    return SOURCES[kind](path, source_id=name, project=project)


def _run(args: argparse.Namespace) -> int:
    cmd = args.command
    if cmd == "demo":
        print(demo())
        return 0
    path = state_dir(getattr(args, "state_dir", None))
    project = getattr(args, "project", "default")
    probe = FileFlagProbe(args.presence_file) if getattr(args, "presence_file", None) else None
    if cmd == "hook":
        return _hook(args, path, project, probe)
    if cmd == "brief":
        items = prebrief.read_delta(
            path, project, topics=args.topic, delivered_ids=args.seen, budget=args.budget
        )
        _print([{**asdict(item), "content_id": item.content_id} for item in items])
        return 0
    store = Store(path)
    if cmd == "status":
        _print(store.status())
    elif cmd == "audit":
        with store.read() as db:
            _print(
                [
                    dict(row)
                    for row in db.execute("SELECT * FROM audit_log ORDER BY rowid DESC LIMIT 100")
                ]
            )
    elif cmd == "explain":
        with store.read() as db:
            rows = db.execute(
                """SELECT kind, topic, reason, priority, content_id,
                                        group_concat(ref) AS evidence
                                 FROM evaluations JOIN reminder_targets USING(project, content_id)
                                 WHERE project=? GROUP BY content_id ORDER BY priority DESC LIMIT 100""",
                (project,),
            )
            _print([dict(row) for row in rows])
    elif cmd in ("pause", "resume"):
        store.set_paused(cmd == "pause")
        _print({"paused": cmd == "pause"})
    elif cmd == "revoke":
        _print({"removed": store.revoke(args.source_id)})
    elif cmd == "query":
        _print(store.search(args.text, project=project, limit=args.limit))
    elif cmd == "ref":
        _print(store.ref(args.ref))
    elif cmd == "ingest":
        source = _source(args.kind, args.path, project, args.source_id)
        count = ingest(
            store,
            source,
            since_ts=args.since,
            until_ts=args.until,
            limit=args.limit,
            use_model=args.extract,
        )
        _print({"source_id": source.source_id, "ingested": count})
    elif cmd == "prepare":
        pack = prebrief.prepare(store, project, ttl=args.ttl, probe=probe, denoise=args.denoise)
        _print({"status": pack.status, "items": len(pack.items), "expires_at": pack.expires_at})
    elif cmd == "feedback":
        now = time.time()
        until = now + args.for_seconds if args.for_seconds is not None else None
        feedback.record(
            store,
            args.topic,
            args.action,
            project=project,
            now=now,
            until=until,
            evidence_ref=args.ref,
        )
        _print({"recorded": args.action})
    elif cmd == "enqueue":
        _print(
            {"queued": enqueue(path, args.text, project=project, topic=args.topic, ttl=args.ttl)}
        )
    elif cmd == "watch":
        sources = tuple(_source(kind, p, project) for kind in SOURCES for p in getattr(args, kind))
        scheduler = Scheduler(
            store,
            sources,
            project=project,
            probe=probe,
            use_model=args.extract,
            denoise=args.denoise,
            interval=args.interval,
            prepare_interval=args.prepare_interval,
        )
        if args.once:
            result = scheduler.tick(force=True)
            _print(result)
            return int(bool(result.get("failures")))
        scheduler.run(_print)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return _run(args)
    except KeyboardInterrupt:
        return 130
    except (ValueError, RuntimeError, OSError, OverflowError, sqlite3.Error) as exc:
        # Do not expose provider output or the contents of an offending record.
        message = (
            str(exc)
            if type(exc) in (ValueError, RuntimeError, PermissionError)
            else type(exc).__name__
        )
        print(f"afterthought: {message}", file=sys.stderr)
        return 1
