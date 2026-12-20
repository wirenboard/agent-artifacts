"""Access keys of reads are reused until they expire; writes and the daily grant check always ask Google."""

import asyncio
import time

import httpx2
import pytest
from drive_core_fakes import FILE, ROOT, Stream, deadline, refresh_of, with_drive

import agent_artifacts.drive_core as drive_core
from agent_artifacts.drive_core import AccessKeys, _RenewingBearer, google_client
from agent_artifacts.drive_storage import DriveTransientError

LIFETIME = 3600
FILES_URL = f"https://www.googleapis.com/drive/v3/files/{ROOT}"


@pytest.fixture
def now(monkeypatch):
    """The clock of the key cache."""
    clock = [time.monotonic()]
    monkeypatch.setattr(drive_core, "_now", lambda: clock[0])
    return clock


async def read(drive, who="author"):
    async with drive.open(who, deadline=deadline()) as calls:
        await calls.metadata(ROOT, kind="root")
        await calls.metadata(FILE)


async def write_check(drive, who="author"):
    async with drive.open(who) as calls:
        await calls.metadata(ROOT, kind="root")


def refreshes(async_google, async_grants, *scenarios, who="author"):
    """Refreshes of ``who`` after each scenario, all run on one service."""
    counts = []

    async def run(drive):
        for scenario in scenarios:
            before = async_google.refreshes.count(who)
            await scenario(drive)
            counts.append(async_google.refreshes.count(who) - before)

    with_drive(async_google, async_grants, run)
    return counts


def test_a_second_read_of_the_same_account_reuses_the_key(async_google, async_grants, now):
    assert refreshes(async_google, async_grants, read, read, read) == [1, 0, 0]


@pytest.mark.parametrize(("left", "refreshed"), [(120, 0), (60, 1)])
def test_a_key_is_renewed_a_minute_before_it_expires(async_google, async_grants, now, left, refreshed):
    async def later(drive):
        now[0] += LIFETIME - left
        await read(drive)

    assert refreshes(async_google, async_grants, read, later) == [1, refreshed]


def test_another_account_never_gets_the_first_accounts_key(async_google, async_grants, now):
    assert refreshes(async_google, async_grants, read, lambda drive: read(drive, "viewer"), who="viewer") == [0, 1]
    assert [who for who, *_ in async_google.operations[-2:]] == ["viewer", "viewer"]


def test_a_new_grant_of_the_same_account_gets_a_new_key(async_google, async_grants, now):
    async def regranted(drive):
        await asyncio.to_thread(async_grants.put, "author", refresh_of("author") + "-again")
        await read(drive)

    assert refreshes(async_google, async_grants, read, regranted) == [1, 1]


def test_a_key_google_refuses_is_replaced_once_and_the_read_repeated(async_google, async_grants, now):
    async def refused(drive):
        async_google.refuse("author")
        await read(drive)

    assert refreshes(async_google, async_grants, read, refused) == [1, 1]


def test_writes_take_a_new_key_for_every_operation(async_google, async_grants, now):
    assert refreshes(async_google, async_grants, read, write_check, write_check) == [1, 1, 1]


def test_signing_out_drops_the_accounts_key(async_google, async_grants, now):
    async def signed_out(drive):
        drive.forget("author")
        await read(drive)

    assert refreshes(async_google, async_grants, read, signed_out) == [1, 1]


def test_the_daily_grant_check_always_asks_google(async_google, async_grants, now):
    async def check(drive):
        assert await drive.still_allowed("author") is True

    assert refreshes(async_google, async_grants, read, check, check, read) == [1, 1, 1, 0]


def test_a_grant_google_no_longer_honours_is_forgotten(async_google, async_grants, now):
    async_google.invalid.add("author")

    async def check(drive):
        assert await drive.still_allowed("author") is False
        assert await drive.still_allowed("author") is None

    with_drive(async_google, async_grants, check)
    assert async_google.refreshes == ["author"] and async_grants.get("author") is None


def test_concurrent_reads_of_one_account_share_one_refresh():
    async def main():
        cache, started, release, fetched = AccessKeys(), asyncio.Event(), asyncio.Event(), []

        async def fetch(timeout):
            fetched.append(timeout)
            started.set()
            await release.wait()
            return "shared-key", LIFETIME

        leader = asyncio.create_task(cache.get("subject", "grant", deadline(), fetch))
        await started.wait()
        waiter = asyncio.create_task(cache.get("subject", "grant", deadline(), fetch))
        await asyncio.sleep(0.05)
        assert not waiter.done()  # the second read waits for the first refresh instead of starting its own
        release.set()
        assert [await leader, await waiter] == ["shared-key", "shared-key"] and len(fetched) == 1

    asyncio.run(main())


