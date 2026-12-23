"""Cooldown compares the tail, while a new question or request always gets through."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .model import digest

COOLDOWN = 2 * 60 * 60
THRESHOLD = 0.98
_REQUEST = re.compile(
    r"\b(?:please|approve|approval|authorize|permission|decide|decision|confirm|"
    r"blocked|unblocked|need (?:you|your)|can you|could you)\b|"
    r"请|需(?:要)?(?:你)?(?:批准|授权|决定|确认)|已阻塞|解除阻塞|[?？]",
    re.IGNORECASE,
)


def tail(text: str) -> str:
    return re.sub(r"[\d\s\W_]+", "", text[-1200:].casefold())


def requests(text: str) -> set[str]:
    body = text[-1200:].casefold()
    return {
        digest(body[max(0, match.start() - 16) : match.end() + 48].strip())
        for match in _REQUEST.finditer(body)
    }


def similar(previous: str, current: str, *, threshold: float = THRESHOLD) -> bool:
    if requests(current) - requests(previous):
        return False
    a, b = tail(previous), tail(current)
    if not a or not b:
        return previous == current
    if a == b:
        return True
    # Trim common edges to avoid quadratic work on long repetitive status lines.
    if 2 * min(len(a), len(b)) < threshold * (len(a) + len(b)):
        return False
    left = 0
    while left < min(len(a), len(b)) and a[left] == b[left]:
        left += 1
    right = 0
    while right < min(len(a), len(b)) - left and a[-right - 1] == b[-right - 1]:
        right += 1
    matcher = SequenceMatcher(
        None, a[left : len(a) - right], b[left : len(b) - right], autojunk=False
    )
    matches = left + right + sum(block.size for block in matcher.get_matching_blocks())
    return 2 * matches >= threshold * (len(a) + len(b))


def fingerprint(text: str) -> str:
    return digest(tail(text) or text, sorted(requests(text)))
