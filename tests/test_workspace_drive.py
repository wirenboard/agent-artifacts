"""Workspace Drive authorization and per-request routing; never contacts Google."""

import json
import sqlite3
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from starlette.testclient import TestClient
from test_drive_layout import LayoutDrive
from test_drive_storage import Response
from test_drive_web import upload
from test_workspace_web import MAIN, RAW, page_marker

from agent_artifacts.config import Config, DriveFolderConfig, WorkspaceConfig
from agent_artifacts.drive_grants import DriveGrantStoreError, WorkspaceDriveGrants
from agent_artifacts.drive_storage import DriveTransientError
from agent_artifacts.google_oidc import DRIVE_SCOPE, TOKEN_ENDPOINT, GoogleIdentity, GoogleOIDC
from agent_artifacts.store import Store
from agent_artifacts.web import create_app
from agent_artifacts.workspace_auth import (
    KEPT_SESSION_TTL,
    SESSION_CHECK_EVERY,
    SESSION_COOKIE,
    SESSION_TTL,
    WorkspaceAuthStore,
)
from agent_artifacts.workspace_drive import DriveGrantRequired, WorkspaceDrive, refresh_access

POLICY = WorkspaceConfig("workspace-client", "synthetic-client-secret", "company.example")
ROOT = "configured-test-folder"
REFRESH = {name: "synthetic-refresh-value-" + name for name in ("author", "viewer", "denied")}
ACCESS = {name: "synthetic-access-value-" + name for name in REFRESH}
DATA = b"exact bytes from the first author"


def reply(status, payload):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(payload).encode("utf-8")
    result._content_consumed = True
    return result


@pytest.fixture
def env(tmp_path, monkeypatch):
    store = Store(tmp_path, max_total_bytes=100_000)
    folder = LayoutDrive("my-drive", root=ROOT)
    calls = {"exchanges": [], "refreshes": [], "operations": [], "revision_reads": [], "closed": []}
    can_refresh = set(REFRESH)
    logins_without_token = set()

    def exchange(self, code, uri, code_verifier, nonce, verifier_request):
        calls["exchanges"].append((code, uri))
        who = code.removesuffix("-fresh")
        # The shared email proves association does not use an email string.
        identity = GoogleIdentity(who, "same@company.example", who)
        supplied = "synthetic-refresh-fresh-value-author" if code.endswith("-fresh") else REFRESH.get(who)
        data = {"scope": f"openid https://www.googleapis.com/auth/userinfo.email {DRIVE_SCOPE}"}
        if supplied and who not in logins_without_token:
            data["refresh_token"] = supplied
        return identity, data

    def refresh(url, *, data, **kwargs):
        assert url == TOKEN_ENDPOINT and data["scope"] == DRIVE_SCOPE and data["client_secret"] == POLICY.client_secret
        assert kwargs["allow_redirects"] is False and kwargs["stream"] is True
        token = data["refresh_token"]
        who = next((user for user, secret in REFRESH.items() if secret == token), None)
        who = "author" if token == "synthetic-refresh-fresh-value-author" else who
        assert who is not None
        calls["refreshes"].append(who)
        if who not in can_refresh:
            return reply(400, {"error": "invalid_grant", "error_description": "never display this"})
        return reply(200, {"access_token": ACCESS[who], "token_type": "Bearer", "scope": DRIVE_SCOPE})

    class Session:
        def __init__(self, credentials):
            self.who = next(who for who, token in ACCESS.items() if token == credentials.token)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            calls["closed"].append(self.who)

        def request(self, method, url, **kwargs):
            if method in {"POST", "PATCH", "DELETE"}:
                with store._conn() as db:
                    assert db.execute("SELECT folder_id, folder_kind FROM drive_destination").fetchone() == (
                        ROOT,
                        "my-drive",
                    )
            calls["operations"].append((self.who, method, urlsplit(url).path))
            if "/revisions/" in urlsplit(url).path:
                params = kwargs.get("params", {})
                calls["revision_reads"].append(params.get("alt", params.get("fields")))
            if self.who == "denied":
                return Response(status=403)
            if url.endswith("/" + ROOT):
                assert method == "GET"
                return Response(
                    data=folder.entries[ROOT]
                    | {
                        "trashed": False,
                        "capabilities": {"canListChildren": True, "canAddChildren": self.who == "author"},
                    }
                )
            if self.who == "viewer":
                assert method == "GET"
                return self.seen_by_viewer(method, url, **kwargs)
            return folder.request(method, url, **kwargs)

        def seen_by_viewer(self, method, url, **kwargs):
            """Nothing of somebody's own folder, except the files and project folders shared with this person."""
            parts = urlsplit(url).path.split("/")
            entry = folder.entries.get(parts[parts.index("files") + 1], {})
            chain = [entry.get("id"), *entry.get("parents", [])]
            chain += folder.entries.get(chain[-1], {}).get("parents", [])
            if folder.own_root in chain and not folder.shared & set(chain):
                return Response(status=404)
            found = folder.request(method, url, **kwargs)
            if found.data and "ownedByMe" in found.data:
                found.data["ownedByMe"] = False
            around = set(chain[1:])
            if found.data and folder.own_root in around and not folder.shared & around:
                found.data.pop("parents", None)  # Google does not name a parent the person cannot open
            return found

    monkeypatch.setattr(GoogleOIDC, "_exchange", exchange)
    monkeypatch.setattr("agent_artifacts.workspace_drive.requests.post", refresh)
    monkeypatch.setattr("agent_artifacts.workspace_drive.DriveAuthorizedSession", Session)
    # A disk file from before the migration stays on disk, even for an unlinked agent.
    off = Config(tmp_path, MAIN, raw_url=RAW, workspace=POLICY, accounts=True)
    unlinked = {"Authorization": "Bearer " + store.add_agent("old-disk-agent")}
    with TestClient(create_app(off, store), base_url=MAIN) as old:
        disk = upload(old, unlinked, "legacy.txt", b"old disk bytes").json()
    config = Config(
        tmp_path, MAIN, raw_url=RAW, workspace=POLICY, accounts=True, drive=DriveFolderConfig(ROOT, "my-drive")
    )
    keys = {}
    for who in ("author", "viewer", "denied", "no-consent"):
        store.accounts.google_account(who)
        key = store.accounts.issue_agent_key("agent-" + who, google_subject=who)
        keys[who] = {"Authorization": "Bearer " + key}
    keys["unlinked"] = unlinked
    grants = WorkspaceDriveGrants(tmp_path, POLICY)
    with TestClient(create_app(config, store), base_url=MAIN) as author:
        yield author, store, folder, keys, grants, calls, can_refresh, logins_without_token, disk


