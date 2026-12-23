"""An opt-in, single-process scheduler. Stop hooks can wake it through a local FIFO."""

from __future__ import annotations

import fcntl
import os
import selectors
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .outbox import foreground
from .paths import private_file
from .prebrief import prepare
from .providers import EventSourceProvider, PresenceProbe
from .store import Store, ingest


def wake(root: Path) -> None:
    """A missing or full FIFO is harmless. Never wait for a listener."""
    try:
        fd = os.open(root / "wake", os.O_NONBLOCK | os.O_NOFOLLOW | os.O_WRONLY)
        try:
            if stat.S_ISFIFO(os.fstat(fd).st_mode):
                os.write(fd, b".")
        finally:
            os.close(fd)
    except OSError:
        pass


@dataclass
class Scheduler:
    store: Store
    sources: tuple[EventSourceProvider, ...] = ()
    project: str = "default"
    probe: PresenceProbe | None = None
    use_model: bool = False
    denoise: bool = False
    interval: float = 60
    prepare_interval: float = 300
    _next_prepare: float = 0

    def tick(self, *, now: float | None = None, force: bool = False) -> dict:
        at = time.time() if now is None else now

        def idle() -> bool:
            when = time.time() if now is None else at
            return not foreground(self.store.root, when) and (
                self.probe is None or self.probe.check(when).status == "free"
            )

        if self.store.status()["paused"]:
            return {"status": "paused"}
        if not idle():
            return {"status": "busy"}
        collected = 0
        failures: dict[str, str] = {}
        for source in self.sources:
            try:
                collected += ingest(
                    self.store, source, until_ts=at, use_model=self.use_model, can_continue=idle
                )
            except (OSError, ValueError, RuntimeError) as exc:
                failures[source.source_id] = type(exc).__name__
            if not idle():
                return {"status": "busy", "ingested": collected, "failures": failures}
        result = {"status": "idle", "ingested": collected, "failures": failures}
        if force or collected or at >= self._next_prepare:
            pack = prepare(
                self.store, self.project, now=now, probe=self.probe, denoise=self.denoise
            )
            result.update(status=pack.status, items=len(pack.items))
            if pack.status == "prepared":
                self._next_prepare = at + self.prepare_interval
        return result

    def run(self, publish: Callable[[dict], None]) -> None:
        if self.interval < 1 or self.prepare_interval < 1:
            raise ValueError("intervals must be at least one second")
        root = self.store.root
        lock = root / "scheduler.lock"
        private_file(lock)
        with lock.open("rb") as stream, selectors.DefaultSelector() as selector:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            pipe = root / "wake"
            try:
                os.mkfifo(pipe, 0o600)
            except FileExistsError:
                info = pipe.lstat()
                if (
                    not stat.S_ISFIFO(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                ):
                    raise PermissionError("invalid wake FIFO")
            fd = os.open(pipe, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW)
            try:
                selector.register(fd, selectors.EVENT_READ)
                forced = True
                while True:
                    publish(self.tick(force=forced))
                    forced = bool(selector.select(self.interval))
                    if forced:
                        os.read(fd, 4096)
            finally:
                os.close(fd)
                pipe.unlink(missing_ok=True)
