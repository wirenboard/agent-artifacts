"""Google call log and Server-Timing on Drive-backed routes; never contacts Google."""

import logging
from urllib.parse import urlsplit

import pytest
from test_drive_storage import FakeDrive, Response
from test_drive_web import upload
from test_workspace_drive import ROOT, env, login, reply  # noqa: F401
from test_workspace_web import page_marker

import agent_artifacts.drive_calls as drive_calls
import agent_artifacts.workspace_drive as workspace_drive
from agent_artifacts.drive_storage import DriveStorage

LOGGER = "agent_artifacts.drive_calls"


def kind_of(drive, url, params):
    path = urlsplit(url).path
    if "/revisions/" in path:
        return "media" if params.get("alt") == "media" else "revision"
    file_id = path.rsplit("/", 1)[-1]
    if file_id == ROOT:
        return "root"
    entry = drive.entries.get(file_id, {})
    return "folder" if entry.get("mimeType") == "application/vnd.google-apps.folder" else "file"


@pytest.fixture
def google(env, monkeypatch):  # noqa: F811
    """Every Google call takes `delay` seconds; a call of kind `fail` answers `error`."""
    _, _, drive, _, _, _, _, _, _ = env
    now = [0.0]
    state = {"delay": 0.0, "fail": None, "error": Response(status=500)}
    monkeypatch.setattr("agent_artifacts.drive_calls.clock", lambda: now[0])
    sessions = workspace_drive.DriveAuthorizedSession
    refresh = workspace_drive.requests.post

    class Timed(sessions):
        def request(self, method, url, **kwargs):
            now[0] += state["delay"]
            if method == "GET" and kind_of(drive, url, kwargs.get("params", {})) == state["fail"]:
                return state["error"]
            return super().request(method, url, **kwargs)

    def timed_refresh(url, **kwargs):
        now[0] += state["delay"]
        return reply(503, {}) if state["fail"] == "token" else refresh(url, **kwargs)

    monkeypatch.setattr(workspace_drive, "DriveAuthorizedSession", Timed)
    monkeypatch.setattr(workspace_drive.requests, "post", timed_refresh)
    return state


def published(env):  # noqa: F811
    client, store, _, keys, _, _, _, _, _ = env
    login(client, "author")
    project = store.add_project("agent-author", "Call log fixture")
    item = upload(client, keys["author"], "report.html", b"<p>Report</p>", project=project.id).json()
    return client, item


def drive_lines(caplog):
    return [record.getMessage() for record in caplog.records if record.name == LOGGER]


def call_lines(caplog):
    return [line for line in drive_lines(caplog) if line.startswith("drive call ")]


@pytest.mark.parametrize(("delay", "logged"), [(0.99, False), (1.0, False), (1.01, True)])
def test_a_call_longer_than_one_second_is_logged(env, google, caplog, delay, logged):  # noqa: F811
    client, item = published(env)
    google["delay"] = delay
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        assert client.get(f"/a/{item['id']}").status_code == 200
    lines = call_lines(caplog)
    assert bool(lines) is logged
    if logged:
        kinds = {line.split("kind=")[1].split()[0] for line in lines}
        assert kinds == {"token", "root", "file", "folder", "media"}
        assert all(f"ms={round(delay * 1000)} status=200 reason=- retry=no " in line for line in lines)


@pytest.mark.parametrize(
    ("kind", "status", "reason"),
    [
        ("token", 503, "-"),
        ("root", 500, "-"),
        ("file", 500, "-"),
        ("folder", 500, "-"),
        ("media", 500, "-"),
        ("revision", 500, "-"),
    ],
)
def test_a_failed_call_is_logged_with_its_kind_status_and_reason(env, google, caplog, kind, status, reason):  # noqa: F811
    client, item = published(env)
    path = urlsplit(item["version_url"]).path if kind == "revision" else f"/a/{item['id']}"
    google["fail"] = kind
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        response = client.get(path, params={"pane": "1"} if kind == "revision" else None)
    assert response.status_code == 503
    assert response.headers["server-timing"].startswith("drive;dur=")
    lines = call_lines(caplog)
    assert len(lines) == 1
    assert lines[0].startswith(f"drive call kind={kind} ms=0 status={status} reason={reason} retry=no ")


def test_a_refusal_is_logged_with_the_reason_google_gave(env, google, caplog):  # noqa: F811
    client, item = published(env)
    google["fail"] = "file"
    google["error"] = Response(status=403, data={"error": {"errors": [{"reason": "rateLimitExceeded"}]}})
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        assert client.get(f"/a/{item['id']}").status_code == 503
    assert call_lines(caplog)[0].startswith("drive call kind=file ms=0 status=403 reason=rateLimitExceeded retry=no ")


def test_the_log_carries_no_identifiers_only_short_tags(env, google, caplog):  # noqa: F811
    client, store, *_ = env
    _, item = published(env)
    file_id = store.get_with_drive(item["id"])[1].file_id
    google["delay"] = 2.0
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        client.get(f"/a/{item['id']}")
        google["fail"] = "media"
        client.get(f"/a/{item['id']}/raw")
    text = "\n".join(drive_lines(caplog))
    assert call_lines(caplog) and "drive request " in text
    for secret in (item["id"], file_id, ROOT, "author", "company.example", "report.html"):
        assert secret not in text
    tags = {line.split(" file=")[1].split()[0] for line in call_lines(caplog) if "kind=media" in line}
    accounts = {line.split(" account=")[1] for line in call_lines(caplog)}
    assert len(tags) == 1 and len(next(iter(tags))) == 10
    assert len(accounts) == 1 and len(next(iter(accounts))) == 10


