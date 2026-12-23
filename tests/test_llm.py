"""In-memory transport checks. No inference server, DNS or service commands."""

import json
import os
from datetime import datetime
from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from afterthought.downtime import is_downtime, sync_service
from afterthought.extract import extract
from afterthought.llm import complete_json, decide, evaluate_diff
from afterthought.providers import SourceRecord


def at(hour, minute=0):
    return datetime(2026, 7, 8, hour, minute).timestamp()


def completion(content='{"deliver":false}', *, finish="stop", **message):
    return json.dumps(
        {
            "choices": [
                {
                    "finish_reason": finish,
                    "message": {"role": "assistant", "content": content, **message},
                }
            ]
        }
    ).encode()


class Wire:
    """Capture the request below HTTPConnection and provide a synthetic reply."""

    def __init__(self, data, status=200):
        self.request = bytearray()
        self.response = BytesIO(
            f"HTTP/1.1 {status} Result\r\nContent-Length: {len(data)}\r\n"
            "Location: https://example.org/redirect\r\n\r\n".encode()
            + data
        )

    def sendall(self, data):
        self.request.extend(data)

    def setsockopt(self, *args):
        pass

    def makefile(self, mode):
        return self.response

    def close(self):
        pass


class ModelTests(TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "AFTERTHOUGHT_LLM_BASE_URL": "http://localhost:8080/v1/",
                    "AFTERTHOUGHT_LLM_MODEL": "fixture",
                    "HTTP_PROXY": "http://example.org",
                },
                clear=True,
            )
        )
        self.connect = self.enterContext(patch("socket.create_connection"))

    def respond(self, data, status=200):
        self.connect.return_value = wire = Wire(data, status)
        return wire

    def test_wire_format_redaction_and_classification(self):
        wire = self.respond(completion())
        os.environ["AFTERTHOUGHT_LLM_TIMEOUT"] = "1.5"
        key = uuid4().hex
        os.environ["AFTERTHOUGHT_LLM_API_KEY"] = key
        sensitive = uuid4().hex
        result = decide("Heartbeat stable, password" + "=" + sensitive)
        self.assertFalse(result.deliver)
        self.assertTrue(result.model_used)
        self.assertEqual(self.connect.call_args.args[:2], (("127.0.0.1", 8080), 1.5))
        header, body = wire.request.decode().split("\r\n\r\n")
        self.assertTrue(header.startswith("POST /v1/chat/completions HTTP/1.1"))
        self.assertIn("Authorization: Bearer " + key, header)
        self.assertNotIn(key, body)
        self.assertNotIn(sensitive, body)
        request = json.loads(body)
        self.assertEqual(request["model"], "fixture")
        self.assertFalse(request["stream"])
        self.assertIn("Heartbeat stable", request["messages"][1]["content"])
        self.respond(completion('{"deliver":true}'))
        kept = decide("例行汇报，运行正常")
        self.assertTrue(kept.deliver and kept.model_used)

    def test_loopback_and_explicit_completions_path(self):
        os.environ["AFTERTHOUGHT_LLM_BASE_URL"] = "http://[::1]:8081/api/v1/chat/completions"
        wire = self.respond(completion('{"entries":[]}'))
        self.assertEqual(complete_json("Return an object", "note"), {"entries": []})
        self.assertEqual(self.connect.call_args.args[0], ("::1", 8081))
        self.assertTrue(wire.request.startswith(b"POST /api/v1/chat/completions "))

    def test_background_extraction_needs_opt_in_and_verbatim_evidence(self):
        text = "Checking parser latency after the migration"
        row = SourceRecord("notes", "row", at(3), "note", text, "note:row")
        self.assertEqual(extract(row, now=at(4))[0].kind, "note")
        self.connect.assert_not_called()
        valid = {"kind": "investigate", "topic": "parser latency", "evidence": text}
        self.respond(completion(json.dumps(valid)))
        result = extract(row, now=at(4), use_model=True)[0]
        self.assertEqual((result.kind, result.topic), ("investigate", "parser latency"))
        for invalid in (
            dict(valid, kind="resolve"),
            dict(valid, topic="missing words"),
            dict(valid, evidence=text + " today"),
            dict(valid, extra=True),
        ):
            with self.subTest(invalid=invalid):
                self.respond(completion(json.dumps(invalid)))
                self.assertEqual(extract(row, now=at(4), use_model=True)[0].kind, "note")

    def test_missing_settings_and_oversized_input_are_offline(self):
        for missing in ("AFTERTHOUGHT_LLM_BASE_URL", "AFTERTHOUGHT_LLM_MODEL"):
            with patch.dict(os.environ, {missing: ""}):
                self.assertTrue(decide("heartbeat").deliver)
                self.assertIsNone(complete_json("summarize", "ok"))
        self.assertTrue(decide("heartbeat " + "x" * 8200).deliver)
        self.assertIsNone(complete_json("summarize", "字" * 3000))
        self.connect.assert_not_called()

    def test_refuse_unsafe_endpoints_and_bad_configuration(self):
        for url in (
            "https://example.org",
            "http://localhost.example.org",
            "file:///tmp",
            "http://192.0.2.1",
            "http://localhost?x",
            "http://localhost:65536",
            "http://[::]",
            "http://localhost#f",
            "http://guest@localhost",
            "http://[::1%25test]",
            "http://localhost/../api",
        ):
            with self.subTest(url=url), patch.dict(os.environ, {"AFTERTHOUGHT_LLM_BASE_URL": url}):
                self.assertIsNone(complete_json("classify", "ok"))
        for timeout in ("nan", "inf", "-1", "0", "1000", "invalid"):
            with patch.dict(os.environ, {"AFTERTHOUGHT_LLM_TIMEOUT": timeout}):
                self.assertTrue(decide("heartbeat").deliver)
        key_name = "AFTERTHOUGHT_LLM_API_KEY"
        with patch.dict(os.environ, {key_name: "a\nb"}):
            self.assertIsNone(complete_json("classify", "ok"))
        self.connect.assert_not_called()

    def test_network_errors_and_redirects_keep_the_message(self):
        for status in (301, 307, 429, 500):
            self.respond(completion(), status)
            self.assertTrue(decide("heartbeat").deliver)
            self.connect.assert_called_once()
            self.connect.reset_mock()
        self.connect.side_effect = TimeoutError("untrusted transport detail")
        result = decide("heartbeat")
        self.assertTrue(result.deliver)
        self.assertFalse(result.model_used)
        self.assertNotIn("untrusted", result.reason)
        self.connect.assert_called_once()

    def test_ambiguous_model_results_cannot_hide_a_message(self):
        for response in (
            b"{}",
            b"{",
            b"[]",
            b"\xff",
            b" " * 65536 + completion(),
            completion(finish="length"),
            completion(finish="content_filter"),
            completion(tool_calls=[{}]),
            completion(refusal="no"),
            completion(role="user"),
            completion(content=None),
            completion('{"deliver":true,"deliver":false}'),
            completion('{"deliver":false,"explanation":"extra"}'),
            completion('{"deliver":"false"}'),
            completion('{"deliver":0}'),
            completion('{"deliver":null}'),
            completion("false"),
            completion("[false]"),
            completion('for context: {"deliver":false}'),
        ):
            with self.subTest(response=response[:150]):
                self.respond(response)
                result = decide("routine report")
                self.assertTrue(result.deliver)
                self.assertFalse(result.model_used)

    def test_truncated_transport_cannot_hide_a_message_even_with_complete_json(self):
        wire = self.respond(completion())
        wire.response = BytesIO(
            b"HTTP/1.1 200 Result\r\nContent-Length: 5000\r\n\r\n" + completion()
        )
        self.assertTrue(decide("heartbeat").deliver)

    def test_direct_messages_and_critical_events_bypass_the_model(self):
        for message in (
            "A new way to index notes",
            "Heartbeat awaiting approval",
            "Heartbeat blocked",
            "Routine report: permission needed",
            "Routine check: exit code 9",
            "Heartbeat needs confirmation",
            "Periodic report awaiting authorization",
            "Heartbeat quota remaining 3%",
            "Hourly report: disk space low",
            "Heartbeat: can you check?",
            "心跳，待决策",
            "例行汇报，读写错误",
            "Heartbeat restored",
            "Periodic update: urgent",
        ):
            with self.subTest(message=message):
                self.assertTrue(decide(message).deliver)
        self.assertTrue(decide("Heartbeat failed", previous="Heartbeat failed").deliver)
        self.assertFalse(decide("Heartbeat\n", previous="Heartbeat").deliver)
        self.assertFalse(decide("  ").deliver)
        self.assertTrue(decide("Heartbeat 2", previous="Heartbeat 1").deliver)
        self.connect.assert_not_called()

    def test_downtime_and_invalid_windows_skip_every_model_call(self):
        for spec in ("23:30-06:00", "invalid", "00:00-00:00"):
            with patch.dict(os.environ, {"AFTERTHOUGHT_LLM_DOWNTIME": spec}):
                self.assertTrue(decide("heartbeat", now=at(1)).deliver)
                self.assertIsNone(complete_json("classify", "text", now=at(1)))
        self.connect.assert_not_called()
        os.environ["AFTERTHOUGHT_LLM_DOWNTIME"] = "23:30-06:00"
        self.respond(completion())
        self.assertFalse(decide("heartbeat", now=at(6)).deliver)