def start(client, *, destination="/account", raw=False, renew=False):
    route = RAW + "/auth/login" if raw else MAIN + "/auth/start"
    params = {"return": destination}
    if renew:
        params["consent"] = "drive"
    result = client.get(route, params=params, follow_redirects=False)
    assert result.status_code == 303
    google = parse_qs(urlsplit(result.headers["location"]).query)
    expected = {"openid", "email", "profile"}
    if not raw:
        expected.add(DRIVE_SCOPE)
    assert set(google["scope"][0].split()) == expected
    assert google.get("access_type") == (None if raw else ["offline"])
    assert google.get("prompt") == (None if raw else ["consent"])
    assert google["code_challenge_method"] == ["S256"]
    return google["state"][0]


def finish(client, state, who, *, raw=False):
    origin = RAW if raw else MAIN
    return client.get(origin + "/auth/callback", params={"state": state, "code": who}, follow_redirects=False)


def login(client, who, **kwargs):
    state = start(client, **kwargs)
    response = finish(client, state, who, raw=kwargs.get("raw", False))
    assert response.status_code == 303
    assert response.headers["location"] == kwargs.get("destination", "/account")
    return state


def test_normal_workspace_sign_in_gets_drive_without_a_second_consent_action(env):
    client, _, _, _, grants, calls, _, _, _ = env
    page = client.get("/account", follow_redirects=True)
    assert page.status_code == 200 and "Sign in with Google" in page.text
    assert 'action="/auth/start"' in page.text and 'name="consent"' not in page.text
    assert grants.get("author") is None
    login(client, "author")
    assert grants.get("author") == REFRESH["author"]
    after = calls["exchanges"].copy()
    assert client.get("/account", follow_redirects=False).status_code == 200
    assert client.get("/account", follow_redirects=False).status_code == 200
    assert calls["exchanges"] == after  # the live app session needs no new Google flow


def session_times(store, *, checked_ago=None, left=None):
    """Move the only session's last check into the past and its end nearer; return (seconds left, since check)."""
    with closing(sqlite3.connect(store._db.parent / "workspace-auth.sqlite")) as db, db:
        now = time.time()
        if checked_ago is not None:
            db.execute("UPDATE session_checked SET checked = ?", (now - checked_ago,))
        if left is not None:
            db.execute("UPDATE sessions SET expires = ?", (now + left,))
        row = db.execute(
            "SELECT expires, checked FROM sessions LEFT JOIN session_checked USING (token_hash)"
        ).fetchone()
    return row and (row[0] - now, None if row[1] is None else now - row[1])


def kept_cookies(response):
    return [c for c in response.headers.get_list("set-cookie") if c.startswith(SESSION_COOKIE + "=")]


def test_a_used_session_is_kept_after_a_daily_check_with_google(env):
    client, store, _, _, _, calls, _, _, _ = env
    login(client, "author")
    token = client.cookies[SESSION_COOKIE]
    assert session_times(store)[0] == pytest.approx(KEPT_SESSION_TTL, abs=60)
    calls["refreshes"].clear()
    page = client.get("/account", follow_redirects=False)
    assert page.status_code == 200 and not kept_cookies(page) and calls["refreshes"] == []  # checked at sign-in

    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1, left=60)
    page = client.get("/account", follow_redirects=False)
    assert page.status_code == 200 and calls["refreshes"] == ["author"]
    (cookie,) = kept_cookies(page)
    assert cookie.startswith(f"{SESSION_COOKIE}={token};") and f"Max-Age={KEPT_SESSION_TTL}" in cookie
    assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"))
    left, since = session_times(store)
    assert left == pytest.approx(KEPT_SESSION_TTL, abs=60) and since < 60
    assert not kept_cookies(client.get("/account")) and calls["refreshes"] == ["author"]  # once a day


def test_a_refused_request_still_renews_the_kept_cookie(env):
    client, store, *_ = env
    login(client, "author")
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1, left=60)
    refused = client.post("/account/claim", headers={"Origin": "https://evil.example"})
    assert refused.status_code == 403 and len(kept_cookies(refused)) == 1


