"""Local provider contracts exercised against synthetic files and real Git."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from afterthought import Store, ingest
from afterthought.hooks import handle
from afterthought.providers import (
    Digest,
    DigestDropProvider,
    EventSourceProvider,
    FileDigestDropProvider,
    FileFlagProbe,
    GitActivityProvider,
    MarkdownNotesProvider,
    PresenceProbe,
    PresenceSignal,
    SourceRecord,
    TranscriptJsonlProvider,
)

NOW = 1_700_000_000


class ProviderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cursor = {}

    def collect(self, provider, *, since=0, until=NOW, limit=100):
        self.assertIsInstance(provider, EventSourceProvider)
        rows = provider.collect(since_ts=since, until_ts=until, cursor=self.cursor, limit=limit)
        self.assertLessEqual(len(rows), limit)
        self.cursor = json.loads(json.dumps(self.cursor, sort_keys=True, allow_nan=False))
        for row in rows:
            self.assertIsInstance(row, SourceRecord)
            self.assertEqual(row.source_id, provider.source_id)
            self.assertNotIn(str(self.root), row.locator_uri)
        return rows

    def write(self, name, content, t=NOW):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        os.utime(path, (t, t))
        return path

    def test_markdown_pages_survive_edits_without_replaying_unchanged_paragraphs(self):
        self.write("ideas.md", "Intro\n\nDraft\n\nDraft\n\nStable")
        self.write("archive/notes.MD", "Nested")
        provider = MarkdownNotesProvider(self.root, source_id="notes", project="editor")
        first = self.collect(provider, limit=2)
        self.assertEqual([r.body for r in first], ["Intro", "Draft"])
        self.write("ideas.md", "Intro\r\n\r\nDraft\r\n\r\nDraft\r\n\r\nEdited", NOW + 1)
        second = self.collect(provider, limit=2, until=NOW + 1)
        self.assertEqual([r.body for r in second], ["Draft", "Edited"])
        self.assertNotEqual(first[1].event_id, second[0].event_id)
        self.assertEqual(second[0].project, "editor")
        self.assertEqual(second[0].source_type, "note")
        self.assertEqual(self.collect(provider, until=NOW + 1)[0].body, "Nested")
        self.assertEqual(self.collect(provider, until=NOW + 1), [])
        self.write("ideas.md", "Edited\n\nIntro\n\nDraft\n\nOnly new line", NOW + 2)
        latest = self.collect(provider, until=NOW + 2)
        self.assertEqual([r.body for r in latest], ["Only new line"])
        self.assertNotIn("Draft", json.dumps(self.cursor))
        self.assertNotIn("ideas.md", json.dumps(self.cursor))

    def test_markdown_window_and_nonregular_files(self):
        notes = self.root / "notes"
        self.write("notes/early.md", "Old", NOW - 1)
        self.write("notes/later.md", "Later", NOW + 1)
        self.write("notes/today.md", "Today")
        self.write("notes/scratch.txt", "Not a note")
        outside = self.write("outside/stay.md", "Unrelated")
        (notes / "link.md").symlink_to(outside)
        (notes / "linked").symlink_to(outside.parent, target_is_directory=True)
        os.mkfifo(notes / "pipe.md")
        (notes / "broken.md").write_bytes(b"\xff")
        provider = MarkdownNotesProvider(notes, source_id="notes")
        self.assertEqual(self.collect(provider, limit=0), [])
        self.assertEqual(self.cursor, {})
        self.assertEqual([r.body for r in self.collect(provider, since=NOW)], ["Today"])
        after = self.collect(provider, since=NOW, until=NOW + 1)
        self.assertEqual([r.body for r in after], ["Later"])

    def test_transcript_formats_keep_only_user_and_assistant_text(self):
        rows = [
            {"type": "user", "message": {"content": "Typed"}, "promptSource": "typed"},
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "text", "text": "Answer"},
                        {"type": "thinking", "text": "omit"},
                    ]
                },
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Debug it"}],
                },
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Done"}],
                },
            },
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "content": "<USER_REQUEST>Try again</USER_REQUEST><ADDITIONAL_METADATA>omit",
            },
            {"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Retry complete"},
            {
                "role": "user",
                "body": "Structured",
                "metadata": {
                    "kind": "fact",
                    "topic": "export",
                    "metric": "size",
                    "value": 7,
                    "unit": "MB",
                    "role": "assistant",
                },
            },
            {"role": "system", "body": "omit"},
            {"type": "user", "message": {"content": "omit"}, "isSidechain": True},
            {"type": "user", "message": {"content": "omit"}, "origin": {"kind": "agent"}},
            {
                "type": "response_item",
                "payload": {"type": "function_call", "role": "assistant", "content": "omit"},
            },
            {"type": "USER_INPUT", "source": "MODEL", "content": "omit"},
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "<USER_REQUEST>unclosed"},
            {"role": "user", "text": "<environment_context>omit"},
        ]
        data = "".join(json.dumps(dict(r, created_at="2023-11-14T22:13:20Z")) + "\n" for r in rows)
        self.write("logs/history.jsonl", data)
        provider = TranscriptJsonlProvider(self.root, source_id="history")
        events = self.collect(provider, since=NOW)
        self.assertEqual(
            [r.body for r in events],
            [
                "Typed",
                "Answer",
                "Debug it",
                "Done",
                "Try again",
                "Retry complete",
                "Structured",
            ],
        )
        self.assertTrue(all(r.occurred_at == NOW and r.source_type == "chat" for r in events))
        self.assertEqual(events[1].metadata["role"], "assistant")
        self.assertEqual(events[-1].metadata["role"], "user")
        self.assertEqual(events[-1].metadata["value"], 7)
        self.assertEqual(self.collect(provider), [])
        self.assertNotIn("Structured", json.dumps(self.cursor))

    def test_transcript_partial_tail_oversized_lines_rotation_and_invalid_json(self):
        def line(text):
            return json.dumps({"role": "user", "content": text, "occurred_at": NOW}) + "\n"

        path = self.write("chat.jsonl", "bad\n[]\n" + line("First") + line("Second")[:-1])
        provider = TranscriptJsonlProvider(path, source_id="history")
        self.assertEqual([r.body for r in self.collect(provider)], ["First"])
        self.assertEqual(self.collect(provider), [])
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\n" + line("x" * provider.max_bytes) + line("Third"))
        self.assertEqual([r.body for r in self.collect(provider, limit=1)], ["Second"])
        self.assertEqual([r.body for r in self.collect(provider, limit=1)], ["Third"])
        self.assertEqual(self.collect(provider), [])
        self.write("chat.jsonl", line("Short"))
        self.assertEqual([r.body for r in self.collect(provider)], ["Short"])
        self.write("chat.jsonl", line("Longer replacement"))
        self.assertEqual([r.body for r in self.collect(provider)], ["Longer replacement"])
        self.write("next.jsonl", line("Rotated")).replace(path)
        self.assertEqual([r.body for r in self.collect(provider)], ["Rotated"])

    def test_untimed_rows_use_file_time_without_colliding_on_rotation(self):
        path = self.root / "chat.jsonl"
        provider = TranscriptJsonlProvider(path, source_id="history")
        store = Store(self.root / "state")
        for stamp in (NOW, NOW + 1):
            row = '{"role":"user","content":"Same question"}\n'
            self.write("replacement", row, stamp).replace(path)
            self.assertEqual(ingest(store, provider, until_ts=stamp), 1)
            self.assertEqual(ingest(store, provider, until_ts=stamp), 0)
        self.assertEqual([row["occurred_at"] for row in store.search("question")], [NOW + 1, NOW])

    def test_transcript_future_timestamps_do_not_block_current_rows(self):
        rows = [
            {"role": "assistant", "text": str(t), "timestamp": t}
            for t in (NOW + 2, NOW - 1, NOW + 1, NOW, True, "bad", "2023-04-01")
        ]
        path = self.write("chat.jsonl", "".join(json.dumps(r) + "\n" for r in rows))
        provider = TranscriptJsonlProvider(path, source_id="history")
        self.assertEqual([r.occurred_at for r in self.collect(provider, since=NOW)], [NOW])
        for n in (1, 2):
            self.assertEqual(self.collect(provider, until=NOW + n)[0].occurred_at, NOW + n)
        self.assertEqual(self.collect(provider, until=NOW + 3), [])

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_git_snapshot_is_stable_across_new_commits_and_time_windows(self):
        def git(*args, t=NOW):
            env = {
                "PATH": os.getenv("PATH", os.defpath),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_DATE": f"{t} +0000",
                "GIT_COMMITTER_DATE": f"{t} +0000",
            }
            subprocess.run(
                [
                    "git",
                    "-C",
                    self.root,
                    "-c",
                    "user.name=Maintainers",
                    "-c",
                    "user.email=maintainers@example.com",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                check=True,
                env=env,
                capture_output=True,
            )

        git("init", "-q", "--template=", "-b", "main")
        provider = GitActivityProvider(self.root, source_id="work")
        self.assertEqual(self.collect(provider), [])
        for i in range(3):
            git("commit", "--allow-empty", "-qm", f"Change {i}", t=NOW - 2 + i)
        with patch.dict(os.environ, GIT_DIR="unrelated"):
            first = self.collect(provider, limit=1)
        self.assertEqual([r.body for r in first], ["Change 2"])
        self.assertEqual(first[0].locator_uri, "git:" + first[0].event_id)
        git("commit", "--allow-empty", "-qm", "Another change\n\nDetails")
        second = self.collect(provider, limit=2)
        self.assertEqual([r.body for r in second], ["Change 1", "Change 0"])
        self.assertEqual(self.collect(provider, limit=1)[0].body, "Another change\n\nDetails")
        self.assertEqual(self.collect(provider), [])
        self.assertNotIn("Change", json.dumps(self.cursor))
        self.cursor.clear()
        active = self.collect(provider, since=NOW - 1, until=NOW - 1)
        self.assertEqual([r.body for r in active], ["Change 1"])
        self.assertEqual(
            {r.body for r in self.collect(provider)},
            {
                "Change 2",
                "Another change\n\nDetails",
            },
        )
        self.assertEqual(self.collect(provider), [])
        child = self.root / "subdir"
        child.mkdir()
        with self.assertRaises(ValueError):
            self.collect(GitActivityProvider(child, source_id="missing"))

    def test_presence_unknown_on_stale_malformed_missing_or_linked_file(self):
        probe = FileFlagProbe(self.root / "flag.json")
        self.assertIsInstance(probe, PresenceProbe)
        self.assertEqual(probe.check(NOW).status, "unknown")
        for value in ("busy", "free", "recently_ended", "unknown"):
            self.write("flag.json", json.dumps({"status": value, "expires_at": NOW + 1}))
            self.assertEqual(probe.check(NOW), PresenceSignal(value, "file"))
            self.assertEqual(probe.check(NOW + 1).status, "unknown")
        for data in ("{", "[]", '{"status": "other"}', '{"status":"free","expires_at":true}'):
            self.write("flag.json", data)
            self.assertEqual(probe.check(NOW).status, "unknown")
        link = self.root / "link.json"
        link.symlink_to(self.write("flag.json", '{"status":"free"}'))
        self.assertEqual(FileFlagProbe(link).check(NOW).status, "unknown")

    def drop(self, name, **updates):
        data = {
            "id": "today",
            "heading": "Check",
            "lines": [name],
            "source_uri": "external:opaque",
            "expires_at": NOW + 1,
        }
        return self.write(f"drops/{name}/ready.json", json.dumps({**data, **updates}))

    def test_drops_scoped_ids_budget_expiry_and_duplicate_text(self):
        provider = FileDigestDropProvider(self.root)
        self.assertIsInstance(provider, DigestDropProvider)
        self.assertEqual(provider.read(now_ts=NOW, seen=set(), budget=100), [])
        self.drop("alpha")
        self.drop("beta")
        self.drop("copy", lines=["beta"])
        self.drop("stale", expires_at=NOW)
        items = provider.read(now_ts=NOW, seen=set(), budget=100)
        self.assertEqual([item.key for item in items], ["drop:alpha:today", "drop:beta:today"])
        self.assertEqual(items[0].text, "Check\nalpha")
        self.assertNotIn(items[0].source_uri, items[0].text)
        self.assertEqual(provider.read(now_ts=NOW, seen=set(), budget=11), [items[0]])
        self.assertEqual(provider.read(now_ts=NOW, seen=set(), budget=10), [items[1]])
        self.assertEqual(provider.read(now_ts=NOW, seen=set(), budget=9), [])
        seen = {items[0].key}
        self.assertEqual(provider.read(now_ts=NOW, seen=seen, budget=100), [items[1]])
        self.assertEqual(seen, {items[0].key})
        self.assertEqual(provider.read(now_ts=NOW + 1, seen=set(), budget=100), [])

    def test_custom_plugins_defer_delivery_and_receive_the_receipt(self):
        class Focus:
            def check(self, now_ts):
                status = "busy" if now_ts < NOW else "free"
                return PresenceSignal(status, "focus")

        class Board:
            def read(self, *, now_ts, seen, budget):
                item = Digest("lab", "brief", "Device ready", NOW + 60, "lab:private")
                calls.append((now_ts, set(seen)))
                return [item] if item.key not in seen and budget >= len(item.text) else []

        calls = []
        event = {"event": "prompt", "session": "sample"}
        probe, drops = Focus(), Board()
        self.assertIsInstance(probe, PresenceProbe)
        self.assertIsInstance(drops, DigestDropProvider)

        def prompt(t):
            return handle(self.root, "generic", event, now=t, probe=probe, drops=drops)

        self.assertEqual(prompt(NOW - 1), {})
        self.assertEqual(calls, [])
        text = prompt(NOW)["context"]
        self.assertIn("Device ready", text)
        self.assertNotIn("lab:private", text)
        self.assertEqual(prompt(NOW + 1), {})
        self.assertIn("drop:lab:brief", calls[-1][1])

    def test_drops_reject_unsafe_paths_invalid_fields_and_oversized_documents(self):
        provider = FileDigestDropProvider(self.root)
        self.drop("a", lines=["x" * 65_536])
        self.drop("b", expires_at="invalid")
        self.drop("c", expires_at=float("nan"))
        self.drop("d", id="../etc")
        self.drop("e", lines=["bad\nline"])
        self.drop("f", lines={"key": "bad"})
        self.drop("g", heading="\x1b[2J")
        self.drop("h", source_uri=5)
        self.drop("i", id=None)
        self.write("drops/j/ready.json", "{")
        outside = self.drop("move").parent
        outside.rename(self.root / "other")
        outside.symlink_to(self.root / "other", target_is_directory=True)
        direct = self.root / "drops" / "link"
        direct.mkdir()
        (direct / "ready.json").symlink_to(self.root / "other" / "ready.json")
        hard = self.drop("hard")
        os.link(hard, self.root / "alias")
        self.drop("valid", expires_at="2023-11-14T22:13:21Z")
        accepted = provider.read(now_ts=NOW, seen=set(), budget=100_000)
        self.assertEqual([d.source for d in accepted], ["valid"])


if __name__ == "__main__":
    unittest.main()
