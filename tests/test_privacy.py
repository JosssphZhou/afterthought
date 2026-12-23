"""Privacy checks use artificial text and disposable repositories only."""

from __future__ import annotations

import base64
import io
import json
import os
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from afterthought.redact import MASK, redact, redact_fields

SCANNER = Path(__file__).resolve().parents[1] / "scripts" / "privacy_scan.py"
EXTRA = "AFTERTHOUGHT_PRIVACY_EXTRA"
MARK = "SampleMarker"


def png(*fields: tuple[bytes, bytes]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + b"".join(chunk(*item) for item in fields)
        + chunk(b"IDAT", zlib.compress(b"\0RGB", 0))
        + chunk(b"IEND", b"")
    )


class RedactionTests(unittest.TestCase):
    def test_nested_sensitive_fields_are_masked_without_mutating_input(self):
        keys = ("apiKey", "service_secret", "password", "access_token", "Authorization", "Cookie")
        data = {key: {"labels": [MARK]} for key in keys}
        original = [data, (None, 2, False), {"token_count": 8}, "ordinary words"]
        result = redact_fields(original)
        self.assertEqual(result[0], dict.fromkeys(keys, MASK))
        self.assertEqual(result[1:], original[1:])
        self.assertIn(MARK, repr(original))
        self.assertNotIn(MARK, repr(result))

    def test_text_assignments_headers_and_multiline_keys(self):
        samples = [
            "Authorization" + ": Bearer " + MARK,
            "Cookie" + ": a=0; b=" + MARK,
            "https://" + "reader:" + MARK + "@example.org/path",
            "-----BEGIN " + "PRIVATE KEY-----\n" + MARK + "\n-----END PRIVATE KEY-----",
            "sk-" + MARK,
            "ghp_" + MARK,
            "AKIA" + "Y" * 16,
        ]
        for text in samples:
            with self.subTest(prefix=text[:3]):
                result = redact(text)
                self.assertIn(MASK, result)
                self.assertNotIn(MARK, result)
        for key in ("api-key", "APP_API_KEY", "session_token", "client_secret", "passwd"):
            for pair in (f"{key}={MARK}", json.dumps({key: "hidden " + MARK})):
                self.assertNotIn(MARK, redact(pair))
        self.assertEqual(redact("a regular message"), "a regular message")

    def test_personal_paths_and_email(self):
        for text in ("/" + "home/" + MARK, "C:\\" + "Users\\" + MARK, MARK + "@example.org"):
            self.assertNotIn(MARK, redact(text))

    def test_cli_arguments_and_truncated_log_records(self):
        for key in ("api-key", "session-token", "clientSecret", "serviceApiKey"):
            for text in (f"cmd --{key} {MARK}", f'{key}="{MARK}', f"{key}=sk-{MARK}"):
                result = redact(text)
                self.assertNotIn(MARK, result)
                self.assertEqual(redact(result), result)


class AuditTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name) / "checkout"
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != EXTRA}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for party in ("AUTHOR", "COMMITTER"):
            self.env[f"GIT_{party}_NAME"] = "Example Maintainers"
            self.env[f"GIT_{party}_EMAIL"] = "maintainers@example.com"
        self.git("init", "--template=", "-b", "main")
        (self.root / "guide").write_text("UTF-8 SHA-256 maintainer@example.com\n")
        self.commit("baseline")

    def git(self, *args: str):
        subprocess.run(["git", *args], cwd=self.root, env=self.env, capture_output=True, check=True)

    def commit(self, message: str):
        self.git("add", "-A")
        self.git("commit", "-m", message)

    def scan(self, *args: str, status: int, extra: str = "") -> str:
        result = subprocess.run(
            [sys.executable, "-B", str(SCANNER), *args],
            cwd=self.root,
            check=False,
            env={**self.env, EXTRA: extra},
            capture_output=True,
            text=True,
            timeout=15,
        )
        report = result.stdout + result.stderr
        self.assertNotIn(MARK.casefold(), report.casefold())
        self.assertEqual(result.returncode, status, report)
        return report

    def test_clean_checkout_and_generic_findings(self):
        self.assertIn("total hits=0", self.scan(status=0))
        rows = [
            "/" + "home/" + MARK,
            MARK + "@private.invalid",
            "ABC-" + "4567",
            "sk-" + MARK,
            "api-key" + "=" + MARK,
        ]
        (self.root / "notes").write_text("\n".join(rows))
        report = self.scan("--worktree-only", status=1)
        for category in ("personal_path", "email", "issue_id", "credential"):
            count = 2 if category == "credential" else 1
            self.assertIn(f"{category}={count}", report)

    def test_ignored_untracked_and_link_names_without_following_links(self):
        (self.root.parent / "outside").write_text(MARK)
        (self.root / "safe").symlink_to("../outside")
        self.scan("--extra", MARK, status=0)
        (self.root / ".gitignore").write_text("ignored\n")
        (self.root / "ignored").write_text(MARK.lower())
        (self.root / MARK).touch()
        (self.root / "target").symlink_to(MARK.upper())
        report = self.scan("--extra", "another", "--extra", MARK, status=1)
        self.assertIn("worktree files=6 hits=3", report)

    def test_deleted_lines_and_author_and_committer_on_other_branch(self):
        self.git("switch", "-c", "side")
        self.env["GIT_AUTHOR_NAME"] = MARK + "Author"
        self.env["GIT_COMMITTER_NAME"] = MARK + "Committer"
        path = self.root / "notes"
        path.write_text(MARK + "Line")
        self.commit(MARK + "Message")
        path.unlink()
        self.commit("delete note")
        self.git("switch", "main")
        report = self.scan(status=1, extra=json.dumps([MARK.lower()]))
        self.assertIn("worktree files=1 hits=0", report)
        self.assertIn("history blobs=2 hits=1", report)
        self.assertGreaterEqual(report.count("patch:"), 7)

    def test_merge_only_change_is_scanned_against_both_parents(self):
        self.git("switch", "-c", "side")
        (self.root / "side").write_text("first")
        self.commit("side change")
        self.git("switch", "main")
        (self.root / "main").write_text("second")
        self.commit("main change")
        self.git("merge", "--no-ff", "--no-commit", "side")
        (self.root / "combined").write_text(MARK)
        self.commit("merge branches")
        report = self.scan("--history-only", status=1, extra=MARK)
        self.assertEqual(report.count("patch:"), 2)
        self.assertIn("history blobs=4 hits=1", report)

    def test_compressed_png_metadata_in_deleted_binary_blob(self):
        path = self.root / "art.png"
        path.write_bytes(png((b"zTXt", b"Author\0\0" + zlib.compress(MARK.encode()))))
        self.commit("add a picture")
        path.unlink()
        self.commit("remove picture")
        report = self.scan(status=1, extra="other\n" + MARK)
        self.assertIn("history blobs=2 hits=1", report)
        self.assertIn("total hits=1", report)

    def test_image_metadata_and_svg_entities_but_no_pixel_matches(self):
        path = self.root / "art.png"
        path.write_bytes(png())
        self.scan("--worktree-only", "--extra", "RGB", status=0)
        path.write_bytes(
            png(
                (b"tEXt", b"Notes\0" + MARK.encode()),
                (b"iTXt", b"Notes\0\1\0en\0\0" + zlib.compress(MARK.encode())),
            )
        )
        encoded = "".join(f"&#{ord(c)};" for c in MARK)
        (self.root / "art.svg").write_text(f"<svg><title>{encoded}</title></svg>")
        self.assertIn("extra=3", self.scan("--worktree-only", status=1, extra=MARK))

    def test_image_embedded_inside_svg(self):
        image = png((b"zTXt", b"Notes\0\0" + zlib.compress(MARK.encode())))
        url = "data:image/png;base64," + base64.b64encode(image).decode()
        (self.root / "art.svg").write_text(f'<svg><image href="{url}"/></svg>')
        self.assertIn("extra=1", self.scan("--worktree-only", status=1, extra=MARK))

    def test_release_archives_check_ownership_names_and_nested_payloads(self):
        source = self.root / "example.tar.gz"
        with tarfile.open(source, "w:gz") as archive:
            info = tarfile.TarInfo("neutral/file")
            info.uid = 501
            info.uname = MARK
            info.size = 2
            archive.addfile(info, io.BytesIO(b"ok"))
        self.assertIn("archive_owner=1", self.scan("--worktree-only", status=1))
        report = self.scan("--worktree-only", status=1, extra=MARK)
        self.assertIn("extra=1", report)
        source.unlink()
        with zipfile.ZipFile(
            self.root / "example.whl", "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            archive.comment = MARK.encode()
            archive.writestr(MARK + ".txt", MARK)
            archive.writestr("sample.png", png((b"tEXt", b"Notes\0" + MARK.encode())))
        report = self.scan("--worktree-only", status=1, extra=MARK)
        self.assertIn("extra=4", report)

    def test_invalid_release_archive_returns_incomplete(self):
        (self.root / "example.whl").write_bytes(b"PK\x03\x04truncated")
        self.scan("--worktree-only", status=2)

    def test_fail_closed_for_invalid_input_and_partial_scans(self):
        self.scan(status=2, extra="[")
        (self.root / "broken").write_bytes(png()[:-1])
        self.scan("--worktree-only", status=2)
        self.root = self.root.parent
        self.scan("--history-only", status=2)


if __name__ == "__main__":
    unittest.main()