def test_a_session_from_before_the_daily_check_is_checked_on_its_next_use(env):
    client, store, _, _, _, calls, _, _, _ = env
    login(client, "author")
    with closing(sqlite3.connect(store._db.parent / "workspace-auth.sqlite")) as db, db:
        db.execute("DELETE FROM session_checked")
    session_times(store, left=3600)
    calls["refreshes"].clear()
    assert client.get("/account", follow_redirects=False).status_code == 200
    assert calls["refreshes"] == ["author"] and session_times(store)[0] == pytest.approx(KEPT_SESSION_TTL, abs=60)


def test_the_session_ends_when_google_withdraws_the_access(env):
    client, store, _, _, _, _, can_refresh, _, _ = env
    login(client, "author")
    can_refresh.remove("author")
    assert client.get("/account", follow_redirects=False).status_code == 200  # until the next daily check
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1)
    page = client.get("/account", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/auth/login?return=/account"
    assert session_times(store) is None and not kept_cookies(page)
    assert client.post("/account/claim", headers={"Origin": MAIN}).status_code == 401


def test_a_withdrawn_access_ends_every_session_of_that_person_only(env):
    client, store, _, _, _, _, can_refresh, _, _ = env
    phone, other = (TestClient(client.app, base_url=MAIN) for _ in range(2))
    login(client, "author")
    login(phone, "author")
    login(other, "viewer")
    can_refresh.remove("author")
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1)
    for device, expected in ((client, 303), (phone, 303), (other, 200)):
        assert device.get("/account", follow_redirects=False).status_code == expected
    keys = phone.post("/account/agents/key", headers={"Origin": MAIN}, data={"name": "late"})
    assert keys.status_code == 401


def test_requests_that_come_during_the_daily_check_wait_for_its_answer(env, monkeypatch):
    client, store, _, _, _, _, can_refresh, _, _ = env
    login(client, "author")
    can_refresh.remove("author")
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1)
    real, asked, answer = requests.post, threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        asked.set()
        assert answer.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(requests, "post", slow)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(client.get, "/account", follow_redirects=False)
        assert asked.wait(10)
        second = pool.submit(client.post, "/account/agents/key", headers={"Origin": MAIN}, data={"name": "late"})
        time.sleep(0.2)
        assert not second.done()
        answer.set()
        assert first.result(10).status_code == 303 and second.result(10).status_code == 401
    assert all(agent.name != "late" for agent in store.agent_infos())


def test_a_grant_that_google_refused_does_not_end_later_sessions(env):
    client, store, _, _, _, calls, can_refresh, without_token, _ = env
    login(client, "author")
    can_refresh.remove("author")
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1)
    assert client.get("/account", follow_redirects=False).status_code == 303
    without_token.add("author")  # signs in again and does not give Drive
    login(client, "author")
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1)
    assert client.get("/account", follow_redirects=False).status_code == 200
    assert session_times(store)[0] == pytest.approx(SESSION_TTL, abs=60) and calls["refreshes"] == ["author"]


def test_no_answer_from_google_keeps_the_session_as_it_is_and_asks_again_soon(env, monkeypatch):
    client, store, *_ = env
    login(client, "author")
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1, left=3600)
    asked = []

    def down(*args, **kwargs):
        asked.append(1)
        raise requests.ConnectionError

    monkeypatch.setattr("agent_artifacts.workspace_drive.requests.post", down)
    for _ in range(2):
        page = client.get("/account", follow_redirects=False)
        assert page.status_code == 200 and not kept_cookies(page)
    left, since = session_times(store)
    assert asked == [1] and left <= 3600 and since == pytest.approx(SESSION_CHECK_EVERY - 600, abs=60)


def test_a_sign_in_without_a_drive_grant_keeps_the_short_session(env):
    client, store, _, _, _, calls, _, _, _ = env
    login(client, "no-consent")
    assert session_times(store)[0] == pytest.approx(SESSION_TTL, abs=60)
    session_times(store, checked_ago=SESSION_CHECK_EVERY + 1, left=3600)
    assert not kept_cookies(client.get("/account", follow_redirects=False))
    assert session_times(store)[0] <= 3600 and "no-consent" not in calls["refreshes"]


def test_agent_content_uses_owner_grant_without_browser_session(env):
    client, _, _, keys, _, calls, can_refresh, _, disk = env
    login(client, "author")
    first = upload(client, keys["author"], "report.txt", DATA).json()
    login(client, "viewer")
    path = f"/api/v1/artifacts/{first['id']}/content"
    client.cookies.clear()
    response = client.get(path, headers=keys["author"])
    assert response.content == DATA
    assert response.headers["x-artifact-revision"] == first["revision"]
    assert calls["operations"][-1][0] == "author"
    assert client.get(path, headers=keys["viewer"]).status_code == 404
    assert client.get(path, headers=keys["unlinked"]).status_code == 404
    assert client.get(f"/api/v1/artifacts/{disk['id']}/content", headers=keys["unlinked"]).content == b"old disk bytes"
    headers = keys["author"] | {"If-Match": '"' + first["revision"] + '"'}
    result = client.put(path, headers=headers, files={"file": ("report.txt", b"updated")})
    assert result.status_code == 200 and result.json()["revision"] != first["revision"]
    operations = calls["operations"].copy()
    conflict = client.put(path, headers=headers, files={"file": ("report.txt", b"stale")})
    assert conflict.status_code == 412
    assert calls["operations"] == operations
    response = client.get(path, headers=keys["author"])
    assert response.content == b"updated"
    assert response.headers["x-artifact-revision"] == result.json()["revision"]
    can_refresh.remove("author")
    denied = client.get(path, headers=keys["author"])
    assert denied.status_code == 403 and denied.json()["error"] == "drive_authorization_required"