def test_a_failed_refresh_fails_every_waiting_read_at_once():
    async def main():
        cache, started, release, fetched = AccessKeys(), asyncio.Event(), asyncio.Event(), []

        async def fetch(timeout):
            fetched.append(timeout)
            started.set()
            await release.wait()
            raise DriveTransientError("Google authorization is temporarily unavailable")

        leader = asyncio.create_task(cache.get("subject", "grant", deadline(), fetch))
        await started.wait()
        waiter = asyncio.create_task(cache.get("subject", "grant", deadline(), fetch))
        await asyncio.sleep(0.05)
        assert not waiter.done()
        release.set()
        results = await asyncio.gather(leader, waiter, return_exceptions=True)
        assert all(isinstance(result, DriveTransientError) for result in results) and len(fetched) == 1

        async def next_key(timeout):
            return "next-key", LIFETIME

        assert await cache.get("subject", "grant", deadline(), next_key) == "next-key"

    asyncio.run(main())


def test_a_waiting_read_gives_up_at_its_own_deadline():
    async def main():
        cache, started, release = AccessKeys(), asyncio.Event(), asyncio.Event()

        async def fetch(timeout):
            started.set()
            await release.wait()
            return "late-key", LIFETIME

        leader = asyncio.create_task(cache.get("subject", "grant", deadline(), fetch))
        await started.wait()
        begun = time.monotonic()
        with pytest.raises(DriveTransientError):
            await cache.get("subject", "grant", deadline(0.1), fetch)
        assert time.monotonic() - begun < 1
        release.set()
        assert await leader == "late-key"

    asyncio.run(main())


@pytest.mark.parametrize("leader_ends", ["by-its-deadline", "by-a-cancel"])
def test_a_waiting_read_gets_the_key_when_the_first_reader_leaves(leader_ends):
    async def main():
        cache, started, fetched = AccessKeys(), asyncio.Event(), []

        async def fetch(timeout):
            fetched.append(timeout)
            started.set()
            await asyncio.sleep(0.5)
            if timeout < 0.5:
                raise DriveTransientError("Google authorization is temporarily unavailable")
            return "shared-key", LIFETIME

        leader = asyncio.create_task(
            cache.get("subject", "grant", deadline(0.3 if leader_ends == "by-its-deadline" else 10), fetch)
        )
        await started.wait()
        waiter = asyncio.create_task(cache.get("subject", "grant", deadline(10), fetch))
        await asyncio.sleep(0.05)
        if leader_ends == "by-a-cancel":
            leader.cancel()
        assert await asyncio.wait_for(waiter, 2) == "shared-key" and len(fetched) == 1
        with pytest.raises((DriveTransientError, asyncio.CancelledError)):
            await leader

    asyncio.run(main())


def test_a_refresh_that_never_ends_fails_its_readers_at_its_own_limit(monkeypatch):
    monkeypatch.setattr(drive_core, "_REFRESH_TIMEOUT", 0.2)

    async def main():
        cache, started = AccessKeys(), asyncio.Event()

        async def fetch(timeout):
            started.set()
            await asyncio.sleep(10)

        leader = asyncio.create_task(cache.get("subject", "grant", deadline(5), fetch))
        await started.wait()
        waiter = asyncio.create_task(cache.get("subject", "grant", deadline(5), fetch))
        begun = time.monotonic()
        results = await asyncio.wait_for(asyncio.gather(leader, waiter, return_exceptions=True), 2)
        assert all(isinstance(result, DriveTransientError) for result in results)
        assert time.monotonic() - begun < 1

    asyncio.run(main())


def test_a_read_after_sign_out_does_not_join_a_refresh_started_before_it():
    async def main():
        cache, started, release, fetched = AccessKeys(), asyncio.Event(), asyncio.Event(), []

        async def fetch(timeout):
            fetched.append(timeout)
            number = len(fetched)
            if number == 1:
                started.set()
                await release.wait()
            return f"key-{number}", LIFETIME

        leader = asyncio.create_task(cache.get("subject", "grant", deadline(), fetch))
        await started.wait()
        cache.forget("subject")
        assert await cache.get("subject", "grant", deadline(), fetch) == "key-2"
        release.set()
        assert await leader == "key-1"

    asyncio.run(main())


def test_a_key_without_a_lifetime_is_not_kept():
    async def main():
        cache, fetched = AccessKeys(), []

        async def fetch(timeout):
            fetched.append(timeout)
            return "short-key", 0.0

        await cache.get("subject", "grant", deadline(), fetch)
        await cache.get("subject", "grant", deadline(), fetch)
        assert len(fetched) == 2

    asyncio.run(main())


