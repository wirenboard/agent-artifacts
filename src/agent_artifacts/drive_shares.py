"""Places for Drive work on the event loop: a share for each person or agent within one limit for the server."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Hashable
from contextlib import asynccontextmanager

import anyio

from . import drive_calls
from .drive_storage import DriveTransientError

TOTAL = 32
AGENTS = TOTAL // 2
BACKGROUND = 4
SHARE = 6
RESERVE = 8
WAITING = 64
WAIT_SECONDS = 10.0


class DriveBusyError(DriveTransientError):
    """The caller's share of Drive work stayed full for as long as it may wait."""


class _Waiter:
    def __init__(self, owner: Hashable | None, agent: bool, background: bool) -> None:
        self.owner, self.agent, self.background = owner, agent, background
        self.given = anyio.Event()


class _Owner:
    def __init__(self) -> None:
        self.active = 0
        self.waiting = 0


class DriveShares:
    """`share` places sure for each owner, more only while `reserve` stay free; waiters woken in arrival order."""

    def __init__(
        self,
        *,
        total: int = TOTAL,
        agents: int = AGENTS,
        background: int = BACKGROUND,
        share: int = SHARE,
        reserve: int = RESERVE,
        waiting: int = WAITING,
        wait_seconds: float = WAIT_SECONDS,
    ) -> None:
        self._total, self._agents, self._background = total, agents, background
        self._share, self._reserve, self._waiting, self._wait = share, reserve, waiting, wait_seconds
        self._active = self._active_agents = self._active_background = 0
        self._owners: dict[Hashable, _Owner] = {}
        self._queue: list[_Waiter] = []

    @asynccontextmanager
    async def place(
        self,
        owner: Hashable | None,
        *,
        deadline: float | None = None,
        wait: bool = True,
        agent: bool = False,
        background: bool = False,
    ) -> AsyncIterator[None]:
        calls = drive_calls.current.get()
        started = time.monotonic()
        waiter = _Waiter(owner, agent, background)
        refused = False
        try:
            await self._admit(waiter, wait=wait, deadline=deadline)
        except DriveBusyError:
            refused = True
            raise
        finally:
            if calls is not None:
                calls.queued(time.monotonic() - started, refused=refused)
        try:
            yield
        finally:
            self._give_back(waiter)

    async def _admit(self, waiter: _Waiter, *, wait: bool, deadline: float | None) -> None:
        held = self._owner(waiter.owner)
        if held is not None and held.waiting >= self._waiting:
            self._forget(waiter.owner)
            raise DriveBusyError("too much Drive work waits for this account")
        self._queue.append(waiter)
        if held is not None:
            held.waiting += 1
        self._serve()
        if waiter.given.is_set():
            return
        until = time.monotonic() + self._wait if deadline is None else min(deadline, time.monotonic() + self._wait)
        try:
            if not wait:
                raise DriveBusyError("this account's share of Drive work is in use")
            with anyio.move_on_after(until - time.monotonic()):
                await waiter.given.wait()
            if not waiter.given.is_set():
                raise DriveBusyError("this account's share of Drive work stayed in use")
        except BaseException:
            if waiter.given.is_set():
                self._give_back(waiter)
            else:
                self._leave(waiter)
            raise

    def _owner(self, owner: Hashable | None) -> _Owner | None:
        if owner is None:
            return None
        return self._owners.setdefault(owner, _Owner())

    def _forget(self, owner: Hashable | None) -> None:
        held = self._owners.get(owner)
        if held is not None and not held.active and not held.waiting:
            del self._owners[owner]

    def _fits(self, waiter: _Waiter) -> bool:
        if self._active >= self._total:
            return False
        if waiter.agent and self._active_agents >= self._agents:
            return False
        if waiter.background and self._active_background >= self._background:
            return False
        held = self._owners.get(waiter.owner)
        return held is None or held.active < self._share or self._total - self._active > self._reserve

    def _serve(self) -> None:
        blocked: set[Hashable] = set()
        for waiter in list(self._queue):
            if waiter.owner is not None and waiter.owner in blocked:
                continue
            if not self._fits(waiter):
                if waiter.owner is not None:
                    blocked.add(waiter.owner)
                continue
            self._queue.remove(waiter)
            self._active += 1
            self._active_agents += waiter.agent
            self._active_background += waiter.background
            held = self._owners.get(waiter.owner)
            if held is not None:
                held.waiting -= 1
                held.active += 1
            waiter.given.set()

    def _leave(self, waiter: _Waiter) -> None:
        self._queue.remove(waiter)
        held = self._owners.get(waiter.owner)
        if held is not None:
            held.waiting -= 1
            self._forget(waiter.owner)
        self._serve()

    def _give_back(self, waiter: _Waiter) -> None:
        self._active -= 1
        self._active_agents -= waiter.agent
        self._active_background -= waiter.background
        held = self._owners.get(waiter.owner)
        if held is not None:
            held.active -= 1
            self._forget(waiter.owner)
        self._serve()
