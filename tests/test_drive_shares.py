"""Drive work of each person or agent has its own share of one limit for the server, without threads."""

import time

import anyio
import pytest

import agent_artifacts.drive_calls as drive_calls
from agent_artifacts.drive_shares import DriveBusyError, DriveShares


def deadline(seconds=10.0):
    return time.monotonic() + seconds


class Held:
    """Places taken and kept until `release` is set; `done` records who got through, in order."""

    def __init__(self, shares):
        self.shares, self.release, self.done = shares, anyio.Event(), []

    async def take(self, owner, name=None, *, task_status=anyio.TASK_STATUS_IGNORED, **kwargs):
        kwargs.setdefault("deadline", deadline())
        async with self.shares.place(owner, **kwargs):
            self.done.append(name or owner)
            task_status.started()
            await self.release.wait()

    async def hold(self, group, owner, count=1, **kwargs):
        for _ in range(count):
            await group.start(lambda task_status: self.take(owner, task_status=task_status, **kwargs))


async def settle():
    for _ in range(5):
        await anyio.sleep(0)


def test_an_owner_over_its_share_waits_while_another_owner_goes_ahead():
    async def scenario():
        shares = DriveShares(share=2, total=3, reserve=1)
        held, calls = Held(shares), drive_calls.Calls(b"secret")
        async with anyio.create_task_group() as group:
            await held.hold(group, "a", 2)
            token = drive_calls.current.set(calls)
            try:
                group.start_soon(held.take, "a", "third")
            finally:
                drive_calls.current.reset(token)
            async with shares.place("b", deadline=deadline()):
                pass
            await anyio.sleep(0.2)
            assert "third" not in held.done
            held.release.set()
        assert held.done == ["a", "a", "third"]
        assert 0.2 <= calls.queue < 1 and not calls.refused
        assert not shares._owners

    anyio.run(scenario)


def test_the_server_limit_holds_across_owners():
    async def scenario():
        shares = DriveShares(total=2)
        held = Held(shares)
        async with anyio.create_task_group() as group:
            await held.hold(group, "a")
            await held.hold(group, "b")
            group.start_soon(held.take, "c")
            await anyio.sleep(0.2)
            assert "c" not in held.done
            held.release.set()
        assert held.done[-1] == "c"

    anyio.run(scenario)


@pytest.mark.parametrize("how", ["wait limit", "deadline", "no wait", "too many waiting"])
def test_work_that_cannot_get_a_place_is_refused_and_logged(how):
    async def scenario():
        shares = DriveShares(share=1, total=2, reserve=1, waiting=1, wait_seconds=0.2)
        held, calls = Held(shares), drive_calls.Calls(b"secret")
        kwargs = {
            "wait limit": {"deadline": deadline()},
            "deadline": {"deadline": deadline(0.1)},
            "no wait": {"deadline": deadline(), "wait": False},
            "too many waiting": {"deadline": deadline()},
        }[how]
        async with anyio.create_task_group() as group:
            await held.hold(group, "a")
            if how == "too many waiting":
                group.start_soon(held.take, "a", "waiting")
                await settle()
            token = drive_calls.current.set(calls)
            started = time.monotonic()
            try:
                with pytest.raises(DriveBusyError):
                    async with shares.place("a", **kwargs):
                        pytest.fail("work ran without a place")
            finally:
                drive_calls.current.reset(token)
            waited = time.monotonic() - started
            held.release.set()
        assert waited < (0.05 if how in ("no wait", "too many waiting") else 0.5)
        assert abs(calls.queue - waited) < 0.05
        assert calls.refused and calls.problem
        assert not shares._owners

    anyio.run(scenario)


def test_a_freed_place_wakes_the_waiter_without_polling():
    async def scenario():
        shares = DriveShares(share=1, total=2, reserve=1)
        first, held = Held(shares), Held(shares)
        async with anyio.create_task_group() as group:
            await first.hold(group, "a")
            group.start_soon(held.take, "a", "next")
            await settle()
            first.release.set()
            await settle()
            assert held.done == ["next"]
            held.release.set()

    anyio.run(scenario)


