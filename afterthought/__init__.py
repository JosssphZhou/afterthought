"""Local background memory for coding agents."""

from .providers import (
    DigestDropProvider,
    EventSourceProvider,
    FileDigestDropProvider,
    FileFlagProbe,
    GitActivityProvider,
    MarkdownNotesProvider,
    PresenceProbe,
    SourceRecord,
    TranscriptJsonlProvider,
)
from .store import Store, ingest

__all__ = [
    "DigestDropProvider",
    "EventSourceProvider",
    "FileDigestDropProvider",
    "FileFlagProbe",
    "GitActivityProvider",
    "MarkdownNotesProvider",
    "PresenceProbe",
    "SourceRecord",
    "Store",
    "TranscriptJsonlProvider",
    "ingest",
]
