"""An offline example, using the same collector, store, reducers and hook as normal use."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .hooks import handle
from .prebrief import prepare
from .providers import TranscriptJsonlProvider
from .store import Store, ingest


def demo() -> str:
    now = 1_800_000_000
    with TemporaryDirectory(prefix="afterthought-demo-") as root:
        path = Path(root) / "session.jsonl"
        records = [
            (12, "[defer] offline maps | Tile bundles were unavailable."),
            (8, "[investigate] tile cache | The region key changed after a restart."),
            (2, "[investigate] tile cache | The first request after a restart missed again."),
            (1, "[capability] offline maps | Signed tile bundles are now available."),
        ]
        with path.open("w", encoding="utf-8") as stream:
            for days_ago, text in records:
                stream.write(
                    json.dumps(
                        {"timestamp": now - days_ago * 86400, "role": "user", "content": text}
                    )
                    + "\n"
                )
        store = Store(Path(root) / "state")
        source = TranscriptJsonlProvider(path, source_id="sample")
        count = ingest(store, source, until_ts=now)
        pack = prepare(store, now=now)
        payload = {
            "event": "prompt",
            "session": "sample",
            "prompt": "Review offline maps and tile cache",
        }
        context = handle(store.root, "generic", payload, now=now).get("context", "")
        duplicate = handle(store.root, "generic", payload, now=now + 1)
        handle(store.root, "generic", {"event": "stop", "session": "sample"}, now=now + 2)
        if (
            {item.kind for item in pack.items} != {"repeat", "revisit"}
            or not all(item.text in context for item in pack.items)
            or duplicate
        ):
            raise RuntimeError("demo validation failed")
        return "\n".join(
            [
                f"{count} synthetic events over 12 days (offline)",
                "Repeat    Two separate tile cache investigations",
                "Revisit   A new capability for the deferred offline maps idea",
                "",
                "Before the next prompt",
                context,
                "",
                "Same prompt again — no additional context",
            ]
        )