class SnapshotTests(TestCase):
    def test_quiet_drift_but_preserve_thresholds_and_other_changes(self):
        before = {"quota_pct": 16, "disk_free_gb": 26, "checked_at": 1, "failed_jobs": []}
        self.assertFalse(evaluate_diff(before, dict(before, quota_pct=18, checked_at=2)).deliver)
        for changes in (
            {"quota_pct": 19},
            {"quota_pct": 14},
            {"disk_free_gb": 24},
            {"failed_jobs": ["backup"]},
            {"online": True},
        ):
            current = dict(before, **changes)
            self.assertTrue(evaluate_diff(before, current).deliver)
            self.assertTrue(evaluate_diff(current, before).deliver)
        self.assertEqual(before["checked_at"], 1)
        self.assertTrue(evaluate_diff(before, before, min_disk_gb=30).deliver)

    def test_invalid_measurements_are_never_silenced(self):
        for value in (None, False, "12", -1, 120, 10**500, float("inf"), float("nan")):
            sample = {"quota_pct": value}
            with self.subTest(value=value):
                self.assertTrue(evaluate_diff(sample, sample).deliver)


class DowntimeTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, clear=True))

    def test_end_exclusive_local_windows_including_midnight(self):
        self.assertFalse(is_downtime(at(0)))
        os.environ["AFTERTHOUGHT_LLM_DOWNTIME"] = "23:30-06:00"
        self.assertFalse(is_downtime(at(23, 29)))
        self.assertTrue(is_downtime(at(23, 30)))
        self.assertTrue(is_downtime(at(0)))
        self.assertFalse(is_downtime(at(6)))
        os.environ["AFTERTHOUGHT_LLM_DOWNTIME"] = "09:00-12:30"
        self.assertFalse(is_downtime(at(8, 59)))
        self.assertTrue(is_downtime(at(12, 29)))
        self.assertFalse(is_downtime(at(12, 30)))

    def test_service_reconciliation_requires_opt_in_and_verified_transition(self):
        running = True

        def update(state):
            nonlocal running
            running = state

        def sync(hour, **kwargs):
            return sync_service(
                is_running=lambda: running,
                start=lambda: update(True),
                stop=lambda: update(False),
                now=at(hour),
                **kwargs,
            )

        self.assertEqual(sync(0, dry_run=False), "disabled")
        os.environ["AFTERTHOUGHT_LLM_DOWNTIME"] = "22:00-08:00"
        self.assertEqual(sync(0), "would_stop")
        self.assertTrue(running)
        self.assertEqual(sync(0, dry_run=False), "stopped")
        self.assertEqual(sync(7, dry_run=False), "unchanged")
        self.assertFalse(running)
        self.assertEqual(sync(8), "would_start")
        self.assertEqual(sync(8, dry_run=False), "started")
        self.assertTrue(running)
        with self.assertRaises(RuntimeError):
            sync_service(
                is_running=lambda: True, start=Mock(), stop=Mock(), now=at(0), dry_run=False
            )

    def test_no_commands_with_an_invalid_schedule_or_unknown_state(self):
        command = Mock()
        for spec in ("24:00-07:59", "08:50-09:60", "9-10", "00:00-00:00"):
            os.environ["AFTERTHOUGHT_LLM_DOWNTIME"] = spec
            with self.assertRaises(ValueError):
                sync_service(is_running=command, start=command, stop=command, dry_run=False)
        os.environ["AFTERTHOUGHT_LLM_DOWNTIME"] = "02:00-03:00"
        with self.assertRaises(RuntimeError):
            sync_service(is_running=lambda: None, start=command, stop=command, dry_run=False)
        command.assert_not_called()