def test_routes_use_each_actor_or_fail_closed(env):
    client, store, folder, keys, grants, calls, _, _, disk = env
    login(client, "viewer", raw=True, destination="/a/abcdefghijklmnopqrstuv/raw")
    assert grants.get("viewer") is None  # an identity-only callback cannot persist a grant
    login(client, "author")
    assert grants.get("author") == REFRESH["author"] and grants.get("viewer") is None
    project = client.post("/api/v1/projects", headers=keys["author"], json={"title": "Drive project"}).json()
    result = upload(client, keys["author"], "report.txt", DATA, project=project["id"])
    assert result.status_code == 201
    item = result.json()
    exact, current = urlsplit(item["version_url"]).path, urlsplit(item["url"]).path
    assert upload(client, keys["author"], "report.txt", b"second version", item["id"]).status_code == 200
    # The agent's linked subject wins over any browser session or Origin.
    login(client, "viewer", destination=exact)
    assert client.get(exact + "/download").content == DATA
    assert client.get(current + "/download").content == b"second version"
    assert client.get(exact).status_code == 200
    marker = page_marker(client, current)
    assert client.get(current + "/comments", headers={"X-Workspace-Session": marker}).status_code == 200
    assert calls["operations"][-1][0] == "viewer"
    assert upload(client, keys["author"], "report.txt", b"third version", item["id"]).status_code == 200
    assert calls["refreshes"][-1] == "author"
    refused = upload(client, keys["viewer"], "viewer.txt", b"denied write")
    assert refused.status_code == 403 and refused.json()["error"] == "drive_access_denied"
    assert not store.list("agent-viewer") and not store.storage.available_for_serving(item["id"])
    before = calls["refreshes"].copy()
    refused = upload(client, keys["no-consent"], "none.txt", b"no grant")
    assert refused.status_code == 403 and refused.json()["error"] == "drive_authorization_required"
    refused = upload(client, keys["unlinked"], "none.txt", b"must not use browser grant")
    assert refused.status_code == 403 and refused.json()["error"] == "drive_account_required"
    assert calls["refreshes"] == before
    assert upload(client, keys["unlinked"], "legacy.txt", b"new disk bytes", disk["id"]).status_code == 200
    assert client.get(urlsplit(disk["url"]).path + "/download").content == b"new disk bytes"
    assert calls["refreshes"] == before and folder.blob_posts == 1
    login(client, "denied", destination=exact)
    for path in (current, exact, exact + "/raw", exact + "/download"):
        response = client.get(path)
        assert (
            response.status_code == 403
            and b"ask your administrator" in response.content
            and DATA not in response.content
        )
    own_marker = page_marker(client, urlsplit(disk["url"]).path)
    refused = client.get(current + "/comments", headers={"X-Workspace-Session": own_marker})
    assert refused.status_code == 403 and refused.json()["error"] == "drive_access_denied"
    assert refused.headers["Cache-Control"] == "no-store"
    login(client, "author", raw=True, destination=current + "/raw")
    before = calls["refreshes"].copy()
    assert client.get(RAW + current + "/raw").status_code == 404
    assert client.get(RAW + "/auth/drive-access?return=/account").status_code == 404
    assert calls["refreshes"] == before
    assert calls["closed"] == calls["refreshes"]


def test_a_project_shows_its_names_only_to_people_who_can_open_its_folder(env):
    client, store, folder, keys, _, calls, _, _, disk = env
    login(client, "author")
    project = client.post("/api/v1/projects", headers=keys["author"], json={"title": "Quiet project"}).json()["id"]
    empty = client.post("/api/v1/projects", headers=keys["author"], json={"title": "Empty project"}).json()["id"]
    item = upload(client, keys["author"], "salaries.txt", DATA, project=project).json()
    page, counters = f"/p/{project}", f"/p/{project}/summary"
    assert "salaries" in client.get(page).text and item["id"] in client.get(counters).json()
    login(client, "viewer", destination=page)
    assert "salaries" in client.get(page).text and calls["operations"][-1][0] == "viewer"
    login(client, "denied", destination=page)
    refused = client.get(page)
    assert refused.status_code == 403 and "Google Drive does not open this" in refused.text
    assert "salaries" not in refused.text and "Quiet" not in refused.text
    refused = client.get(counters)
    assert refused.status_code == 403 and refused.json()["error"] == "drive_access_denied"
    assert item["id"] not in refused.text and refused.headers["Cache-Control"] == "no-store"
    # A file from before Drive opens, without the list of its neighbours in Drive.
    with store._conn(write=True) as db:
        db.execute("UPDATE artifacts SET project = ?, expires_at = NULL WHERE id = ?", (project, disk["id"]))
    seen = client.get(f"/a/{disk['id']}")
    assert seen.status_code == 200 and "legacy" in seen.text
    assert "salaries" not in seen.text and "Quiet" not in seen.text and item["id"] not in seen.text
    assert "Empty project" in client.get(f"/p/{empty}").text  # nothing of it is in Drive to ask about
    # A folder that can be found but not listed keeps its names too.
    login(client, "viewer", destination=page)
    assert "salaries" in client.get(f"/a/{disk['id']}").text
    before = len(calls["operations"])
    assert client.get(counters).status_code == 200 and len(calls["operations"]) == before  # asked a moment ago
    folder.entries[store.drive_layout.project_access(project)[0]]["capabilities"] = {"canListChildren": False}
    assert client.get(page).status_code == 403 and client.get(counters).status_code == 403


