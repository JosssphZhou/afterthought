import os
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from afterthought import EventSourceProvider, SourceRecord, Store, ingest
from afterthought.feedback import record
from afterthought.paths import state_dir
from afterthought.prebrief import prepare, read_delta
from afterthought.store import CursorChanged


def sample(i=1, *, source="lab", project="default", text="[decision] audio"):
    return SourceRecord(source, f"row{i}", float(i), "note", text, f"local:note#{i}", project)


class Page:
    source_id = "lab"

    def __init__(self, rows, action=lambda: None):
        self.rows = rows
        self.action = action

    def collect(self, *, cursor, **kwargs):
        cursor["offset"] = cursor.get("offset", 0) + len(self.rows)
        self.action()
        return self.rows


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.base / "a")

    def test_xdg_isolation_modes_and_project_filter(self):
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(self.base)}):
            other = Store()
            self.assertEqual(other.root, self.base / "afterthought")
        with patch.dict(os.environ, {"XDG_STATE_HOME": "relative"}):
            self.assertEqual(state_dir(), Path.home() / ".local/state/afterthought")
        self.assertEqual(self.store.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.store.record(sample()))
        self.assertFalse(self.store.record(sample()))
        self.assertTrue(self.store.record(sample(2, project="second", text="[decision] 水面")))
        self.assertEqual(other.status()["turn_events"], 0)
        self.assertEqual(len(self.store.search("")), 1)
        self.assertEqual(self.store.search("水面"), [])
        self.assertEqual(len(self.store.search("水面", project="second")), 1)
        row = self.store.search("AUDIO")[0]
        self.assertEqual(self.store.ref(row["ref"])["locator_uri"], "local:note#1")
        self.assertIsNone(other.ref(row["ref"]))

    def test_reject_unsafe_state_links_and_permissions(self):
        alias = self.base / "alias"
        alias.symlink_to(self.store.root)
        with self.assertRaises(PermissionError):
            Store(alias)
        other = self.base / "b"
        other.mkdir()
        (other / self.store.path.name).symlink_to(self.store.path)
        with self.assertRaises(PermissionError):
            Store(other)
        self.store.path.chmod(0o644)
        with self.assertRaises(PermissionError):
            Store(self.store.root)

    def test_bad_page_rolls_back_all_events_and_checkpoint(self):
        source = Page([sample()])
        self.assertIsInstance(source, EventSourceProvider)
        self.assertEqual(ingest(self.store, source, until_ts=2), 1)
        duplicate = replace(sample(), body="changed")
        for rows in ([sample(2), duplicate], [sample(source="other")], [sample(4)]):
            with self.assertRaises(ValueError):
                ingest(self.store, Page(rows), until_ts=3)
        self.assertEqual(self.store.cursor("lab"), {"offset": 1})
        self.assertEqual(self.store.status()["turn_events"], 1)
        self.assertEqual(self.store.status()["failure_logs"], 3)
        self.assertEqual(ingest(self.store, Page([sample(2)]), until_ts=3), 1)

    def test_stale_cursor_cannot_overwrite_winner(self):
        def advance():
            ingest(self.store, Page([sample(1), sample(2)]), until_ts=3)

        with self.assertRaises(CursorChanged):
            ingest(self.store, Page([sample(3)], advance), until_ts=4)
        self.assertEqual(self.store.cursor("lab"), {"offset": 2})
        self.assertEqual(self.store.status()["turn_events"], 2)

    def test_revoke_during_collection_cannot_recreate_records(self):
        def revoke():
            self.store.revoke("lab")

        with self.assertRaises(PermissionError):
            ingest(self.store, Page([sample()], revoke))
        self.assertEqual(self.store.status()["turn_events"], 0)
        self.assertEqual(self.store.cursor("lab"), {})
        with self.assertRaises(PermissionError):
            ingest(self.store, Page([], self.fail))

    def test_revoke_purges_derived_rows_and_keeps_other_evidence(self):
        ingest(self.store, Page([sample()]), until_ts=2)
        self.store.record(sample(2, source="other", text="[decision] light"))
        ref = self.store.search("audio")[0]["ref"]
        record(self.store, "audio", "accept", evidence_ref=ref, now=3)
        self.assertEqual(len(prepare(self.store, now=4).items), 2)
        self.assertEqual(self.store.revoke("lab", now=5), 1)
        self.assertEqual(self.store.revoke("lab", now=6), 0)
        self.assertIsNone(self.store.ref(ref))
        self.assertEqual(self.store.status()["feedback_entries"], 0)
        self.assertEqual(read_delta(self.store.root, now=6), ())
        self.assertEqual([r.topic for r in prepare(self.store, now=7).items], ["light"])
        with self.store.read() as db:
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reminder_targets").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT removed FROM revoked_sources").fetchone()[0], 1)

    def test_pause_does_not_replay_private_interval(self):
        self.store.set_paused(True, now=2)
        self.assertEqual(ingest(self.store, Page([], self.fail), until_ts=3), 0)
        self.assertEqual(prepare(self.store, now=3).status, "paused")
        self.store.set_paused(False, now=4)
        rows = [sample(i) for i in range(1, 5)]
        self.assertEqual(ingest(self.store, Page(rows), until_ts=5), 2)
        self.assertEqual(self.store.cursor("lab"), {"offset": 4})
        self.assertEqual([r["occurred_at"] for r in self.store.search("")], [4, 1])

        def change_policy():
            self.store.set_paused(True, now=6)
            self.store.set_paused(False, now=8)

        with self.assertRaises(CursorChanged):
            ingest(self.store, Page([sample(7)], change_policy), until_ts=10)

    def test_open_pause_range_excludes_its_start_and_later_records(self):
        # An unclosed range must remain private even if the pause flag is clear.
        with self.store.write() as db:
            db.execute("INSERT INTO spool_skip_ranges (started, ended) VALUES (2, NULL)")
        rows = [sample(1), sample(2, text="At the boundary."), sample(3, text="Still private.")]
        with patch("afterthought.llm.complete_json", return_value=None) as model:
            self.assertEqual(ingest(self.store, Page(rows), until_ts=4, use_model=True), 1)
            model.assert_not_called()
        self.assertEqual([r["occurred_at"] for r in self.store.search("")], [1])
        self.assertEqual(self.store.cursor("lab"), {"offset": 3})

    def test_raw_secrets_and_provider_errors_do_not_enter_database(self):
        value = uuid4().hex
        fragment = "password" + "=" + value
        row = replace(
            sample(text=f"[decision] credentials | {fragment}"),
            metadata={"unrelated": value, "condition": fragment},
            locator_uri="example:doc?" + fragment,
        )
        self.store.record(row)
        prepare(self.store, now=2)

        def fail():
            raise OSError(value)

        with self.assertRaises(OSError):
            ingest(self.store, Page([], fail))
        with self.store.read() as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn(value, dump)
        self.assertIn("[redacted]", dump)
        self.assertNotIn(value.encode(), self.store.path.read_bytes())

    def test_read_only_delta_no_initialization_or_side_effect(self):
        missing = self.base / "missing"
        self.assertEqual(read_delta(missing), ())
        self.assertFalse(missing.exists())
        self.store.record(sample())
        prepare(self.store, now=10)
        before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.store.root.iterdir()}
        with patch("afterthought.llm.complete_json", side_effect=AssertionError):
            self.assertEqual(len(read_delta(self.store.root, now=11)), 1)
        with self.store.read() as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("DELETE FROM turn_events")
        after = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.store.root.iterdir()}
        self.assertEqual(before, after)

    def test_reject_sensitive_identifiers_and_cursor_payload(self):
        marker = uuid4().hex
        with self.assertRaises(ValueError):
            self.store.record(sample(source="password" + "=" + marker))

        class BadCheckpoint(Page):
            def collect(self, *, cursor, **kwargs):
                cursor["api_key"] = marker
                return self.rows

        with self.assertRaises(ValueError):
            ingest(self.store, BadCheckpoint([sample()]))
        self.assertEqual(self.store.status()["turn_events"], 0)
        self.assertEqual(self.store.cursor("lab"), {})
        self.assertNotIn(marker.encode(), self.store.path.read_bytes())

    def test_providers_do_not_repeat_inference_on_replay(self):
        row = sample(text="A generic note on a new development.")
        with patch("afterthought.llm.complete_json", return_value=None) as model:
            self.assertEqual(ingest(self.store, Page([row]), use_model=True), 1)
            self.assertEqual(ingest(self.store, Page([row]), use_model=True), 0)
            model.assert_called_once()

    def test_new_pause_during_inference_prevents_another_call(self):
        def pause(*args, **kwargs):
            self.store.set_paused(True)

        with patch("afterthought.llm.complete_json", side_effect=pause) as model:
            rows = [sample(1, text="Audio activity."), sample(2, text="Another observation.")]
            self.assertEqual(ingest(self.store, Page(rows), use_model=True), 0)
            model.assert_called_once()
        self.assertEqual(self.store.cursor("lab"), {})