def test_waiters_of_one_owner_get_places_in_the_order_they_came():
    async def scenario():
        shares = DriveShares(share=1, total=2, reserve=1)
        first, later = Held(shares), Held(shares)
        async with anyio.create_task_group() as group:
            await first.hold(group, "a")
            for name in ("1", "2", "3"):
                group.start_soon(later.take, "a", name)
                await settle()
            first.release.set()
            await anyio.sleep(0.05)
            later.release.set()
        assert later.done == ["1", "2", "3"]

    anyio.run(scenario)


@pytest.mark.parametrize("when", ["waiting", "holding"])
def test_a_cancelled_request_gives_its_place_back(when):
    async def scenario():
        shares = DriveShares(share=1, total=2, reserve=1)
        held, gone = Held(shares), Held(shares)
        async with anyio.create_task_group() as group:
            if when == "waiting":
                await held.hold(group, "a")
                async with anyio.create_task_group() as client:
                    client.start_soon(gone.take, "a", "cancelled")
                    await settle()
                    client.cancel_scope.cancel()
                held.release.set()
                await settle()
            else:
                async with anyio.create_task_group() as client:
                    await gone.hold(client, "a")
                    client.cancel_scope.cancel()
            async with shares.place("a", deadline=deadline(), wait=False):
                pass
            gone.release.set()
        assert "cancelled" not in gone.done
        assert not shares._owners and not shares._queue and shares._active == 0

    anyio.run(scenario)


def test_agents_together_leave_room_for_people():
    async def scenario():
        shares = DriveShares(total=4, agents=2)
        held = Held(shares)
        async with anyio.create_task_group() as group:
            await held.hold(group, "x", agent=True)
            await held.hold(group, "y", agent=True)
            group.start_soon(lambda: held.take("z", agent=True))
            with anyio.fail_after(1):
                async with shares.place("person", deadline=deadline()):
                    pass
            await anyio.sleep(0.2)
            assert "z" not in held.done
            held.release.set()
        assert held.done[-1] == "z"

    anyio.run(scenario)


def test_background_work_takes_at_most_its_places_and_people_pass():
    async def scenario():
        shares = DriveShares(total=8, reserve=1, background=2)
        held = Held(shares)
        async with anyio.create_task_group() as group:
            await held.hold(group, "erase", background=True)
            await held.hold(group, "settle", background=True)
            group.start_soon(lambda: held.take("third", background=True))
            with anyio.fail_after(1):
                async with shares.place("person", deadline=deadline(), wait=False):
                    pass
            await anyio.sleep(0.2)
            assert "third" not in held.done
            held.release.set()
        assert held.done[-1] == "third"

    anyio.run(scenario)


def test_work_without_a_deadline_waits_for_its_share():
    async def scenario():
        shares = DriveShares(share=1, total=2, reserve=1)
        held = Held(shares)
        async with anyio.create_task_group() as group:
            await held.hold(group, "a")
            group.start_soon(lambda: held.take("a", "write", deadline=None))
            await anyio.sleep(0.2)
            assert "write" not in held.done
            held.release.set()
        assert held.done[-1] == "write"

    anyio.run(scenario)


def test_an_owner_takes_more_than_its_share_while_the_reserve_stays_free():
    async def scenario():
        shares = DriveShares(total=6, share=2, reserve=2)
        held = Held(shares)
        async with anyio.create_task_group() as group:
            await held.hold(group, "a", 4)
            group.start_soon(held.take, "a", "fifth")
            with anyio.fail_after(1):
                for other in ("b", "c"):
                    await held.hold(group, other)
            await anyio.sleep(0.2)
            assert "fifth" not in held.done
            held.release.set()
        assert held.done[-1] == "fifth"
        assert not shares._owners

    anyio.run(scenario)


def test_one_person_with_many_tabs_on_slow_google_does_not_delay_another():
    async def tab(shares):
        while True:
            try:
                async with shares.place("a", deadline=deadline(1)):
                    await anyio.sleep(0.5)
            except DriveBusyError:
                await anyio.sleep(0.01)  # a refused tab asks again over HTTP, not in a tight loop

    async def scenario():
        shares = DriveShares()
        async with anyio.create_task_group() as group:
            for _ in range(50):
                group.start_soon(tab, shares)
            await anyio.sleep(0.6)
            started = time.monotonic()
            async with shares.place("b", deadline=deadline(), wait=False):
                await anyio.sleep(0.01)
            elapsed = time.monotonic() - started
            group.cancel_scope.cancel()
        assert elapsed < 0.1
        assert not shares._owners

    anyio.run(scenario)
