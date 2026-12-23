#!/usr/bin/env python3
"""Audit a checkout and its reachable Git history. No matched text is printed.

Extra literals are case-insensitive. Pass --extra repeatedly or supply
AFTERTHOUGHT_PRIVACY_EXTRA as newline-separated terms or a JSON string array.
Exit codes: 0 clean, 1 findings, 2 incomplete. This is a heuristic check,
not OCR or a substitute for reviewing assets and release contents.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import html
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import unicodedata
import zipfile
import zlib
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

# Avoid creating a bytecode file containing the local checkout path.
if __name__ == "__main__":
    sys.dont_write_bytecode = True
# Use the scanner's rules even when auditing a different checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "afterthought"))
from redact import ASSIGNMENT, CREDENTIAL_PATTERNS, EMAIL, PEM_HEADER, PERSONAL_PATH

ISSUE = re.compile(r"(?<!\w)(?!(?:UTF|ISO|SHA|RFC|CVE|IEEE|TLS|HTTP)-)[A-Z]{2}[A-Z0-9]{0,10}-\d+\b")
CATEGORIES = ("personal_path", "credential", "email", "issue_id", "archive_owner", "extra")
MAX_EXPANDED = 64 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n"
INLINE_PNG = re.compile(r"""data:image/png;base64,([^"')]+)""", re.IGNORECASE)


def fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def extra_terms(args: list[str]) -> tuple[str, ...]:
    env = os.environ.get("AFTERTHOUGHT_PRIVACY_EXTRA", "")
    values = json.loads(env) if env.lstrip().startswith("[") else env.splitlines()
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError
    return tuple({fold(v) for v in values + args if v.strip()})


def literal_value(value: str) -> bool:
    """Exclude placeholders, type annotations and common variable lookups."""
    if value in ("str", "bytes", "None", "True", "False"):
        return False
    if value.startswith(("os.environ", "os.getenv(", "self.", "env.get(", "field(")):
        return False
    plain = value.strip("'\" ")
    return plain not in ("", "Bearer", "Basic", "[redacted]") and not plain.startswith("$")


def matches(line: str, extra: tuple[str, ...]) -> Iterator[str]:
    if PERSONAL_PATH.search(line):
        yield "personal_path"
    if (
        PEM_HEADER.search(line)
        or any(p.search(line) for p in CREDENTIAL_PATTERNS)
        or any(literal_value(m["value"]) for m in ASSIGNMENT.finditer(line))
    ):
        yield "credential"
    if "@" in line and any(
        m[0].rsplit("@", 1)[1].lower() not in {"example.com", "example.net", "example.org"}
        for m in EMAIL.finditer(line)
    ):
        yield "email"
    if ISSUE.search(line):
        yield "issue_id"
    if extra:
        normalized = fold(line)
        if any(term in normalized for term in extra):
            yield "extra"


def inflate(data: bytes) -> bytes:
    decoder = zlib.decompressobj()
    result = decoder.decompress(data, 16 * 1024 * 1024)
    if not decoder.eof or decoder.unused_data:
        raise ValueError
    return result


def png_metadata(data: bytes) -> Iterator[bytes]:
    """Read PNG ancillary fields, including compressed text, but skip pixels."""
    pos = len(PNG)
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        kind = data[pos + 4 : pos + 8]
        end = pos + 8 + length
        crc = int.from_bytes(data[end : end + 4], "big")
        if end + 4 > len(data) or zlib.crc32(data[pos + 4 : end]) != crc:
            raise ValueError
        start = pos + 8
        pos = end + 4
        if kind == b"IEND":
            if length:
                raise ValueError
            yield data[pos:]
            return
        if kind in (b"IDAT", b"fdAT", b"IHDR", b"PLTE"):
            continue
        field = data[start:end]
        if kind in (b"zTXt", b"iCCP"):
            name, body = field.split(b"\0", 1)
            if not body.startswith(b"\0"):
                raise ValueError
            yield name
            yield inflate(body[1:])
        elif kind == b"iTXt":
            name, body = field.split(b"\0", 1)
            if body[:2] not in (b"\0\0", b"\1\0"):
                raise ValueError
            language, translated, text = body[2:].split(b"\0", 2)
            yield name + b"\n" + language + b"\n" + translated
            yield inflate(text) if body[0] else text
        else:
            yield field
    raise ValueError


def decode(field: bytes) -> Iterator[str]:
    text = field.decode("utf-8-sig", "replace")
    yield text
    if "\ufffd" in text:
        yield field.decode("latin1")
    if b"\0" in field or field.startswith((b"\xff\xfe", b"\xfe\xff")):
        for encoding in ("utf-16le", "utf-16be"):
            yield field.decode(encoding, "replace")


def readable(data: bytes) -> Iterator[str]:
    if data.startswith(PNG):
        for field in png_metadata(data):
            yield from decode(field)
        return
    for text in decode(data):
        if text.lstrip().startswith("<") and "<svg" in text:
            text = html.unescape(text)
            for match in INLINE_PNG.finditer(text):
                image = base64.b64decode("".join(match[1].split()), validate=True)
                if not image.startswith(PNG):
                    raise ValueError
                for field in png_metadata(image):
                    yield from decode(field)
            text = INLINE_PNG.sub("", text)
        yield text


class Audit:
    def __init__(self, extra: tuple[str, ...]):
        self.extra = extra
        self.counts: Counter[str] = Counter()

    def _zip(self, label: str, data: bytes, depth: int) -> None:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if (
                len(archive.filelist) > 10_000
                or sum(m.file_size for m in archive.filelist) > MAX_EXPANDED
            ):
                raise ValueError
            self._text(label, archive.comment)
            for i, member in enumerate(archive.filelist):
                location = f"{label} member {i}"
                self._text(location, member.filename.encode() + b"\n" + member.comment)
                self.scan(location, archive.read(member), depth + 1)

    def _tar(self, label: str, data: bytes, depth: int) -> None:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            total = 0
            for i, member in enumerate(archive):
                total += member.size
                if total > MAX_EXPANDED or i >= 10_000:
                    raise ValueError
                location = f"{label} member {i}"
                if (
                    member.uid
                    or member.gid
                    or member.uname not in ("", "root")
                    or member.gname not in ("", "root")
                ):
                    self.counts["archive_owner"] += 1
                    print(f"{location} archive_owner")
                fields = (
                    member.name,
                    member.linkname,
                    member.uname,
                    member.gname,
                    *member.pax_headers.keys(),
                    *member.pax_headers.values(),
                )
                self._text(location, "\n".join(fields).encode("utf-8", "surrogateescape"))
                if member.isfile():
                    handle = archive.extractfile(member)
                    if handle is None:
                        raise ValueError
                    with handle:
                        self.scan(location, handle.read(), depth + 1)

    def scan(self, label: str, data: bytes, depth: int = 0) -> None:
        """Read package members in memory, including metadata absent from a checkout."""
        if depth > 3:
            raise ValueError
        if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            self._zip(label, data, depth)
            return
        if data.startswith(b"\x1f\x8b"):
            # Scan the optional original filename and comment in the gzip header.
            if len(data) < 10:
                raise ValueError
            offset = 10
            if data[3] & 4:
                offset += 2 + int.from_bytes(data[10:12], "little")
            for flag in (8, 16):
                if data[3] & flag:
                    end = data.index(b"\0", offset)
                    self._text(label, data[offset:end])
                    offset = end + 1
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                data = stream.read(MAX_EXPANDED + 1)
            if len(data) > MAX_EXPANDED:
                raise ValueError
        if data[257:262] == b"ustar":
            self._tar(label, data, depth)
        else:
            self._text(label, data)

    def _text(self, label: str, data: bytes) -> None:
        for text in readable(data):
            for line_no, line in enumerate(text.splitlines(), 1):
                for category in matches(line, self.extra):
                    self.counts[category] += 1
                    print(f"{label}:{line_no} {category}")

    def worktree(self, root: Path) -> None:
        count = 0
        before = self.counts.total()

        def visit(directory: Path) -> None:
            nonlocal count
            for path in sorted(directory.iterdir()):
                if path == root / ".git":
                    continue
                name = path.relative_to(root).as_posix()
                private = any(matches(name, self.extra))
                label = f"path #{count + 1}" if private else f"file {json.dumps(name)}"
                if private:
                    self.scan(label, os.fsencode(name))
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    visit(path)
                    continue
                if stat.S_ISLNK(mode):
                    data = os.fsencode(os.readlink(path))
                elif stat.S_ISREG(mode):
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(fd, "rb") as f:
                        data = f.read()
                else:
                    raise ValueError
                self.scan(label, data)
                count += 1

        visit(root)
        print(f"worktree files={count} hits={self.counts.total() - before}")

    def history(self, root: Path) -> None:
        # Ignore repository overrides inherited from a parent process.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.pop("AFTERTHOUGHT_PRIVACY_EXTRA", None)
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_NO_LAZY_FETCH="1",
            GIT_ALLOW_PROTOCOL="",
            GIT_OPTIONAL_LOCKS="0",
            GIT_TERMINAL_PROMPT="0",
        )

        def git(*args: str, data: bytes = b"") -> bytes:
            return subprocess.run(
                ["git", "-c", "core.quotePath=false", "-c", "log.showSignature=false", *args],
                env=env,
                cwd=root,
                input=data,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
            ).stdout

        if (
            git("rev-parse", "--show-toplevel").rstrip(b"\n") != os.fsencode(root)
            or git("rev-parse", "--is-shallow-repository").strip() != b"false"
        ):
            raise ValueError
        ids = git("rev-list", "--all", "--objects", "--no-object-names")
        if not ids:
            raise ValueError
        before = self.counts.total()
        patches = git(
            "log",
            "--all",
            "-p",
            "-m",
            "--full-history",
            "--root",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--format=fuller",
        )
        self.scan("patch", patches)
        print(f"git log --all -p bytes={len(patches)} hits={self.counts.total() - before}")
        del patches

        # Binary files, metadata and unchanged context can be absent from patches.
        before = self.counts.total()
        self.scan("refs", git("for-each-ref", "--format=%(refname)"))
        stream = io.BytesIO(git("cat-file", "--batch", data=ids))
        blobs = 0
        for oid in ids.splitlines():
            actual, kind, size = stream.readline().split()
            contents = stream.read(int(size))
            if oid != actual or len(contents) != int(size) or stream.read(1) != b"\n":
                raise ValueError
            if kind in (b"blob", b"tag"):
                self.scan(f"{kind.decode()} {oid[:12].decode()}", contents)
                blobs += kind == b"blob"
        print(f"history blobs={blobs} hits={self.counts.total() - before}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("root", type=Path, nargs="?", default=Path.cwd())
    parser.add_argument("--extra", action="append", default=[], metavar="TERM")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--worktree-only", action="store_true", help="also works before the first commit"
    )
    group.add_argument("--history-only", action="store_true")
    args = parser.parse_args()
    stage = "configuration"
    try:
        root = args.root.resolve(strict=True)
        audit = Audit(extra_terms(args.extra))
        if not args.history_only:
            stage = "worktree"
            audit.worktree(root)
        if not args.worktree_only:
            stage = "history"
            audit.history(root)
    except (
        OSError,
        ValueError,
        EOFError,
        subprocess.CalledProcessError,
        zlib.error,
        RuntimeError,
        tarfile.TarError,
        zipfile.BadZipFile,
    ):
        print(
            f"Scan incomplete ({stage}). Check inputs, file access and full Git history.",
            file=sys.stderr,
        )
        return 2
    print(" ".join(f"{name}={audit.counts[name]}" for name in CATEGORIES))
    print(f"total hits={audit.counts.total()}")
    return int(bool(audit.counts))


if __name__ == "__main__":
    sys.exit(main())
