import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from afterthought import FileFlagProbe, SourceRecord, Store
from afterthought.cooldown import COOLDOWN, similar
from afterthought.hooks import HEADER, handle
from afterthought.outbox import LEASE_SECONDS, enqueue, foreground, locked
from afterthought.prebrief import prepare

SESSION = "session_id"
PROMPT = {"event": "prompt", "session": "example"}
ROOT = Path(__file__).resolve().parents[1]


def run_cli(root, *command, payload=None):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    result = subprocess.run(
        [sys.executable, "-B", "-m", "afterthought", "--state-dir", str(root), *command],
        input=raw,
        text=True,
        capture_output=True,
        timeout=5,
        check=True,
    )
    if result.stderr:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


class HookTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root)

    def test_explicit_note_reaches_prompt_once(self):
        self.assertTrue(enqueue(self.root, "Check the audio path.", now=10))
        first = handle(self.root, "generic", PROMPT, now=11)
        self.assertIn("Check the audio path.", first["context"])
        self.assertEqual(handle(self.root, "generic", PROMPT, now=12), {})
        self.assertEqual(handle(self.root, "generic", dict(PROMPT, session="other"), now=12), {})
        self.assertFalse(enqueue(self.root, "Check the audio path.", now=13))
        self.assertTrue(enqueue(self.root, "Check the audio path.", now=11 + COOLDOWN))

    def test_unwritable_output_does_not_acknowledge(self):
        enqueue(self.root, "Review the sample.", now=100)

        def fail(_):
            raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            handle(self.root, "generic", PROMPT, emit=fail, now=101)
        self.assertIn(
            "Review the sample.", handle(self.root, "generic", PROMPT, now=102)["context"]
        )

    def test_all_cli_templates_deliver_then_release(self):
        examples = ROOT / "examples"
        for client in ("generic", "agy", "claude", "codex"):
            with self.subTest(client=client):
                note = "Review the " + client + " sample."
                self.assertTrue(run_cli(self.root, "enqueue", note)["queued"])
                if client == "generic":
                    command = ["hook", client]
                    start = json.loads((examples / "generic.prompt.json").read_text())
                    stop = json.loads((examples / "generic.stop.json").read_text())
                elif client == "agy":
                    config = json.loads((examples / "agy.hooks.json").read_text())["afterthought"]
                    command = shlex.split(config["PreInvocation"][0]["command"])[1:]
                    self.assertEqual(command, shlex.split(config["Stop"][0]["command"])[1:])
                    start = {"hookEventName": "PreInvocation", "conversationId": "sample"}
                    stop = {**start, "hookEventName": "Stop"}
                else:
                    name = "claude.settings.json" if client == "claude" else "codex.hooks.json"
                    config = json.loads((examples / name).read_text())["hooks"]
                    command = shlex.split(config["UserPromptSubmit"][0]["hooks"][0]["command"])[1:]
                    self.assertEqual(
                        command, shlex.split(config["Stop"][0]["hooks"][0]["command"])[1:]
                    )
                    start = {"hook_event_name": "UserPromptSubmit", SESSION: "sample"}
                    stop = {**start, "hook_event_name": "Stop"}
                self.assertEqual(command, ["hook", client])
                output = run_cli(self.root, *command, payload=start)
                if client == "generic":
                    context = output["context"]
                elif client == "agy":
                    context = output["injectSteps"][0]["systemMessage"]["systemMessage"]
                else:
                    self.assertEqual(
                        output["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit"
                    )
                    context = output["hookSpecificOutput"]["additionalContext"]
                self.assertTrue(context.startswith(HEADER))
                self.assertIn(note, context)
                self.assertEqual(run_cli(self.root, *command, payload=start), {})
                self.assertEqual(run_cli(self.root, *command, payload=stop), {})
                self.assertEqual(json.loads((self.root / "outbox.json").read_text())["leases"], {})

    def test_bad_input_busy_lock_and_corrupt_queue_fail_quietly(self):
        enqueue(self.root, "A valid reminder.")
        self.assertEqual(run_cli(self.root, "hook", "generic", payload="{"), {})
        self.assertEqual(run_cli(self.root, "hook", "generic", payload="x" * 300_000), {})
        with locked(self.root, now=1):
            self.assertEqual(run_cli(self.root, "hook", "generic", payload=PROMPT), {})
        self.assertIn(
            "A valid reminder.", run_cli(self.root, "hook", "generic", payload=PROMPT)["context"]
        )
        path = self.root / "outbox.json"
        path.write_text("broken input")
        self.assertEqual(run_cli(self.root, "hook", "generic", payload=PROMPT), {})
        self.assertEqual(path.read_text(), "broken input")

    def test_concurrent_producers_budget_and_expiry(self):
        words = [f"Try variant {letter}." for letter in "abcdefghijklm"]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda s: enqueue(self.root, s, now=10), words))
        self.assertTrue(all(results))
        enqueue(self.root, "Expired.", ttl=1, now=10)
        self.assertEqual(handle(self.root, "generic", PROMPT, now=11, budget=len(HEADER)), {})
        received = []
        for i in range(4):
            text = handle(self.root, "generic", PROMPT, now=12 + i, budget=150)["context"]
            self.assertLessEqual(len(text), 150)
            received.extend(line[2:] for line in text.splitlines()[1:])
        self.assertCountEqual(words, received)
        self.assertEqual(handle(self.root, "generic", PROMPT, now=20), {})

    def test_new_request_bypasses_high_similarity(self):
        status = "A long, otherwise identical progress summary. " * 24
        self.assertTrue(similar("Retry in 10 minutes", "Retry in 15 minutes!"))
        self.assertTrue(similar(status + "a", status + "b"))
        self.assertFalse(similar(status, status + "Approve?"))
        self.assertFalse(similar(status, status + "请确认"))
        self.assertTrue(enqueue(self.root, "Retry in 10 minutes", now=1))
        self.assertFalse(enqueue(self.root, "Retry in 12 minutes", now=2))
        self.assertTrue(enqueue(self.root, "Retry in 12 minutes?", now=3))

    def test_busy_unknown_and_paused_preserve_queued_notes(self):
        probe = FileFlagProbe(self.root / "presence.json")
        enqueue(self.root, "Design review.", now=1)
        for status in ("unknown", "busy", "recently_ended"):
            probe.path.write_text(json.dumps({"status": status}))
            self.assertEqual(handle(self.root, "generic", PROMPT, probe=probe, now=2), {})
        probe.path.write_text(json.dumps({"status": "free"}))
        self.store.set_paused(True, now=3)
        self.assertEqual(handle(self.root, "generic", PROMPT, probe=probe, now=4), {})
        self.store.set_paused(False, now=5)
        self.assertIn(
            "Design review.", handle(self.root, "generic", PROMPT, probe=probe, now=6)["context"]
        )

    def test_local_topic_matching_and_private_handoff(self):
        for name in ("audio", "player"):
            self.store.record(
                SourceRecord("notes", name, 10, "note", f"[decision] {name}", "opaque")
            )
        prepare(self.store, now=11)
        payload = dict(
            PROMPT, prompt="Check the audio device specialword", session="sensitive-session"
        )
        with patch("afterthought.llm.complete_json", side_effect=AssertionError):
            context = handle(self.root, "generic", payload, now=12)["context"]
        self.assertIn("audio", context)
        self.assertNotIn("player", context)
        self.assertTrue(foreground(self.root, 13))
        self.assertEqual(prepare(self.store, now=13).status, "busy")
        self.assertFalse(foreground(self.root, 12 + LEASE_SECONDS))
        saved = (self.root / "outbox.json").read_text()
        for phrase in ("specialword", "sensitive-session", "audio"):
            self.assertNotIn(phrase, saved)
        self.assertEqual(handle(self.root, "generic", dict(payload, event="stop"), now=14), {})
        self.assertFalse(foreground(self.root, 14))

    def test_ignore_subagents_and_unrecognized_events(self):
        enqueue(self.root, "For the main session only.", now=1)
        for payload in (
            dict(PROMPT, agent_id="child"),
            {"event": "prompt"},
            {},
            dict(PROMPT, event="PreToolUse"),
            dict(PROMPT, rootConversationId="outer"),
        ):
            self.assertEqual(handle(self.root, "generic", payload, now=2), {})
        self.assertIn(
            "For the main session only.", handle(self.root, "generic", PROMPT, now=3)["context"]
        )

    def test_drop_seen_only_after_fit_and_no_revoked_delivery(self):
        directory = self.root / "drops" / "lab"
        directory.mkdir(parents=True)
        data = {
            "id": "one",
            "heading": "Results",
            "lines": ["Audio is clear."],
            "source_uri": "sample:private",
            "expires_at": 200,
        }
        path = directory / "ready.json"
        path.write_text(json.dumps(data))
        self.assertEqual(handle(self.root, "generic", PROMPT, now=1, budget=70), {})
        context = handle(self.root, "generic", PROMPT, now=2)["context"]
        self.assertIn("Audio is clear.", context)
        self.assertNotIn("sample:private", context)
        self.assertEqual(handle(self.root, "generic", PROMPT, now=3), {})
        path.write_text(json.dumps(dict(data, id="two", heading="New results")))
        self.store.revoke("lab", now=4)
        self.assertEqual(handle(self.root, "generic", PROMPT, now=5), {})

    def test_prompt_requires_a_topic_even_for_short_messages_and_chinese(self):
        self.store.record(
            SourceRecord(
                "notes",
                "two",
                1,
                "note",
                "[decision] 缓存失效 | 重建索引\n[decision] tile cache | Include the region.",
                "local:sample",
            )
        )
        prepare(self.store, now=2)
        for prompt in (
            "hi",
            "???",
            "What is the previous decision?",
            "unrelated",
            "Cacheable data",
        ):
            with self.subTest(prompt=prompt):
                payload = dict(PROMPT, session=prompt, prompt=prompt)
                self.assertEqual(handle(self.root, "generic", payload, now=3), {})
        match = dict(PROMPT, prompt="我想看看缓存失效怎么处理")
        output = handle(self.root, "generic", match, now=4)["context"]
        self.assertIn("重建索引", output)
        self.assertNotIn("tile cache", output)
        explicit = handle(self.root, "generic", PROMPT, topics=["region"], now=5)["context"]
        self.assertIn("tile cache", explicit)