def test_a_project_page_asks_for_drive_access_and_survives_an_unfinished_folder(env):
    client, store, folder, keys, grants, *_ = env
    login(client, "author")
    project = client.post("/api/v1/projects", headers=keys["author"], json={"title": "Late project"}).json()["id"]
    folder.lose_folder_response = True
    assert upload(client, keys["author"], "first.txt", DATA, project=project).status_code == 503
    assert "Late project" in client.get(f"/p/{project}").text  # no file can be there yet
    assert upload(client, keys["author"], "first.txt", DATA, project=project).status_code == 201
    grants._path("author").unlink()
    asked = client.get(f"/p/{project}", follow_redirects=False)
    assert asked.status_code == 303 and asked.headers["location"] == f"/auth/drive-access?return=/p/{project}"
    refused = client.get(f"/p/{project}/summary")
    assert refused.status_code == 403 and refused.json()["error"] == "drive_authorization_required"


def test_exact_history_opens_recorded_comments_and_preserves_live_viewer(env):
    from agent_artifacts.review_submissions import ReviewSubmission

    client, store, _, keys, _, _, _, _, _ = env
    login(client, "author")
    project = store.add_project("agent-author", "History fixture")
    item = upload(client, keys["author"], "review.html", b'<p id="spot">Old copy</p>', project=project.id).json()
    aid = item["id"]
    old = urlsplit(item["version_url"]).path
    anchor = {"type": "element", "selector": "#spot", "text": "Old copy", "x": 0.5, "y": 0.5, "width": 900}
    store.add_draft(aid, "browser", author="Reviewer", text="Recorded on old revision", anchor=json.dumps(anchor))
    (comment,) = store.publish(
        aid,
        "browser",
        author="Reviewer",
        text=None,
        submission=ReviewSubmission("author", "a" * 22, old.rsplit("/", 1)[-1], False),
    )
    store.agent_reply(aid, comment.n, "Later outside the capture", "wrote", owner="agent-author")
    second = upload(client, keys["author"], "review.html", b'<p id="spot">New copy</p>', aid).json()
    current = f"/a/{aid}"
    viewer = client.get(current)
    assert 'id="versions-toggle"' in viewer.text and 'id="viewer-version" data-number="2"' in viewer.text
    assert urlsplit(second["version_url"]).path in viewer.text
    file_id = store.get_with_drive(aid)[1].file_id
    assert (
        f'href="https://drive.google.com/file/d/{file_id}/view" target="_blank" rel="noopener noreferrer"'
    ) in viewer.text
    assert "Open in Google Drive" in viewer.text
    marker = page_marker(client, current)
    live = client.get(current + "/comments", headers={"X-Workspace-Session": marker}).json()
    assert live[0]["anchor"]["selector"] == "#spot"  # current carry-forward remains unchanged
    exact = client.get(old)
    assert exact.status_code == 200
    assert "Version 1 · Read only" in exact.text and 'aria-current="page"' in exact.text
    assert "Recorded on old revision" in exact.text and "Later outside the capture" not in exact.text
    assert f'src="{old}/raw"' in exact.text and f'href="{old}/download"' in exact.text
    assert '"selector": "#spot"' in exact.text and "history-view.js" in exact.text
    # Its pins need spots.js first (comments-pins.js calls it).
    assert -1 < exact.text.find("/static/spots.js?") < exact.text.find("/static/comments-pins.js?")
    assert "/static/comments.js?" not in exact.text and 'id="comments"' not in exact.text
    assert b"Old copy" in client.get(old + "/raw").content
    recent = client.get(urlsplit(second["version_url"]).path)
    assert "Recorded on old revision" not in recent.text
    login(client, "denied")
    assert client.get(old).status_code == 403 and "Recorded on old revision" not in client.get(old).text


def test_version_pane_checks_drive_metadata_while_the_viewer_downloads_once(env):
    client, store, drive, keys, _, calls, _, _, _ = env
    login(client, "author")
    project = store.add_project("agent-author", "History fixture")
    item = upload(client, keys["author"], "first.html", b"<p>Old copy</p>", project=project.id).json()
    old = urlsplit(item["version_url"]).path
    replacement = upload(client, keys["author"], "next.html", b"<p>New copy</p>", item["id"]).json()
    new = urlsplit(replacement["version_url"]).path

    calls["revision_reads"].clear()
    viewer = client.get(f"/a/{item['id']}")
    assert viewer.status_code == 200 and f'href="{old}"' in viewer.text
    assert calls["revision_reads"] == ["media"]

    calls["revision_reads"].clear()
    pane = client.get(old, params={"pane": "1"})
    assert pane.status_code == 200 and 'data-number="1"' in pane.text
    assert 'id="historical-discussion"' in pane.text and f'src="{old}/raw"' not in pane.text
    assert pane.headers["Cache-Control"] == "no-store"
    assert calls["revision_reads"] == ["id"]
    assert b"Old copy" in client.get(old + "/raw").content
    assert calls["revision_reads"] == ["id", "media"]

    file_id = store.get_drive_version(item["id"], new.rsplit("/", 1)[-1])[1].file_id
    drive.revisions[file_id].pop()
    assert client.get(new, params={"pane": "1"}).status_code == 403
    login(client, "denied")
    assert client.get(old, params={"pane": "1"}).status_code == 403


