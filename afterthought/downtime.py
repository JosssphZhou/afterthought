"""Local wall-clock windows and optional service-manager integration."""

import os
import re
from collections.abc import Callable
from datetime import datetime, time


def _window(now: float | None) -> bool | None:
    """Return None when scheduling is disabled, otherwise whether to pause."""
    value = os.getenv("AFTERTHOUGHT_LLM_DOWNTIME", "").strip()
    if not value:
        return None
    clock_format = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
    if not re.fullmatch(f"{clock_format}-{clock_format}", value):
        raise ValueError("Expected a local HH:MM-HH:MM window")
    start, end = map(time.fromisoformat, value.split("-"))
    if start == end:
        raise ValueError("Downtime must have distinct start and end times")
    moment = datetime.now() if now is None else datetime.fromtimestamp(now)
    clock = moment.time()
    if start < end:
        return start <= clock < end
    return clock >= start or clock < end


def is_downtime(now: float | None = None) -> bool:
    """Test a Unix timestamp in local time. Invalid configuration raises ValueError."""
    return _window(now) is True


def sync_service(
    *,
    is_running: Callable[[], bool],
    start: Callable[[], None],
    stop: Callable[[], None],
    now: float | None = None,
    dry_run: bool = True,
) -> str:
    """Reconcile an explicitly managed service, verifying its state after a change.

    The caller owns the service and schedules this function. Callbacks should
    wait for the transition to complete and raise on failure.
    """
    paused = _window(now)
    if paused is None:
        return "disabled"
    running = is_running()
    if type(running) is not bool:
        raise RuntimeError("Unknown service state")
    desired = not paused
    if running == desired:
        return "unchanged"
    if dry_run:
        return "would_start" if desired else "would_stop"
    if desired:
        start()
    else:
        stop()
    if is_running() is not desired:
        raise RuntimeError("Service did not reach the requested state")
    return "started" if desired else "stopped"