def test_a_page_read_ends_with_one_summary_line(env, google, caplog):  # noqa: F811
    client, item = published(env)
    google["delay"] = 0.25
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        assert client.get(f"/a/{item['id']}").status_code == 200
    assert drive_lines(caplog) == ["drive request route=/a/{id:artifact_id} status=200 calls=8 ms=2000 sum_ms=2000"]


def test_calls_at_the_same_time_count_once_in_the_time_waited(monkeypatch, caplog):
    now = [0.0]
    monkeypatch.setattr(drive_calls, "clock", lambda: now[0])
    calls = drive_calls.Calls(b"secret")
    token = drive_calls.current.set(calls)
    try:
        first, second, third = (drive_calls.Call("file") for _ in range(3))
        first.__enter__()
        now[0] = 0.5
        second.__enter__()
        for call, moment in ((second, 1.0), (first, 2.0)):
            now[0] = moment
            call.status = 200
            call.__exit__(None, None, None)
        now[0] = 5.0
        with third:
            third.status = 200
            now[0] = 6.0
    finally:
        drive_calls.current.reset(token)
    assert calls.server_timing() == "drive;dur=3000"
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        calls.summary("/a/{id}", 200)
    assert drive_lines(caplog) == ["drive request route=/a/{id} status=200 calls=3 ms=3000 sum_ms=3500"]


@pytest.mark.parametrize(("status", "logged"), [(None, True), (199, True), (200, False), (299, False), (300, True)])
def test_a_call_ending_without_a_2xx_status_counts_as_failed(caplog, status, logged):
    calls = drive_calls.Calls(b"secret")
    token = drive_calls.current.set(calls)
    try:
        with caplog.at_level(logging.INFO, logger=LOGGER), drive_calls.Call("file") as call:
            call.status = status
    finally:
        drive_calls.current.reset(token)
    assert bool(call_lines(caplog)) is logged
    assert calls.problem is logged


def test_a_quick_successful_comment_poll_writes_nothing(env, google, caplog):  # noqa: F811
    client, item = published(env)
    path = f"/a/{item['id']}"
    marker = page_marker(client, path)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        assert client.get(path + "/comments", headers={"X-Workspace-Session": marker}).status_code == 200
    assert drive_lines(caplog) == []
    google["delay"] = 1.5
    with caplog.at_level(logging.INFO, logger=LOGGER):
        assert client.get(path + "/comments", headers={"X-Workspace-Session": marker}).status_code == 200
    assert drive_lines(caplog)[-1].startswith("drive request route=/a/{id:artifact_id}/comments status=200 calls=")


def test_server_timing_only_on_responses_that_called_google(env, google):  # noqa: F811
    client, item = published(env)
    google["delay"] = 0.25
    timing = client.get(f"/a/{item['id']}").headers["server-timing"]
    assert timing == "drive;dur=2000"  # eight calls of 250 ms
    _, _, _, _, _, _, _, _, disk = env
    assert "server-timing" not in client.get(f"/a/{disk['id']}").headers
    assert "server-timing" not in client.get("/health").headers


@pytest.mark.parametrize(
    ("reason", "logged"),
    [
        ("rateLimitExceeded", "rateLimitExceeded"),
        ("two\nlines", "-"),
        ("with space", "-"),
        ("a@b.c", "-"),
        ("r" * 65, "-"),
    ],
)
def test_only_a_plain_reason_reaches_the_log(caplog, reason, logged):
    with caplog.at_level(logging.INFO, logger=LOGGER), drive_calls.Call("file") as call:
        call.status, call.reason = 403, reason
    assert f" status=403 reason={logged} " in call_lines(caplog)[0]


def test_a_call_ended_by_an_exception_names_it_as_the_reason(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(TimeoutError), drive_calls.Call("file"):
        raise TimeoutError
    assert " status=- reason=TimeoutError " in call_lines(caplog)[0]


def test_serve_writes_the_call_log_at_info_through_one_handler(tmp_path, monkeypatch):
    import tempfile

    import uvicorn

    from agent_artifacts import web
    from agent_artifacts.cli import main

    monkeypatch.setenv("AA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "create_app", lambda config: None)
    calls_log = logging.getLogger(LOGGER)
    monkeypatch.setattr(calls_log, "handlers", [])
    monkeypatch.setattr(calls_log, "level", logging.NOTSET)
    assert main(["serve"]) == 0 and main(["serve"]) == 0
    assert calls_log.level == logging.INFO and len(calls_log.handlers) == 1


def test_reserving_a_file_id_is_logged_as_another_call(monkeypatch):
    storage, kinds = DriveStorage(FakeDrive(), "folder", max_bytes=100, timeout=3), []
    request = storage._request
    monkeypatch.setattr(storage, "_request", lambda *a, **kw: kinds.append(kw.get("kind")) or request(*a, **kw))
    storage.generate_file_id()
    assert kinds == ["other"]


@pytest.mark.parametrize("retried", [True, False])
def test_a_repeated_call_is_logged_even_when_it_succeeds(caplog, monkeypatch, retried):
    monkeypatch.setattr(drive_calls, "clock", lambda: 0.0)
    with caplog.at_level(logging.INFO, logger=LOGGER), drive_calls.Call("file") as call:
        call.status, call.retried = 200, retried
    lines = [record.getMessage() for record in caplog.records if record.name == LOGGER]
    assert lines == (["drive call kind=file ms=0 status=200 reason=- retry=yes file=- account=-"] if retried else [])
