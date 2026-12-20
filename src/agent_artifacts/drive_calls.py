"""Google call log: failed, slow and repeated calls, per-request totals; files and accounts only as HMAC tags."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import threading
import time
from contextvars import ContextVar

log = logging.getLogger(__name__)
SLOW_SECONDS = 1.0
clock = time.monotonic
_REASON = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")


class Calls:
    """Google calls made while answering one HTTP request."""

    def __init__(self, secret: bytes) -> None:
        self._key = hmac.new(secret, b"agent-artifacts-drive-log", hashlib.sha256).digest()
        self._lock = threading.Lock()
        self.count = 0
        self.seconds = 0.0
        self.waited = 0.0
        self.queue = 0.0
        self.refused = False
        self.problem = False
        self._active = 0
        self._since = 0.0

    def tag(self, value: str | None) -> str:
        if value is None:
            return "-"
        return hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()[:10]

    def begin(self, now: float) -> None:
        with self._lock:
            if not self._active:
                self._since = now
            self._active += 1

    def add(self, seconds: float, problem: bool, now: float) -> None:
        with self._lock:
            self.count += 1
            self.seconds += seconds
            self.problem = self.problem or problem
            self._active -= 1
            if not self._active:
                self.waited += now - self._since

    def queued(self, seconds: float, *, refused: bool) -> None:
        with self._lock:
            self.queue += seconds
            self.refused = self.refused or refused
            self.problem = self.problem or refused or seconds > SLOW_SECONDS

    def server_timing(self) -> str:
        return f"drive;dur={round(self.waited * 1000)}"

    def summary(self, route: str, status: int | None) -> None:
        log.info(
            "drive request route=%s status=%s calls=%d ms=%d sum_ms=%d",
            route,
            status or "-",
            self.count,
            round(self.waited * 1000),
            round(self.seconds * 1000),
        )


current: ContextVar[Calls | None] = ContextVar("drive_calls", default=None)


class Call:
    """One Google request; the caller fills in status and reason as they become known."""

    def __init__(self, kind: str, ref: str | None = None, account: str | None = None) -> None:
        self.kind, self.ref, self.account = kind, ref, account
        self.status: int | None = None
        self.reason: str | None = None
        self.retried = False
        self.retry_after: float | None = None

    def __enter__(self) -> Call:
        self._started = clock()
        calls = current.get()
        if calls is not None:
            calls.begin(self._started)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        ended = clock()
        seconds = ended - self._started
        failed = exc_type is not None or self.status is None or not 200 <= self.status < 300
        slow = seconds > SLOW_SECONDS
        calls = current.get()
        if calls is not None:
            calls.add(seconds, failed or slow, ended)
        if not (failed or slow or self.retried):
            return
        reason = self.reason if self.reason and _REASON.fullmatch(self.reason) else None
        if reason is None and exc_type is not None and self.status is None:
            reason = exc_type.__name__
        log.warning(
            "drive call kind=%s ms=%d status=%s reason=%s retry=%s file=%s account=%s",
            self.kind,
            round(seconds * 1000),
            self.status or "-",
            reason or "-",
            "yes" if self.retried else "no",
            calls.tag(self.ref) if calls else "-",
            calls.tag(self.account) if calls else "-",
        )
