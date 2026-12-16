import base64
import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient
from test_account_pages import BASE, ORIGIN, RAW, FakeGoogle, google_login, request_claim, use_claim
from test_agent_oauth import exchange, pkce, proof, start, workspace_app

from agent_artifacts.accounts import MAX_ACCOUNT_KEYS
from agent_artifacts.agent_oauth import AuthorizationRequest
from agent_artifacts.config import Config, WorkspaceConfig
from agent_artifacts.store import Store
from agent_artifacts.web import create_app

CHROME_HOST = "https://ndianfncllmhgafjpfoigihmghbjdoaj.chromiumapp.org"
FIREFOX_HOST = "https://38588ada25b41bb752bd3dd711021f42e6960635.extensions.allizom.org"
STORE_HOST = "https://kbfakenndogbafdlckfleadnplfpmfpl.chromiumapp.org"  # the Chrome Web Store item
CHROME, FIREFOX = CHROME_HOST + "/cb", FIREFOX_HOST + "/cb"


@pytest.mark.parametrize(
    "redirect", [CHROME, STORE_HOST + "/cb", FIREFOX, CHROME_HOST + "/a/b_c-d.e~f", FIREFOX_HOST + "/"]
)
def test_extension_redirects_are_accepted(tmp_path, monkeypatch, redirect):
    _, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as client:
        response, _ = start(client, pkce()[1], redirect_uri=redirect)
        assert response.status_code == 303 and response.headers["location"] == "/account/agents/connect"


@pytest.mark.parametrize(
    "redirect",
    [
        CHROME_HOST,  # no path
        CHROME + "?x=1",
        CHROME + "#x",
        CHROME.replace("https", "http"),
        CHROME_HOST + ":8443/cb",
        CHROME_HOST + "@evil.example/cb",
        CHROME_HOST + ".evil.example/cb",
        "https://x." + CHROME_HOST[len("https://") :] + "/cb",
        "https://" + "a" * 32 + ".chromiumapp.org/cb",
        "https://" + "a" * 40 + ".extensions.allizom.org/cb",
        "https://extensions.allizom.org/cb",
        "https://38588ada25b41bb752bd3dd711021f42e6960635.extensions.mozilla.org/cb",
        "https://ndianfncllmhgafjpfoigihmghbjdoaj.CHROMIUMAPP.org/cb",
        "https://evil.example/cb",
        CHROME_HOST + "/%2e%2e/cb",
    ],
)
def test_other_redirects_never_redirect(tmp_path, monkeypatch, redirect):
    _, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as client:
        response, _ = start(client, pkce()[1], redirect_uri=redirect)
        assert response.status_code == 400 and "location" not in response.headers


