import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from afterthought import SourceRecord, Store, feedback, premise, repeat, revisit
from afterthought.extract import extract
from afterthought.model import Observation, group_by_topic
from afterthought.prebrief import HOT_CHARS, HOT_ITEMS, prepare, read_delta


def signal(kind, at, topic="preview", summary="", **details):
    return Observation(str(at), at, kind, topic, summary or topic, details)


def evaluate(module, *events):
    grouped = group_by_topic(list(events))
    return module.evaluate(grouped["preview"], grouped)


class DetectorTests(unittest.TestCase):
    def test_independent_work_and_rework_do_not_count_retellings(self):
        for kind in ("investigate", "rework", "work"):
            events = [
                signal(kind, 1, occurrence="case-a"),
                signal(kind, 2, retelling=True),
                signal(kind, 6000, occurrence="case-a"),
                signal(kind, 6500, occurrence="case-b"),
            ]
            (pattern,) = repeat.patterns(events[::-1])
            self.assertEqual(pattern.mentions, 4)
            self.assertEqual(len(pattern.unresolved), 2)
            (item,) = repeat.evaluate(events)
            self.assertTrue(item.ready)
            self.assertEqual(item.refs, ("1", "6500"))
            self.assertFalse(repeat.evaluate([signal(kind, 1), signal(kind, 100)])[0].ready)

    def test_resolution_counterevidence_and_late_retelling(self):
        events = [
            signal("rework", 1, occurrence="first"),
            signal("rework", 6000),
            signal("counterexample", 7000),
        ]
        self.assertEqual(repeat.evaluate(events)[0].reason, "counterexample")
        events.extend([signal("resolve", 8000), signal("rework", 12000, occurrence="first")])
        self.assertEqual(repeat.evaluate(events), [])
        events.append(signal("rework", 18000))
        self.assertFalse(repeat.evaluate(events)[0].ready)
        events.append(signal("rework", 24000))
        self.assertEqual(repeat.evaluate(events)[0].refs, ("18000", "24000"))

    def test_revisit_requires_new_comparable_evidence_and_a_decision(self):
        bounds = {"metric": "latency", "unit": "ms", "context": "laptop"}
        idea = signal("defer", 5, requires="renderer", **bounds, value=80, op="<=")
        event = signal("capability", 7, topic="renderer", **bounds, value=72)
        self.assertTrue(evaluate(revisit, event, idea)[0].ready)
        self.assertEqual(evaluate(revisit, idea, signal("capability", 4, topic="renderer")), [])
        self.assertEqual(evaluate(revisit, idea, signal("capability", 6, topic="unrelated")), [])
        self.assertEqual(evaluate(revisit, idea, event, signal("resolve", 8)), [])
        for changes, expected in (
            ({"context": "desktop"}, "incomparable"),
            ({"unit": "seconds"}, "incomparable"),
            ({"metric": "battery"}, "incomparable"),
            ({"value": 81}, "threshold_not_met"),
            ({"verified": False}, "unverified"),
        ):
            update = signal("capability", 8, "renderer", **{**bounds, "value": 72, **changes})
            self.assertEqual(evaluate(revisit, idea, update)[0].reason, expected)
        self.assertEqual(revisit.compare(idea, signal("capability", 8)), "missing_context")
        self.assertEqual(
            revisit.compare(signal("defer", 1, source_kind="speculation"), event), "not_a_decision"
        )

    def test_announcement_replay_cannot_override_counterexample(self):
        events = [
            signal("defer", 1),
            signal("capability", 2, announcement="release"),
            signal("counterexample", 3),
            signal("capability", 4, announcement="release"),
        ]
        self.assertEqual(evaluate(revisit, *events)[0].reason, "counterexample")
        events.append(signal("capability", 5, announcement="new-release"))
        self.assertTrue(evaluate(revisit, *events)[0].ready)

    def test_assumption_gaps_and_explicit_unblock(self):
        assumption = signal("assume", 5, value="online")
        self.assertIn("no confirmed fact", evaluate(premise, assumption)[0].text)
        fact = signal("fact", 4, value="offline")
        (gap,) = evaluate(premise, fact, assumption)
        self.assertEqual(gap.refs, ("5", "4"))
        self.assertEqual(evaluate(premise, assumption, fact, signal("fact", 6, value="online")), [])
        waiting = signal("wait", 5, requires="access")
        self.assertEqual(evaluate(premise, waiting, signal("unblock", 4, "access")), [])
        self.assertEqual(evaluate(premise, waiting, signal("unblock", 6, "other")), [])
        freed = signal("unblock", 6, "access")
        self.assertEqual(evaluate(premise, waiting, freed)[0].refs, ("5", "6"))
        self.assertFalse(evaluate(premise, waiting, freed, signal("block", 7, "access"))[0].ready)
        self.assertEqual(evaluate(premise, waiting, freed, signal("resolve", 7)), [])

    def test_tagged_plain_and_structured_text(self):
        data = SourceRecord(
            "log",
            "item",
            100,
            "chat",
            "Investigating audio\n再次排查 图像\n[rework] sync | Older delay\nFixed cache?",
            "local:x",
        )
        rows = extract(data, now=200)
        self.assertEqual([r.topic for r in rows], ["audio", "图像", "sync"])
        self.assertEqual([r.kind for r in rows], ["investigate", "investigate", "rework"])
        self.assertEqual(len({r.ref for r in rows}), 3)
        odd = SourceRecord(
            "log",
            "two",
            200,
            "note",
            "A limit",
            "local:y",
            metadata={"kind": "defer", "topic": "batch", "value": 10**500},
        )
        self.assertTrue(extract(odd, now=201)[0].details["invalid_value"])


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Store(self.root)

    def add(self, at, body, *, project="default", source="log"):
        self.store.record(SourceRecord(source, str(at), at, "chat", body, "note:x", project))

    def test_plain_notes_can_link_constraints_across_topics(self):
        self.add(1, "Deferred offline maps until local tiles are available.")
        self.add(2, "暂缓 离线预览，等渲染器就绪。")
        self.add(3, "I investigated the cache misses.")
        self.add(4, "Now available: local tiles")
        self.add(5, "现已支持 渲染器")
        self.add(4000, "Investigating cache misses again")
        self.assertCountEqual(
            [(r.kind, r.topic) for r in prepare(self.store, now=5000).items],
            [("revisit", "offline maps"), ("revisit", "离线预览"), ("repeat", "cache misses")],
        )

    def test_expiry_seen_topics_budget_and_new_event_invalidation(self):
        self.add(1, "[decision] transport | Keep the line format.")
        self.add(2, "[assume] retry")
        pack = prepare(self.store, now=3, ttl=50)
        self.assertEqual(len(pack.items), 2)
        (item,) = read_delta(self.root, topics=["retry"], now=4)
        (other,) = read_delta(self.root, delivered_ids=[item.content_id], now=5)
        self.assertEqual(other.topic, "transport")
        self.assertEqual(read_delta(self.root, budget=3, now=4), ())
        self.assertEqual(read_delta(self.root, topics=["unrelated"], now=5), ())
        self.assertEqual(read_delta(self.root, now=53), ())
        self.assertEqual(read_delta(self.root, now=2), ())
        self.add(6, "[fact] retry")
        self.assertEqual(read_delta(self.root, now=7), ())
        self.assertEqual(len(prepare(self.store, now=8).items), 1)
        with self.store.read() as db:
            self.assertIn("retired", [r[0] for r in db.execute("SELECT current FROM transitions")])
        with self.assertRaises(ValueError):
            prepare(self.store, ttl=43201)

    def test_stale_snapshot_cannot_publish_after_revocation_or_feedback(self):
        from afterthought import prebrief

        self.add(1, "[commitment] retry")
        analyze = prebrief.project_candidates

        def revoke(*args, **kwargs):
            self.store.revoke("log", now=3)
            return analyze(*args, **kwargs)

        with patch.object(prebrief, "project_candidates", side_effect=revoke):
            self.assertEqual(prepare(self.store, now=2).status, "stale")
        self.assertFalse(read_delta(self.root, now=4))
        self.add(5, "[decision] format", source="other")

        def change(*args, **kwargs):
            feedback.record(self.store, "format", "reject", now=7, project="*")
            return analyze(*args, **kwargs)

        with patch.object(prebrief, "project_candidates", side_effect=change):
            self.assertEqual(prepare(self.store, now=6).status, "stale")
        self.assertFalse(prepare(self.store, now=8).items)

    def test_feedback_history_suppression_reopening_and_correction(self):
        self.add(1, "[decision] retry")
        (initial,) = prepare(self.store, now=2).items
        feedback.record(self.store, "Retry", "accept", now=3)
        self.assertGreater(prepare(self.store, now=4).items[0].priority, initial.priority)
        feedback.record(self.store, "retry", "ignore", now=5)
        self.assertFalse(read_delta(self.root, now=6))
        self.assertEqual(prepare(self.store, now=10).items, ())
        self.assertTrue(prepare(self.store, now=7205).items)
        feedback.record(self.store, "retry", "ignore", now=7210)
        self.assertFalse(prepare(self.store, now=15000).items)
        feedback.record(self.store, "retry", "reject", now=16000)
        feedback.record(self.store, "retry", "accept", now=17000)
        self.assertFalse(prepare(self.store, now=18000).items)
        feedback.record(self.store, "retry", "reopen", now=19000)
        self.assertTrue(prepare(self.store, now=20000).items)
        feedback.record(self.store, "retry", "defer", now=21000, until=21030)
        self.assertFalse(prepare(self.store, now=21001).items)
        self.assertTrue(prepare(self.store, now=21030).items)
        with self.assertRaises(ValueError):
            feedback.record(self.store, "other", "correct", evidence_ref=initial.refs[0])
        feedback.record(self.store, "retry", "correct", now=21031, evidence_ref=initial.refs[0])
        self.assertFalse(prepare(self.store, now=21032).items)
        self.add(21033, "[decision] retry | New direction")
        self.assertTrue(prepare(self.store, now=21034).items)

    def test_global_feedback_invalidates_all_projects(self):
        for number, project in enumerate(("first", "second")):
            self.add(number, "[decision] retries", project=project)
            self.assertTrue(prepare(self.store, project, now=5).items)
        feedback.record(self.store, "retries", "resolve", project="*", now=6)
        for project in ("first", "second"):
            self.assertFalse(read_delta(self.root, project, now=7))
            self.assertFalse(prepare(self.store, project, now=8).items)

    def test_bounded_hot_set_and_read_budget(self):
        for i in range(6):
            self.add(
                i,
                f"[decision] choice{i}\n[assume] device{i}\n[commitment] job{i}\n[routine] update{i}",
            )
        items = prepare(self.store, now=10).items
        self.assertEqual(len(items), HOT_ITEMS)
        self.assertLessEqual(len("\n".join(r.text for r in items)), HOT_CHARS)
        self.assertEqual(len(read_delta(self.root, now=11)), 4)
        self.assertEqual(read_delta(self.root, now=11, budget=1), ())

    def test_model_can_only_quiet_routine_signals(self):
        self.add(1, "[routine] Heartbeat | Idle\n[commitment] verify audio")
        with patch("afterthought.llm.complete_json", return_value={"deliver": False}) as model:
            self.assertEqual(len(prepare(self.store, now=2).items), 2)
            model.assert_not_called()
            items = prepare(self.store, now=3, denoise=True).items
            self.assertEqual([row.kind for row in items], ["commitment"])
            model.assert_called_once()
        with self.store.read() as db:
            self.assertEqual(
                db.execute("SELECT reason FROM evaluations WHERE kind='routine'").fetchone()[0],
                "model_quiet",
            )

    def test_changed_routine_bypasses_model_and_unchanged_stays_quiet(self):
        self.add(1, "[routine] heartbeat | First sample")
        self.add(2, "[routine] heartbeat | A new metric")
        with patch("afterthought.llm.complete_json", return_value={"deliver": False}) as model:
            self.assertTrue(prepare(self.store, now=3, denoise=True).items)
            self.add(4, "[routine] heartbeat | A new metric")
            self.assertFalse(prepare(self.store, now=5, denoise=True).items)
            self.add(6, "[routine] heartbeat | Needs approval")
            self.add(7, "[routine] heartbeat | Needs approval")
            self.assertTrue(prepare(self.store, now=8, denoise=True).items)
            model.assert_not_called()

    def test_stop_between_denoising_requests_on_pause_revoke_or_new_prompt(self):
        from afterthought.hooks import handle

        for action in ("pause", "revoke", "prompt"):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as root:
                store = Store(root)
                body = "[routine] Heartbeat alpha | Idle\n[routine] Heartbeat beta | Normal"
                store.record(SourceRecord("feed", "one", 1, "note", body, "local:one"))

                def interrupt(*args, action=action, store=store, **kwargs):
                    if action == "pause":
                        store.set_paused(True, now=2)
                    elif action == "revoke":
                        store.revoke("feed", now=2)
                    else:
                        handle(store.root, "generic", {"event": "prompt", "session": "one"}, now=2)
                    return {"deliver": False}

                with patch("afterthought.llm.complete_json", side_effect=interrupt) as model:
                    pack = prepare(store, now=2, denoise=True)
                self.assertIn(pack.status, ("busy", "stale", "paused"))
                self.assertEqual(store.status()["prebrief_packs"], 0)
                self.assertEqual(model.call_count, 1)

    def test_downtime_can_begin_partway_through_one_brief(self):
        self.add(1, "[routine] Heartbeat alpha | Idle\n[routine] Heartbeat beta | Normal")
        clock = [datetime(2026, 7, 8, 10, 59, 59).timestamp()]

        def send(*args):
            clock[0] += 1
            raise TimeoutError

        settings = {
            "AFTERTHOUGHT_LLM_DOWNTIME": "11:00-12:00",
            "AFTERTHOUGHT_LLM_MODEL": "fixture",
            "AFTERTHOUGHT_LLM_BASE_URL": "http://localhost:8080",
        }
        with (
            patch.dict(os.environ, settings, clear=True),
            patch("afterthought.prebrief.time.time", side_effect=lambda: clock[0]),
            patch("afterthought.llm._post", side_effect=send) as model,
        ):
            pack = prepare(self.store, denoise=True)
        self.assertEqual(pack.status, "prepared")
        self.assertEqual(len(pack.items), 2)
        self.assertEqual(model.call_count, 1)