def test_missing_version_dates_are_read_once_and_require_the_same_drive_session(env):
    client, store, _, keys, _, calls, _, _, disk = env
    login(client, "author")
    project = store.add_project("agent-author", "History fixture")
    first = upload(client, keys["author"], "first.html", b"<p>Old copy</p>", project=project.id).json()
    aid = first["id"]
    old = urlsplit(first["version_url"]).path.rsplit("/", 1)[-1]
    second = upload(client, keys["author"], "next.html", b"<p>New copy</p>", aid).json()
    new = urlsplit(second["version_url"]).path.rsplit("/", 1)[-1]
    with store._conn(write=True) as db:
        db.execute("UPDATE drive_versions SET saved_at=NULL WHERE version_id=?", (old,))

    viewer = client.get(f"/a/{aid}")
    assert f'data-version-time="{old}" hidden' in viewer.text
    assert f'data-version-time="{new}" datetime=' in viewer.text
    marker = page_marker(client, f"/a/{aid}")
    endpoint = f"/a/{aid}/version-dates"
    headers = {"X-Workspace-Session": marker}
    assert client.get(endpoint).status_code == 409
    calls["operations"].clear()
    dates = client.get(endpoint, headers=headers)
    assert dates.status_code == 200 and dates.headers["cache-control"] == "no-store"
    assert dates.json()[old] == "2025-01-08T15:40:00Z"
    assert dates.json()[new] != dates.json()[old]
    assert len([path for _, _, path in calls["operations"] if path.endswith("/revisions")]) == 1
    assert client.get(endpoint, headers=headers).json() == dates.json()
    assert len([path for _, _, path in calls["operations"] if path.endswith("/revisions")]) == 1
    assert f'data-version-time="{old}" datetime="2025-01-08T15:40:00Z"' in client.get(f"/a/{aid}").text
    login(client, "denied")
    assert client.get(endpoint, headers=headers).status_code == 409
    denied_marker = page_marker(client, f"/a/{disk['id']}")
    assert client.get(endpoint, headers={"X-Workspace-Session": denied_marker}).status_code == 403


def test_workspace_pin_placement_keeps_displayed_version_across_replace_and_publication(env):
    from agent_artifacts.review_submissions import ReviewSubmission

    client, store, _, keys, _, _, _, _, disk = env
    login(client, "author")
    project = store.add_project("agent-author", "Pin versions fixture")
    one = upload(client, keys["author"], "p.html", b'<p id="pin">Old</p>', project=project.id).json()
    two = upload(client, keys["author"], "p.html", b'<p id="pin">New</p>', one["id"]).json()
    different = upload(client, keys["author"], "q.html", b"different file", project=project.id).json()
    first, second, foreign = (item["version_url"].rsplit("/", 1)[-1] for item in (one, two, different))
    path = f"/a/{one['id']}"
    headers = {"Origin": MAIN, "X-Workspace-Session": page_marker(client, path)}
    placed = {
        "text": "Pinned on displayed old bytes",
        "anchor": {"type": "element", "selector": "#pin", "text": "Old", "x": 0.1, "y": 0.1, "width": 960},
    }
    for invalid in (foreign, "z" * 22):
        assert client.post(path + "/drafts", headers=headers, json=placed | {"version": invalid}).status_code == 409
    assert (
        client.post(path + "/drafts", headers=headers, json={"text": "Whole file", "version": first}).status_code == 400
    )
    created = client.post(path + "/drafts", headers=headers, json=placed | {"version": first})
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["version"] == first
    assert client.get(path + "/drafts", headers=headers).json() == [draft]
    edited = client.patch(path + "/drafts/" + draft["id"], headers=headers, json={"text": "Edited on the same origin"})
    assert edited.status_code == 200 and edited.json()["version"] == first
    result = client.post(path + "/review", headers=headers, json={"agent": False})
    assert result.status_code == 201, result.text
    number = result.json()[0]["n"]
    store.add_draft(
        one["id"], "peer", author="Peer", text="Captured on new bytes", anchor=None, kind="reply", of_n=number
    )
    store.publish(
        one["id"], "peer", author="Peer", text=None, submission=ReviewSubmission("author", "p" * 22, second, False)
    )
    for selection in (first, foreign, "z" * 22):
        recorded = client.get(path + "/comments", params={"version": selection}, headers=headers).json()
        assert "pin_history" not in recorded[0]
    recorded = client.get(path + "/comments", params={"version": second}, headers=headers).json()
    assert recorded[0]["pin_history"] == {"origin": 1, "extra": 1}
    exact = client.get(urlsplit(two["version_url"]).path)
    assert "From version 1 · 1 later version" in exact.text and '"history": {"extra": 1, "origin": 1}' in exact.text
    legacy = urlsplit(disk["url"]).path
    legacy_headers = headers | {"X-Workspace-Session": page_marker(client, legacy)}
    assert client.post(legacy + "/drafts", headers=legacy_headers, json=placed | {"version": first}).status_code == 409