def test_a_key_fetched_while_its_account_signs_out_is_not_kept():
    async def main():
        cache, started, release, fetched = AccessKeys(), asyncio.Event(), asyncio.Event(), []

        async def fetch(timeout):
            fetched.append(timeout)
            if len(fetched) == 1:
                started.set()
                await release.wait()
            return f"key-{len(fetched)}", LIFETIME

        leader = asyncio.create_task(cache.get("subject", "grant", deadline(), fetch))
        await started.wait()
        cache.forget("subject")
        release.set()
        await leader
        assert await cache.get("subject", "grant", deadline(), fetch) == "key-2"

    asyncio.run(main())


def renewing(async_google, renew):
    """Send two GETs and a POST through a bearer that Google always refuses."""

    async def main():
        async with google_client({}, transport=async_google.transport) as client:
            bearer = _RenewingBearer("old", renew)
            post = await bearer.send(client, "POST", "https://www.googleapis.com/drive/v3/files")
            statuses = [post.status_code]
            for _ in range(3):
                try:
                    response = await bearer.send(client, "GET", "https://www.googleapis.com/drive/v3/files/x")
                    statuses.append(response.status_code)
                    await response.aclose()
                except DriveTransientError:
                    statuses.append("failed")
            await post.aclose()
            return statuses

    statuses = asyncio.run(main())
    sent = [(r.method, r.headers["Authorization"].removeprefix("Bearer ")) for r in async_google.requests]
    return statuses, sent


def test_a_failed_replacement_of_a_refused_key_fails_every_read_of_the_check(async_google):
    renewals = []

    async def renew(access):
        renewals.append(access)
        raise DriveTransientError("Google authorization is temporarily unavailable")

    statuses, sent = renewing(async_google, renew)
    assert statuses == [401, "failed", "failed", "failed"] and renewals == ["old"]
    assert sent == [("POST", "old"), ("GET", "old"), ("GET", "old"), ("GET", "old")]


def test_a_new_key_is_taken_only_once_and_only_for_reads(async_google):
    renewals = []

    async def renew(access):
        renewals.append(access)
        return "new"

    statuses, sent = renewing(async_google, renew)
    assert statuses == [401, 401, 401, 401] and renewals == ["old"]
    assert sent == [("POST", "old"), ("GET", "old"), ("GET", "new"), ("GET", "new"), ("GET", "new")]


def test_parallel_reads_refused_together_take_one_new_key(async_google):
    renewals = []
    async_google.keys["refused-key"] = "author"
    async_google.refused.add("refused-key")

    async def renew(access):
        renewals.append(access)
        await asyncio.sleep(0.01)
        return "fresh-key"

    async def parallel():
        async_google.keys["fresh-key"] = "author"
        async with google_client({}, transport=async_google.transport) as client:
            bearer = _RenewingBearer("refused-key", renew)
            url = f"https://www.googleapis.com/drive/v3/files/{ROOT}"
            responses = await asyncio.gather(*(bearer.send(client, "GET", url) for _ in range(3)))
            for response in responses:
                await response.aclose()
            return [response.status_code for response in responses]

    assert asyncio.run(parallel()) == [200, 200, 200] and renewals == ["refused-key"]


def refusing_old_keys():
    """Google answering 401 with a body to the key "old" and 200 to any other; bodies are kept to check closing."""
    bodies = []

    def handle(request):
        refused = request.headers["Authorization"] == "Bearer old"
        body = Stream([b"{}"])
        bodies.append(body)
        return httpx2.Response(401 if refused else 200, stream=body)

    return httpx2.MockTransport(handle), bodies


def test_a_read_cancelled_while_another_renews_the_key_closes_its_refused_response():
    transport, bodies = refusing_old_keys()

    async def main():
        renewing, release = asyncio.Event(), asyncio.Event()

        async def renew(access):
            renewing.set()
            await release.wait()
            return "new"

        async with google_client({}, transport=transport) as client:
            bearer = _RenewingBearer("old", renew)
            first = asyncio.create_task(bearer.send(client, "GET", FILES_URL))
            await renewing.wait()
            second = asyncio.create_task(bearer.send(client, "GET", FILES_URL))
            while len(bodies) < 2:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.01)
            second.cancel()
            with pytest.raises(asyncio.CancelledError):
                await second
            assert bodies[1].closed
            release.set()
            await (await first).aclose()

    asyncio.run(main())


def test_a_cancelled_renewal_lets_the_next_refused_read_renew():
    transport, bodies = refusing_old_keys()
    renewals = []

    async def main():
        async def renew(access):
            renewals.append(access)
            if len(renewals) == 1:
                await asyncio.sleep(10)
            return "new"

        async with google_client({}, transport=transport) as client:
            bearer = _RenewingBearer("old", renew)
            first = asyncio.create_task(bearer.send(client, "GET", FILES_URL))
            while not renewals:
                await asyncio.sleep(0.01)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            response = await bearer.send(client, "GET", FILES_URL)
            await response.aclose()
            return response.status_code

    assert asyncio.run(main()) == 200 and renewals == ["old", "old"]
    assert bodies[0].closed
