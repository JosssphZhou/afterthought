# Connecting a local source

Afterthought has three plugin contracts. Import them from `afterthought.providers`.
They are runtime-checkable Python protocols. A class can satisfy one without
inheriting from it. Pass an instance to the application. Importing Afterthought
does not discover files, load third-party packages or start a background process.

| Need | Contract | Built-in examples |
| --- | --- | --- |
| Analyze records over time | `EventSourceProvider` | `MarkdownNotesProvider`, `GitActivityProvider`, `TranscriptJsonlProvider` |
| Defer context while someone is busy | `PresenceProbe` | `FileFlagProbe` |
| Include a brief prepared elsewhere | `DigestDropProvider` | `FileDigestDropProvider` |

## Read a local folder

Run each Python example independently in an environment with Afterthought installed.
These examples use temporary directories and invented data.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from afterthought import MarkdownNotesProvider, Store, ingest

with TemporaryDirectory() as directory:
    base = Path(directory)
    notes = base / "notes"
    notes.mkdir()
    (notes / "lab.md").write_text("[wait] audio | Waiting for a test rig", encoding="utf-8")

    store = Store(base / "state")
    source = MarkdownNotesProvider(notes, source_id="lab-notes", project="player")
    assert ingest(store, source) == 1
    assert ingest(store, source) == 0
    result = store.search("audio", project="player")[0]
    print(result["summary"], store.ref(result["ref"])["locator_uri"])
```

Choose one stable `source_id` per input and project. Reuse that ID to resume.
Use a new ID when switching to a different directory, repository or project.
The built-ins accept a path and keyword arguments `source_id` and `project`
(the default project is `"default"`).

- **Markdown** accepts a UTF-8 file or a tree of `.md` files, up to 8 MiB each.
  A blank line separates paragraphs. A file edit contributes only new or changed
  paragraphs. Moving an unchanged paragraph within its file does not replay it.
  The file modification time supplies the event timestamp. Renaming a file gives
  it a new identity.
- **Git** needs a local work tree root and Git with `--since-as-filter` support.
  It reads commit messages reachable from `HEAD` in topological order,
  starting with recent commits. Each page continues the same snapshot, even if a new commit lands
  during collection. It never reads pending edits or fetches from a remote.
  The commit ID identifies the event, and the committer date supplies its time.
- **JSONL** accepts one append-only file or a tree of `.jsonl` files. Write a
  final newline to publish a row. The reader remembers byte offsets, detects
  file replacement, truncation and changes near the previous offset, and retries
  future-dated rows. It skips malformed rows and lines over 1 MiB. For a complete
  historical rewrite, use a fresh source ID.

The file providers skip symbolic links in the selected tree. Point them at a
small, trusted folder. A broad folder can contain material you did not intend to
include. Removing an input file stops future collection from that file. To erase
a source's collected records and prevent reimport, call `store.revoke(source_id)`.

### Transcript formats

The reader recognizes Claude Code user and assistant messages, Codex
`response_item` messages, and AGY `USER_INPUT` and `PLANNER_RESPONSE` records.
It extracts visible text blocks and skips internal events and tool results.
For a custom CLI, write UTF-8 JSON objects, one per line.

```json
{"timestamp":1700000000,"role":"user","content":"Investigate the audio gap"}
{"timestamp":"2023-11-14T22:14:20Z","role":"assistant","body":"Reproduced twice","metadata":{"kind":"investigate","topic":"audio gap","occurrence":"run2"}}
```

Use `user` or `assistant` for `role`. Text can be in `content`, `body`, `text`
or `message`. Supply epoch seconds or a timezone-aware ISO 8601 string in
`timestamp`, `created_at` or `occurred_at`. If all three fields are absent,
the reader uses the file modification time. Explicit timestamps are more
reliable across log rotation. Generic rows can carry a JSON object in `metadata`.
The actual role takes precedence over a role in metadata.

## Implement an event source

The collector calls `collect(*, since_ts, until_ts, cursor, limit)` once per
`ingest` call. Return at most `limit` records in the inclusive time window.
Mutate the supplied cursor using JSON values. Keep it small and free of message
bodies, names and credentials. An offset or a stable record ID usually suffices.
Recognized sensitive identifiers and cursor fields cause the whole page
to be rejected, leaving the previous checkpoint intact.

```python
from tempfile import TemporaryDirectory

from afterthought import Store, ingest
from afterthought.providers import EventSourceProvider, SourceRecord


class LabHistory:
    source_id = "lab-history"
    # An append-only sequence in time order. Event IDs are stable across retries.
    rows = [
        (1700000000, "run1", "First playback stalled"),
        (1700086400, "run2", "Second playback stalled"),
    ]

    def collect(self, *, since_ts: float, until_ts: float,
                cursor: dict, limit: int) -> list[SourceRecord]:
        batch = []
        for index in range(cursor.get("next", 0), len(self.rows)):
            when, identifier, text = self.rows[index]
            if when > until_ts or len(batch) == limit:
                break
            cursor["next"] = index + 1
            if when >= since_ts:
                batch.append(SourceRecord(
                    source_id=self.source_id,
                    event_id=identifier,
                    occurred_at=float(when),
                    source_type="work_snippet",
                    body=text,
                    locator_uri=f"lab:{identifier}",
                    project="player",
                    metadata={"kind": "investigate", "topic": "playback",
                              "occurrence": identifier},
                ))
        return batch