def test_history_does_not_substitute_latest_if_drive_drops_exact_revision(env, monkeypatch):
    client, store, folder, keys, _, _, _, _, _ = env
    login(client, "author")
    first = upload(client, keys["author"], "review.html", b"no longer retained").json()
    old = urlsplit(first["version_url"]).path
    _, revision = store.get_drive_version(first["id"], old.rsplit("/", 1)[-1])
    assert upload(client, keys["author"], "review.html", b"unique latest content", first["id"]).status_code == 200
    original = folder.request

    def request(method, url, **kwargs):
        if urlsplit(url).path.endswith(f"/{revision.file_id}/revisions/{revision.revision_id}"):
            return Response(status=404)
        return original(method, url, **kwargs)

    monkeypatch.setattr(folder, "request", request)
    login(client, "viewer", destination=old)
    for suffix in ("", "/raw", "/download"):
        response = client.get(old + suffix)
        assert response.status_code == 403 and response.headers["Cache-Control"] == "no-store"
        assert "unique latest content" not in response.text
    assert client.get(f"/a/{first['id']}/download").content == b"unique latest content"


def test_open_review_reads_the_displayed_revision_even_after_a_replace(env):
    client, _, _, keys, _, _, _, _, disk = env
    login(client, "author")
    first = upload(client, keys["author"], "review.txt", b"original bytes").json()
    stable = urlsplit(first["url"]).path
    exact = urlsplit(first["version_url"]).path
    displayed = client.get(stable)
    assert displayed.status_code == 200
    assert f'data-version="{exact.rsplit("/", 1)[-1]}"' in displayed.text
    assert f'src="{exact}/raw"' in displayed.text
    assert f'href="{exact}/download"' in displayed.text
    assert f'data-url="{MAIN}{stable}"' in displayed.text

    second = upload(client, keys["author"], "other.txt", b"updated bytes", first["id"]).json()
    changed = urlsplit(second["version_url"]).path
    assert changed != exact
    marker = page_marker(client, stable)
    polled = client.get(stable + "/comments", headers={"X-Workspace-Session": marker})
    assert polled.headers["X-Artifact-Version"] == changed.rsplit("/", 1)[-1]
    # The content request from the already opened page can begin after replace.
    assert b"original bytes" in client.get(exact + "/raw").content
    assert client.get(exact + "/download").content == b"original bytes"
    refreshed = client.get(stable)
    assert f'src="{changed}/raw"' in refreshed.text and f'src="{exact}/raw"' not in refreshed.text
    assert client.get(stable + "/download").content == b"updated bytes"
    legacy = client.get(urlsplit(disk["url"]).path)
    assert legacy.status_code == 200 and "data-version=" not in legacy.text


def test_grant_recovery_stays_with_same_verified_session_and_subject(env):
    client, _, _, keys, grants, calls, can_refresh, without, _ = env
    assert client.get("/auth/start?return=/account&consent=drive").status_code == 401
    author_state = login(client, "author")
    assert finish(client, author_state, "viewer").status_code == 400
    assert grants.get("viewer") is None
    file = upload(client, keys["author"], "example.txt", DATA).json()
    file_path = urlsplit(file["url"]).path
    without.add("author")
    login(client, "author")
    assert grants.get("author") == REFRESH["author"]  # repeated Google sign-in need not return a refresh token
    can_refresh.remove("author")
    response = client.get(file_path, follow_redirects=False)
    assert response.headers["location"] == "/auth/drive-access?return=" + file_path
    prompt = client.get(response.headers["location"])
    assert prompt.status_code == 403 and 'name="consent" value="drive"' in prompt.text
    assert client.get("/auth/drive-access?return=//wrong.example").status_code == 404
    without.clear()
    old_session = client.cookies[SESSION_COOKIE]
    retry = start(client, destination=file_path, renew=True)
    auth_store = WorkspaceAuthStore(grants.directory.parent / "workspace-auth.sqlite", POLICY)
    other = auth_store.create_session(MAIN, GoogleIdentity("viewer", "same@company.example", "Viewer"))
    client.cookies.set(SESSION_COOKIE, other, domain=urlsplit(MAIN).netloc, path="/")
    before = calls["exchanges"].copy()
    assert finish(client, retry, "author-fresh").status_code == 400 and calls["exchanges"] == before
    client.cookies.set(SESSION_COOKIE, old_session, domain=urlsplit(MAIN).netloc, path="/")
    assert finish(client, retry, "viewer").status_code == 403
    assert grants.get("viewer") is None and grants.get("author") == REFRESH["author"]
    retry = start(client, destination=file_path, renew=True)
    response = finish(client, retry, "author-fresh")
    assert response.status_code == 303 and response.headers["location"] == file_path
    assert client.cookies[SESSION_COOKIE] == old_session
    assert grants.get("author") == "synthetic-refresh-fresh-value-author"
    can_refresh.add("author")
    assert client.get(file_path + "/download").content == DATA