def approve(browser, redirect):
    """Run the consent for ``redirect``; the code the browser is sent back with."""
    response, params = start(browser, pkce()[1], redirect_uri=redirect)
    assert response.status_code == 303
    page = browser.get("/account/agents/connect")
    done = browser.post("/account/agents/connect", data={"proof": proof(page)}, headers=ORIGIN, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"].startswith(redirect + "?")
    query = parse_qs(urlsplit(done.headers["location"]).query)
    assert query["state"] == [params["state"]]
    return query["code"][0], params


def connect_extension(browser, helper, redirect):
    """An account key for ``redirect``'s extension: the browser approves, the helper exchanges."""
    verifier, challenge = pkce()
    start(browser, challenge, redirect_uri=redirect)
    page = browser.get("/account/agents/connect")
    done = browser.post("/account/agents/connect", data={"proof": proof(page)}, headers=ORIGIN, follow_redirects=False)
    code = parse_qs(urlsplit(done.headers["location"]).query)["code"][0]
    return exchange(helper, code, verifier, redirect_uri=redirect)


def test_extension_consent_page_has_no_name_and_allows_its_origin(tmp_path, monkeypatch):
    _, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser:
        google_login(browser, "subject", "/account")
        start(browser, pkce()[1], redirect_uri=FIREFOX)
        page = browser.get("/account/agents/connect")
        assert page.status_code == 200 and "Connect the extension?" in page.text
        assert "<title>Connect the extension?</title>" in page.text
        assert "extension in Firefox" in page.text and "person@company.example" in page.text
        assert "app.example" in page.text and "Connect extension" in page.text
        assert 'name="name"' not in page.text and "Agent name" not in page.text
        assert f"form-action 'self' {FIREFOX_HOST};" in page.headers["content-security-policy"] + ";"
        cancel = re.search(r'<a href="([^"]+)">Cancel</a>', page.text)[1].replace("&amp;", "&")
        assert cancel.startswith(FIREFOX + "?") and parse_qs(urlsplit(cancel).query)["error"] == ["access_denied"]
        # A loopback request on the same browser keeps the agent flow.
        start(browser, pkce()[1])
        agent = browser.get("/account/agents/connect")
        assert "Connect an agent?" in agent.text and 'name="name"' in agent.text
        assert "form-action 'self' http://127.0.0.1:47900" in agent.headers["content-security-policy"]


def test_extension_consent_without_google_says_this_account(tmp_path):
    store = Store(tmp_path, max_total_bytes=1_000_000)
    key = store.add_agent("alice-agent")
    app = create_app(Config(tmp_path, BASE, raw_url=RAW, accounts=True), store)
    with TestClient(app, base_url=BASE) as browser:
        code = request_claim(browser, key)
        preview = browser.post("/account/claim", data={"code": code}, headers=ORIGIN)
        use_claim(browser, code, proof=proof(preview))
        start(browser, pkce()[1], redirect_uri=CHROME)
        page = browser.get("/account/agents/connect")
        assert "extension in Chrome asks to publish screenshots for this account on app.example" in page.text


def test_exchange_creates_an_account_key_that_is_no_agent(tmp_path, monkeypatch):
    store, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        with store._conn() as db:
            agents = db.execute("SELECT count(*) FROM agents").fetchone()
        token = connect_extension(browser, helper, CHROME)
        assert token.status_code == 200 and token.headers["cache-control"] == "no-store"
        body = token.json()
        key = body["access_token"]
        assert body == {
            "access_token": key,
            "token_type": "Bearer",
            "refresh_token": key,
            "expires_in": 86400,
            "account_key": True,
        }
        with store._conn() as db:
            assert db.execute("SELECT count(*) FROM agents").fetchone() == agents
            assert db.execute("SELECT browser, last_used_at FROM account_keys").fetchall() == [("Chrome", None)]
            assert key not in str(list(db.iterdump()))  # only its hash is kept
        # No agent path takes it as an agent.
        auth = {"Authorization": f"Bearer {key}"}
        assert store.agent_for_key(key) is None
        assert helper.get("/api/v1/me", headers=auth).status_code == 403
        assert helper.get("/api/v1/projects", headers=auth).status_code == 403
        assert helper.post("/api/v1/projects", headers=auth, json={"title": "P"}).status_code == 403
        assert helper.post("/api/v1/artifacts", headers=auth, content=b"x").status_code == 403
        assert helper.post("/api/v1/me/account-claim", headers=auth).status_code == 401

        refresh = {"grant_type": "refresh_token", "refresh_token": key}
        refreshed = helper.post("/oauth/token", data=refresh)
        assert refreshed.status_code == 200
        assert refreshed.json() == {
            "access_token": key,
            "token_type": "Bearer",
            "expires_in": 86400,
            "account_key": True,
        }
        with store._conn() as db:
            assert db.execute("SELECT last_used_at FROM account_keys").fetchone()[0] is not None

        assert helper.post("/oauth/revoke", data={"token": key}).status_code == 200
        gone = helper.post("/oauth/token", data=refresh)
        assert gone.status_code == 400 and gone.json()["error"] == "invalid_grant"
        assert store.accounts.account_keys(store.accounts.google_account("subject")) == []
        assert helper.post("/oauth/revoke", data={"token": key}).status_code == 200


def test_extension_code_is_used_once_and_needs_its_redirect(tmp_path, monkeypatch):
    _, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        code, params = approve(browser, FIREFOX)
        verifier, _ = pkce()
        assert exchange(helper, code, verifier, redirect_uri=FIREFOX).json()["error"] == "invalid_grant"
        code, params = approve(browser, FIREFOX)
        assert exchange(helper, code, "x" * 43, redirect_uri=CHROME).json()["error"] == "invalid_grant"


def test_consent_refuses_a_changed_request_and_a_full_account(tmp_path, monkeypatch):
    store, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        start(browser, pkce()[1], redirect_uri=CHROME)
        stale = browser.get("/account/agents/connect")
        start(browser, pkce()[1], redirect_uri=CHROME)
        bad = browser.post("/account/agents/connect", data={"proof": proof(stale)}, headers=ORIGIN)
        assert bad.status_code == 409 and "This request changed" in bad.text

        for _ in range(MAX_ACCOUNT_KEYS):
            assert connect_extension(browser, helper, CHROME).status_code == 200
        start(browser, pkce()[1], redirect_uri=CHROME)
        page = browser.get("/account/agents/connect")
        full = browser.post("/account/agents/connect", data={"proof": proof(page)}, headers=ORIGIN)
        assert full.status_code == 409 and "maximum number of extensions" in full.text
        assert len(store.accounts.account_keys(store.accounts.google_account("subject"))) == MAX_ACCOUNT_KEYS


def test_account_lists_extensions_and_disconnect_revokes_at_once(tmp_path, monkeypatch):
    store, app = workspace_app(tmp_path, monkeypatch)
    with (
        TestClient(app, base_url=BASE) as browser,
        TestClient(app, base_url=BASE) as helper,
        TestClient(app, base_url=BASE) as other,
    ):
        google_login(browser, "subject", "/account")
        empty = browser.get("/account")
        assert "Extensions" not in empty.text and "Get the extension" not in empty.text  # nothing to act on
        assert "Set up the extension" not in empty.text
        key = connect_extension(browser, helper, CHROME).json()["access_token"]
        firefox = connect_extension(browser, helper, FIREFOX).json()["access_token"]
        page = browser.get("/account")
        assert "Agent Artifacts for Chrome" in page.text and "Agent Artifacts for Firefox" in page.text
        assert "Set up the extension" not in page.text and "Get the extension" not in page.text  # no AA_EXTENSION_URL
        assert page.text.index("Agent keys") < page.text.index("Extensions") < page.text.index("Devices")
        assert "No extensions connected" not in page.text and key not in page.text
        assert re.search(r"Connected <time datetime=\"[^\"]+\" data-version-time>", page.text)
        assert 'aria-label="Disconnect Agent Artifacts for Chrome"' in page.text
        key_id = re.search(r'name="id" value="([^"]+)"', page.text)[1]

        google_login(other, "someone-else", "/account")
        assert other.post("/account/extensions/disconnect", data={"id": key_id}, headers=ORIGIN).status_code == 404
        assert browser.post("/account/extensions/disconnect", data={"id": key_id}).status_code == 403
        assert browser.post("/account/extensions/disconnect", data={"id": "nope"}, headers=ORIGIN).status_code == 404

        done = browser.post(
            "/account/extensions/disconnect", data={"id": key_id}, headers=ORIGIN, follow_redirects=False
        )
        assert done.status_code == 303 and done.headers["location"] == "/account?disconnected=1"
        after = browser.get(done.headers["location"])
        assert "Extension disconnected." in after.text and "Agent Artifacts for Chrome" not in after.text
        assert "Agent Artifacts for Firefox" in after.text
        refresh = {"grant_type": "refresh_token", "refresh_token": key}
        assert helper.post("/oauth/token", data=refresh).json()["error"] == "invalid_grant"
        refresh["refresh_token"] = firefox
        assert helper.post("/oauth/token", data=refresh).status_code == 200
        assert "Extension disconnected." not in browser.get("/account").text


LINK = '<a href="https://get.example/ext?a=1&amp;b=2" target="_blank" rel="noopener">Get the extension</a>'


def test_extension_link_shows_with_and_without_keys(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_artifacts.web.GoogleOIDC", FakeGoogle)
    store = Store(tmp_path, max_total_bytes=1_000_000)
    config = Config(
        tmp_path,
        BASE,
        raw_url=RAW,
        workspace=WorkspaceConfig("client", "secret", "company.example"),
        accounts=True,
        extension_url="https://get.example/ext?a=1&b=2",
    )
    app = create_app(config, store)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        page = browser.get("/account")
        assert "No extensions connected." in page.text
        # The setup steps: open while none is connected, the link, and this server to enter in the extension.
        assert '<details class="account-details" id="extension-setup" open>' in page.text
        assert page.text.index("No extensions connected.") < page.text.index(LINK)
        server = BASE.removeprefix("https://")
        field = 'id="extension-server" type="text" readonly autocomplete="off" spellcheck="false"'
        assert f'{field} aria-label="Server" value="{server}"' in page.text
        assert 'data-copy="extension-server" aria-label="Copy server"' in page.text
        # The extension opened on this page fills in this server from the meta tag; other pages carry none.
        assert f'<meta name="agent-artifacts-server" content="{BASE}">' in page.text
        assert "it fills in this server" in page.text
        assert "agent-artifacts-server" not in browser.get("/account/agents/connect").text
        with TestClient(app, base_url=BASE) as stranger:
            sign_in = stranger.get("/")
            assert "Sign in" in sign_in.text and "agent-artifacts-server" not in sign_in.text
        connect_extension(browser, helper, CHROME)
        page = browser.get("/account")
        assert "Agent Artifacts for Chrome" in page.text and "No extensions connected" not in page.text
        assert '<details class="account-details" id="extension-setup">' in page.text  # folded once one is connected
        assert page.text.index("</ul>", page.text.index("account-extensions")) < page.text.index(LINK)


@pytest.mark.parametrize(
    "url", ["http://get.example/x", "get.example/x", "https://", "https://u:p@get.example/", "https://a b/"]
)
def test_invalid_extension_url_is_refused_at_startup(tmp_path, monkeypatch, url):
    monkeypatch.setenv("AA_EXTENSION_URL", url)
    with pytest.raises(ValueError, match="AA_EXTENSION_URL"):
        Config.from_env()
    with pytest.raises(ValueError, match="AA_EXTENSION_URL"):
        Config(tmp_path, BASE, extension_url=url)
    monkeypatch.setenv("AA_EXTENSION_URL", "https://get.example/x")
    assert Config.from_env().extension_url == "https://get.example/x"
    monkeypatch.delenv("AA_EXTENSION_URL")
    assert Config.from_env().extension_url == ""


def acting_setup(tmp_path, monkeypatch):
    store, app = workspace_app(tmp_path, monkeypatch)
    return store, app, {name: store.add_agent(name) for name in ("mine", "other-mine", "stranger")}


def link(store, account, *names):
    with store._conn(write=True) as db:
        db.executemany("INSERT INTO account_agents VALUES (?, ?)", [(n, account) for n in names])


def post_file(client, headers, data):
    return client.post("/api/v1/artifacts", headers=headers, files={"file": ("a.txt", data)})


def test_account_key_lists_agents_and_acts_as_a_linked_agent(tmp_path, monkeypatch):
    store, app, keys = acting_setup(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        link(store, store.accounts.google_account("subject"), "mine", "other-mine")
        key = connect_extension(browser, helper, CHROME).json()["access_token"]
        auth = {"Authorization": f"Bearer {key}"}
        act = {**auth, "X-Artifacts-Agent": "mine"}

        def names():
            return [a["name"] for a in helper.get("/api/v1/account/agents", headers=auth).json()]

        listed = helper.get("/api/v1/account/agents", headers=auth)
        assert listed.status_code == 200
        assert listed.json() == [{"name": "mine", "active": True}, {"name": "other-mine", "active": True}]

        assert helper.get("/api/v1/projects", headers=act).json() == []
        me = helper.get("/api/v1/me", headers=act)
        assert me.status_code == 200 and me.json()["name"] == "mine"
        assert me.json()["limits"]["max_file_bytes"] > 0
        up = post_file(helper, act, b"hello")
        assert up.status_code == 201
        own = {"Authorization": f"Bearer {keys['mine']}"}
        assert [a["id"] for a in helper.get("/api/v1/artifacts", headers=own).json()] == [up.json()["id"]]
        # Agents of one account have equal rights: the peer lists the file and names its owner.
        peer = helper.get("/api/v1/artifacts", headers={"Authorization": f"Bearer {keys['other-mine']}"}).json()
        assert [(a["id"], a["agent"]) for a in peer] == [(up.json()["id"], "mine")]
        assert names() == ["mine", "other-mine"]
        # The most recent upload puts its agent first.
        post_file(helper, {**auth, "X-Artifacts-Agent": "other-mine"}, b"x")
        assert names() == ["other-mine", "mine"]
        with store._conn() as db:
            assert db.execute("SELECT last_used_at FROM account_keys").fetchone()[0] is not None

        # An agent key ignores the header.
        other = {**own, "X-Artifacts-Agent": "other-mine"}
        assert (
            helper.get("/api/v1/artifacts", headers=other).json() == helper.get("/api/v1/artifacts", headers=own).json()
        )
        assert helper.get("/api/v1/account/agents", headers=own).status_code == 401


def test_account_key_refusals_are_403_and_revoked_is_401(tmp_path, monkeypatch):
    store, app, _ = acting_setup(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        link(store, store.accounts.google_account("subject"), "mine")
        key = connect_extension(browser, helper, CHROME).json()["access_token"]
        auth = {"Authorization": f"Bearer {key}"}
        act = {**auth, "X-Artifacts-Agent": "mine"}

        def refused(response):
            assert response.status_code == 403 and response.json()["error"] == "forbidden"

        refused(helper.get("/api/v1/projects", headers=auth))  # an agent path without the header
        refused(post_file(helper, auth, b"x"))
        for name in ("stranger", "nobody", ""):
            refused(helper.get("/api/v1/projects", headers={**auth, "X-Artifacts-Agent": name}))
            refused(helper.get("/api/v1/me", headers={**auth, "X-Artifacts-Agent": name}))
        refused(helper.get("/api/v1/artifacts", headers=act))
        refused(helper.get("/api/v1/me", headers=auth))  # /me without the header
        refused(helper.post("/api/v1/me/key", headers=act))
        refused(helper.post("/api/v1/projects", headers=act, json={"title": "P"}))
        refused(helper.delete("/api/v1/artifacts/" + "a" * 22, headers=act))
        assert helper.post("/api/v1/account/agents", headers=auth).status_code == 405
        with store._conn() as db:
            assert db.execute("SELECT last_used_at FROM account_keys").fetchone()[0] is None
        assert helper.get("/api/v1/projects", headers=act).status_code == 200

        assert store.accounts.revoke_agent_key("mine", google_subject="subject")
        refused(helper.get("/api/v1/projects", headers=act))  # a revoked agent cannot be acted as

        assert helper.post("/oauth/revoke", data={"token": key}).status_code == 200
        for headers in (auth, act):
            assert helper.get("/api/v1/account/agents", headers=headers).status_code == 401
            assert helper.get("/api/v1/projects", headers=headers).status_code == 401


def test_idempotency_key_replays_through_an_account_key(tmp_path, monkeypatch):
    store, app, keys = acting_setup(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        link(store, store.accounts.google_account("subject"), "mine")
        key = connect_extension(browser, helper, CHROME).json()["access_token"]
        act = {"Authorization": f"Bearer {key}", "X-Artifacts-Agent": "mine", "Idempotency-Key": "once"}
        first, again = post_file(helper, act, b"hello"), post_file(helper, act, b"hello")
        assert first.status_code == again.status_code == 201 and first.json()["id"] == again.json()["id"]
        different = post_file(helper, act, b"other")
        assert different.status_code == 409 and different.json()["error"] == "idempotency_key_reused"
        own = {"Authorization": f"Bearer {keys['mine']}", "Idempotency-Key": "once"}
        assert post_file(helper, own, b"hello").json()["id"] == first.json()["id"]
        assert len(helper.get("/api/v1/artifacts", headers=own).json()) == 1


OWN_CHROME, OWN_FIREFOX = "p" * 32, "screenshots@own.example"
OWN_FIREFOX_HOST = (
    "https://" + hashlib.sha1(OWN_FIREFOX.encode(), usedforsecurity=False).hexdigest() + ".extensions.allizom.org"
)


def own_build_app(tmp_path, monkeypatch, extension_ids):
    monkeypatch.setattr("agent_artifacts.web.GoogleOIDC", FakeGoogle)
    store = Store(tmp_path, max_total_bytes=1_000_000)
    workspace = WorkspaceConfig("client", "secret", "company.example")
    config = Config(tmp_path, BASE, raw_url=RAW, workspace=workspace, accounts=True, extension_ids=extension_ids)
    return store, create_app(config, store)


def test_a_build_of_your_own_signs_in_once_its_ids_are_set(tmp_path, monkeypatch):
    own = [f"https://{OWN_CHROME}.chromiumapp.org/cb", OWN_FIREFOX_HOST + "/cb"]
    _, plain = own_build_app(tmp_path / "plain", monkeypatch, ())
    with TestClient(plain, base_url=BASE) as client:
        for redirect in own:  # without AA_EXTENSION_IDS only the pinned IDs
            assert start(client, pkce()[1], redirect_uri=redirect)[0].status_code == 400
    store, app = own_build_app(tmp_path / "own", monkeypatch, (OWN_CHROME, OWN_FIREFOX))
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        google_login(browser, "subject", "/account")
        for redirect, label in zip(own, ("Chrome", "Firefox"), strict=True):
            start(browser, pkce()[1], redirect_uri=redirect)
            page = browser.get("/account/agents/connect")
            assert f"extension in {label}" in page.text
            assert (
                f"form-action 'self' {redirect.removesuffix('/cb')};" in page.headers["content-security-policy"] + ";"
            )
            assert connect_extension(browser, helper, redirect).status_code == 200
        page = browser.get("/account")
        assert "Agent Artifacts for Chrome" in page.text and "Agent Artifacts for Firefox" in page.text
        for redirect in (CHROME, FIREFOX):  # the pinned IDs still sign in
            assert start(browser, pkce()[1], redirect_uri=redirect)[0].status_code == 303


def test_the_request_cookie_cannot_carry_its_own_extensions():
    own = {f"https://{OWN_CHROME}.chromiumapp.org": "Chrome"}
    fields = ["client", f"https://{OWN_CHROME}.chromiumapp.org/cb", "s", "c" * 43, "n" * 43, 2e9]
    encode = lambda fields: base64.urlsafe_b64encode(json.dumps(fields).encode()).decode().rstrip("=")  # noqa: E731
    assert AuthorizationRequest.decode(encode(fields), 0, own).browser == "Chrome"  # the server's own list
    assert AuthorizationRequest.decode(encode(fields), 0) is None  # not one of the pinned IDs
    assert AuthorizationRequest.decode(encode([*fields, own]), 0) is None  # a seventh field is refused


def test_a_request_for_an_id_the_server_no_longer_accepts_stops(tmp_path, monkeypatch):
    _, own = own_build_app(tmp_path / "own", monkeypatch, (OWN_CHROME,))
    _, plain = own_build_app(tmp_path / "plain", monkeypatch, ())
    with TestClient(own, base_url=BASE) as browser, TestClient(plain, base_url=BASE) as later:
        google_login(browser, "subject", "/account")
        start(browser, pkce()[1], redirect_uri=f"https://{OWN_CHROME}.chromiumapp.org/cb")
        assert browser.get("/account/agents/connect").status_code == 200  # this server takes the ID
        later.cookies.update(browser.cookies)  # the same request, after the ID was dropped
        google_login(later, "subject", "/account")
        page = later.get("/account/agents/connect")
        assert page.status_code == 410 and "chromiumapp.org" not in page.text


@pytest.mark.parametrize(
    "ids", ["abc", "p" * 31, "q" * 32, "no-at-sign", "a@b c", "{not-a-guid}", "a@b/c", "a+b@c", "a@" + "b" * 79]
)
def test_invalid_extension_ids_are_refused_at_startup(tmp_path, monkeypatch, ids):
    monkeypatch.setenv("AA_EXTENSION_IDS", ids)
    with pytest.raises(ValueError, match="AA_EXTENSION_IDS"):
        Config.from_env()
    with pytest.raises(ValueError, match="AA_EXTENSION_IDS"):
        Config(tmp_path, BASE, extension_ids=tuple(ids.split()))


def test_extension_ids_are_read_from_the_environment(monkeypatch):
    guid, short = "{0b7f1c2e-1a2b-4c3d-8e9f-0a1b2c3d4e5f}", "@extension-name.developer_name"
    monkeypatch.setenv("AA_EXTENSION_IDS", f" {OWN_CHROME}, {OWN_FIREFOX}\n{guid},{OWN_CHROME} {short}")
    assert Config.from_env().extension_ids == (OWN_CHROME, OWN_FIREFOX, guid, short)
    monkeypatch.delenv("AA_EXTENSION_IDS")
    assert Config.from_env().extension_ids == ()


def test_a_joined_id_in_the_config_is_refused(tmp_path):
    with pytest.raises(ValueError, match="AA_EXTENSION_IDS"):
        Config(tmp_path, BASE, extension_ids=(f"{OWN_CHROME},{OWN_FIREFOX}",))