with TemporaryDirectory() as directory:
    store = Store(directory)
    source = LabHistory()
    assert isinstance(source, EventSourceProvider)
    assert [ingest(store, source, limit=1) for _ in range(3)] == [1, 1, 0]
    assert store.cursor(source.source_id) == {"next": 2}
```

The store commits the cursor and records together. It returns the count of
new events, which can be lower than the number read. A failed page leaves its
cursor unchanged. Retry from a fresh `ingest` call after a concurrent update.
Keep the initial lower time bound stable while paging. A later request for an
earlier window cannot recover records a cursor has passed.

- The pair `(source_id, event_id)` identifies one immutable event. Reusing it
  with changed content fails the page. Include a revision in the ID for edits.
- `occurred_at` is a finite number of epoch seconds. `source_type` describes
  the input, such as `chat`, `note`, `git`, `meeting` or `work_snippet`.
- `locator_uri` is an opaque local reference. The core does not open it. Use a
  stable, non-sensitive identifier. Keep any private lookup table in your plugin.
- `body` supplies the text. Optional `metadata` can specify `kind`, `topic`
  and supporting evidence. A plain record remains searchable.
- Run expensive collection off the prompt path. Raise an exception on a failed
  read instead of advancing past missing data.

## Supply a presence signal

A probe implements `check(now_ts: float) -> PresenceSignal`. Return `free` when
available, `busy` during focus time, `recently_ended` during a cooling-off period,
or `unknown` if no current signal is available. Keep the check fast and local.

```python
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from afterthought import Store
from afterthought.prebrief import prepare
from afterthought.providers import FileFlagProbe, PresenceProbe, PresenceSignal


class FocusWindow:
    def check(self, now_ts: float) -> PresenceSignal:
        if now_ts < 1700000300:
            return PresenceSignal("busy", "focus")
        if now_ts < 1700000360:
            return PresenceSignal("recently_ended", "focus")
        return PresenceSignal("free", "focus")


probe: PresenceProbe = FocusWindow()
assert probe.check(1700000320).status == "recently_ended"

with TemporaryDirectory() as directory:
    path = Path(directory) / "presence.json"
    path.write_text(json.dumps({"status": "busy", "expires_at": 1700000300}), encoding="utf-8")
    local = FileFlagProbe(path)
    assert local.check(1700000000).status == "busy"
    assert local.check(1700000300).status == "unknown"
    store = Store(Path(directory) / "state")
    assert prepare(store, now=1700000000, probe=local).status == "busy"
    assert prepare(store, now=1700000400, probe=probe).status == "prepared"
```

The file probe accepts an optional single-line `reason` and an optional
`expires_at`. Include an expiration for transient signals. A missing, unreadable,
malformed or expired file produces `unknown`. Both `prepare` and the prompt
hook `handle` accept `probe=`. With a configured probe, only `free` permits
preparation or delivery.

## Publish an external brief

A trusted local process can publish one JSON object at
`<state_dir>/drops/<source>/ready.json`. Write to a temporary sibling and
replace the final file atomically. An existing producer can use this interface
without importing Python code.

```python
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from afterthought.hooks import handle
from afterthought.providers import DigestDropProvider, FileDigestDropProvider

with TemporaryDirectory() as directory:
    state = Path(directory)
    folder = state / "drops" / "lab"
    folder.mkdir(parents=True, mode=0o700)
    data = {
        "id": "run2",
        "heading": "Playback checks",
        "lines": ["The second device reproduced the gap."],
        "expires_at": 1700000300,
        "source_uri": "lab:run2",
    }
    pending = folder / "ready.tmp"
    pending.write_text(json.dumps(data), encoding="utf-8")
    pending.replace(folder / "ready.json")

    reader: DigestDropProvider = FileDigestDropProvider(state)
    seen = set()
    brief, = reader.read(now_ts=1700000000, seen=seen, budget=120)
    print(brief.text)
    seen.add(brief.key)  # Record receipt only after the consumer accepts it.
    assert reader.read(now_ts=1700000001, seen=seen, budget=120) == []

    # The hook maintains its own delivery receipts per client, project and session.
    event = {"event": "prompt", "session": "sample"}
    output = handle(state, "generic", event, now=1700000000, drops=reader)
    assert "Playback checks" in output["context"]
    assert handle(state, "generic", event, now=1700000001, drops=reader) == {}
```

Use up to 128 ASCII letters, digits, underscores, periods or hyphens for the
source directory, starting with a letter or digit. The required `id` accepts
the same characters and colons. Change it for each new brief. The deduplication
key is `drop:<source>:<id>`.

The file probe and drop reader accept UTF-8 files up to 64 KiB owned by
the current user, without hard links or symbolic links to the file.
Supply a printable, nonempty `heading`,
one or more printable single-line strings in `lines`, a nonempty `source_uri`
and an `expires_at` timestamp. Expiration accepts epoch seconds or a
timezone-aware ISO 8601 string. The reader never follows source URIs.

Custom readers implement `read(*, now_ts, seen, budget) -> list[Digest]`.
Return only fresh, unseen items. Count Unicode characters, including line
breaks and the newline separating consecutive items. Skip a brief that cannot
fit in full. The file reader also suppresses duplicate rendered text within
a batch. Reading does not change `seen` or delete files. Keep untrusted text
out of these directories, since a brief can become context for a coding agent.