def test_installation_selects_drive_mode_only_with_workspace_accounts(monkeypatch):
    monkeypatch.setenv("AA_PUBLIC_URL", MAIN)
    monkeypatch.delenv("AA_RAW_URL", raising=False)
    monkeypatch.setenv("AA_GOOGLE_CLIENT_ID", POLICY.client_id)
    monkeypatch.setenv("AA_GOOGLE_CLIENT_SECRET", POLICY.client_secret)
    monkeypatch.setenv("AA_GOOGLE_HOSTED_DOMAIN", POLICY.hosted_domain)
    monkeypatch.setenv("AA_ACCOUNTS", "0")
    monkeypatch.setenv("AA_DRIVE_FOLDER_ID", ROOT)
    with pytest.raises(ValueError, match="requires Workspace sign-in and accounts"):
        Config.from_env()
    monkeypatch.setenv("AA_ACCOUNTS", "1")
    monkeypatch.setenv("AA_DRIVE_FOLDER_KIND", "my-drive")
    assert Config.from_env().drive == DriveFolderConfig(ROOT, "my-drive")
    monkeypatch.setenv("AA_DRIVE_FOLDER_KIND", "invalid")
    with pytest.raises(ValueError, match="AA_DRIVE_FOLDER_KIND"):
        Config.from_env()
    monkeypatch.setenv("AA_DRIVE_FOLDER_ID", "https://drive.google.com/folders/" + ROOT)
    with pytest.raises(ValueError, match="must be a folder ID"):
        Config.from_env()
    monkeypatch.delenv("AA_DRIVE_FOLDER_ID")
    assert Config.from_env().drive is None


def test_grants_are_private_and_policy_bound(tmp_path):
    grants = WorkspaceDriveGrants(tmp_path, POLICY)
    subject = "opaque/provider:subject"
    grants.put(subject, REFRESH["author"])
    other_policy = WorkspaceDriveGrants(tmp_path, WorkspaceConfig("other-app", "secret", "company.example"))
    assert grants.get(subject) == REFRESH["author"] and other_policy.get(subject) is None
    assert stat.S_IMODE(grants.directory.stat().st_mode) == 0o700
    (file,) = grants.directory.iterdir()
    assert subject not in file.name and stat.S_IMODE(file.stat().st_mode) == 0o600
    file.chmod(0o644)
    with pytest.raises(DriveGrantStoreError, match="could not be read"):
        grants.get(subject)
    file.unlink()
    symlink = tmp_path / "unrelated"
    symlink.write_text(REFRESH["viewer"])
    file.symlink_to(symlink)
    with pytest.raises(DriveGrantStoreError):
        grants.get(subject)
    grants.put(subject, REFRESH["author"])
    assert not file.is_symlink() and symlink.read_text() == REFRESH["viewer"]


@pytest.mark.parametrize("given_meanwhile", [False, True])
def test_a_refused_grant_is_forgotten_unless_the_person_gave_a_new_one_meanwhile(
    tmp_path, monkeypatch, given_meanwhile
):
    grants = WorkspaceDriveGrants(tmp_path, POLICY)
    grants.put("author", REFRESH["author"])
    drive = WorkspaceDrive(POLICY, grants, folder_id=ROOT, folder_kind="my-drive", max_bytes=1000)

    def refused(workspace, refresh, *, timeout):
        if given_meanwhile:
            grants.put("author", REFRESH["viewer"])
        raise DriveGrantRequired("revoked")

    monkeypatch.setattr("agent_artifacts.workspace_drive.refresh_access", refused)
    assert drive.still_allowed("author") is False
    assert grants.get("author") == (REFRESH["viewer"] if given_meanwhile else None)


@pytest.mark.parametrize(
    ("status", "body", "failure"),
    [
        (400, {"error": "invalid_grant"}, DriveGrantRequired),
        (200, {"token_type": "Bearer", "access_token": ACCESS["author"], "scope": "openid"}, DriveGrantRequired),
        (
            200,
            {"token_type": "Bearer", "access_token": "\r\nHeader: secret", "scope": DRIVE_SCOPE},
            DriveTransientError,
        ),
        (307, {}, DriveTransientError),
    ],
)
def test_refresh_rejections_are_not_retried_or_logged(monkeypatch, status, body, failure):
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return reply(status, body | {"error_description": "sensitive value"})

    monkeypatch.setattr("agent_artifacts.workspace_drive.requests.post", post)
    with pytest.raises(failure) as exc:
        refresh_access(POLICY, REFRESH["author"], timeout=3)
    assert len(calls) == 1 and calls[0][1]["allow_redirects"] is False
    assert "sensitive value" not in str(exc.value) and REFRESH["author"] not in str(exc.value)


def test_peer_agent_of_the_same_google_account_reads_and_replaces_through_its_own_subject(env):
    client, store, _, keys, _, calls, _, _, _ = env
    login(client, "author")
    store.accounts.issue_agent_key("agent-author-2", google_subject="author")
    peer = {"Authorization": "Bearer " + store.accounts.issue_agent_key("agent-author-3", google_subject="author")}
    first = upload(client, keys["author"], "report.txt", DATA).json()
    path = f"/api/v1/artifacts/{first['id']}"
    client.cookies.clear()
    assert client.get(path + "/content", headers=peer).content == DATA
    replaced = client.put(path, headers=peer, files={"file": ("report.txt", b"peer bytes")})
    assert replaced.status_code == 200 and replaced.json()["agent"] == "agent-author"
    assert calls["operations"][-1][0] == "author"
    assert store.get(first["id"]).owner == "agent-author"
    assert client.get(path + "/content", headers=keys["author"]).content == b"peer bytes"
