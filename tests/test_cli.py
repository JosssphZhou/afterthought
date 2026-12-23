import json
import os
import selectors
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from afterthought import FileFlagProbe, MarkdownNotesProvider, Store
from afterthought.demo import demo
from afterthought.hooks import handle
from afterthought.scheduler import Scheduler
from tests.test_hooks import PROMPT, run_cli


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.temp / "state"
        self.notes = self.temp / "notes"
        self.notes.mkdir()
        (self.notes / "log.md").write_text("[decision] audio | Keep stereo.\n", encoding="utf-8")

    def test_demo_offline_isolated_and_fast(self):
        with (
            patch("socket.create_connection", side_effect=AssertionError),
            patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state)}),
        ):
            self.assertIn("Before the next prompt", demo())
            started = time.monotonic()
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "afterthought",
                    "--state-dir",
                    str(self.state),
                    "demo",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            self.assertLess(time.monotonic() - started, 5)
        for phrase in ("Repeat", "Revisit", "Before the next prompt", "no additional context"):
            self.assertIn(phrase, result.stdout)
        self.assertFalse(result.stderr)
        self.assertFalse(self.state.exists())

    def test_cli_ingest_brief_feedback_and_revocation(self):
        def cli(*args):
            return run_cli(self.state, *args)

        self.assertEqual(cli("brief"), [])
        self.assertFalse(self.state.exists())
        args = ["ingest", "markdown", str(self.notes), "--source-id", "lab"]
        self.assertEqual(cli(*args)["ingested"], 1)
        self.assertEqual(cli(*args)["ingested"], 0)
        ref = cli("query", "stereo")[0]["ref"]
        self.assertEqual(cli("ref", ref)["source_id"], "lab")
        self.assertEqual(cli("prepare")["items"], 1)
        (item,) = cli("brief", "--topic", "audio")
        self.assertEqual(cli("brief", "--seen", item["content_id"]), [])
        self.assertEqual(cli("explain")[0]["reason"], "ready")
        self.assertEqual(cli("feedback", "ignore", "audio")["recorded"], "ignore")
        self.assertFalse(cli("brief"))
        self.assertEqual(cli("prepare")["items"], 0)
        self.assertEqual(cli("explain")[0]["reason"], "cooldown")
        self.assertTrue(cli("pause")["paused"])
        self.assertFalse(cli("resume")["paused"])
        self.assertEqual(cli("revoke", "lab")["removed"], 1)
        self.assertEqual(cli("audit")[0]["action"], "revoke")
        self.assertEqual(cli("status")["turn_events"], 0)
        self.assertIsNone(cli("ref", ref))

    def test_scheduler_busy_idle_and_one_shot(self):
        scheduler = Scheduler(
            Store(self.state), (MarkdownNotesProvider(self.notes, source_id="a"),)
        )
        now = time.time()
        handle(self.state, "generic", PROMPT, now=now)
        self.assertEqual(scheduler.tick(now=now)["status"], "busy")
        handle(self.state, "generic", dict(PROMPT, event="stop"), now=now + 1)
        self.assertEqual(scheduler.tick(now=now + 2)["ingested"], 1)
        self.assertEqual(scheduler.tick(now=now + 3)["status"], "idle")
        self.assertEqual(scheduler.tick(now=now + 303)["status"], "prepared")
        result = run_cli(self.temp / "isolated", "watch", "--once", "--markdown", str(self.notes))
        self.assertEqual(result, {"status": "prepared", "items": 1, "failures": {}, "ingested": 1})

    def test_stop_wakes_live_scheduler_before_interval(self):
        process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "afterthought",
                "--state-dir",
                str(self.state),
                "watch",
                "--interval",
                "3600",
                "--markdown",
                str(self.notes),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            with selectors.DefaultSelector() as monitor:
                monitor.register(process.stdout, selectors.EVENT_READ)

                def next_tick():
                    self.assertTrue(monitor.select(timeout=5), "scheduler missed wake")
                    return json.loads(process.stdout.readline())

                self.assertEqual(next_tick()["items"], 1)
                handle(self.state, "generic", PROMPT)
                (self.notes / "second.md").write_text("[decision] audio input\n", encoding="utf-8")
                handle(self.state, "generic", dict(PROMPT, event="stop"))
                self.assertEqual(next_tick()["items"], 2)
        finally:
            process.terminate()
            process.communicate(timeout=5)

    def test_watch_yields_during_extraction_without_advancing_the_page(self):
        note = self.notes / "log.md"
        note.write_text("Checking alpha.\n\nReviewing beta.\n", encoding="utf-8")
        source = MarkdownNotesProvider(self.notes, source_id="notes")
        probe = FileFlagProbe(self.temp / "presence.json")
        for action in ("prompt", "probe"):
            with self.subTest(action=action):
                store = Store(self.state / action)
                probe.path.write_text('{"status":"free"}')
                worker = Scheduler(store, (source,), probe=probe, use_model=True)

                def interrupt(*args, action=action, store=store, **kwargs):
                    if action == "prompt":
                        handle(store.root, "generic", PROMPT)
                    else:
                        probe.path.write_text('{"status":"busy"}')

                with patch("afterthought.llm.complete_json", side_effect=interrupt) as model:
                    self.assertEqual(worker.tick()["status"], "busy")
                    self.assertEqual(model.call_count, 1)
                self.assertEqual(store.cursor("notes"), {})
                self.assertEqual(store.status()["turn_events"], 0)
                handle(store.root, "generic", dict(PROMPT, event="stop"))
                probe.path.write_text('{"status":"free"}')
                with patch("afterthought.llm.complete_json", return_value=None):
                    self.assertEqual(worker.tick()["ingested"], 2)
                self.assertTrue(store.cursor("notes"))
