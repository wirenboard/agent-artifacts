import base64
import hashlib
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient
from test_account_pages import BASE, ORIGIN, RAW, FakeGoogle, google_login, name_field, request_claim, use_claim

from agent_artifacts.accounts import MAX_AGENTS
from agent_artifacts.agent_oauth import (
    CODE_TTL,
    MAX_CODES_PER_ACCOUNT,
    REQUEST_COOKIE,
    REQUEST_TTL,
    Codes,
    Grant,
)
from agent_artifacts.config import Config, WorkspaceConfig
from agent_artifacts.pages import AGENT_NAME_REFUSED
from agent_artifacts.store import Store
from agent_artifacts.web import create_app

CALLBACK = "http://127.0.0.1:47900/callback"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_params(challenge, **extra):
    params = {
        "response_type": "code",
        "client_id": "artifacts-cli",
        "redirect_uri": CALLBACK,
        "state": "st-" + secrets.token_urlsafe(8),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    params.update(extra)
    return {k: v for k, v in params.items() if v is not None}


def start(client, challenge, **extra):
    params = authorize_params(challenge, **extra)
    response = client.get("/oauth/authorize", params=params, follow_redirects=False)
    return response, params


def proof(page):
    return re.search(r'name="proof" value="([a-f0-9]{64})"', page.text)[1]


def connect(client, page, name):
    return client.post(
        "/account/agents/connect",
        data={"name": name, "proof": proof(page)},
        headers=ORIGIN,
        follow_redirects=False,
    )


def callback_params(response):
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith(CALLBACK + "?")
    return {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


def exchange(client, code, verifier, **extra):
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CALLBACK,
        "client_id": "artifacts-cli",
        "code_verifier": verifier,
    }
    form.update(extra)
    return client.post("/oauth/token", data={k: v for k, v in form.items() if v is not None})


def workspace_app(tmp_path, monkeypatch, store=None):
    monkeypatch.setattr("agent_artifacts.web.GoogleOIDC", FakeGoogle)
    store = store or Store(tmp_path, max_total_bytes=1_000_000)
    config = Config(
        tmp_path,
        BASE,
        raw_url=RAW,
        workspace=WorkspaceConfig("client", "secret", "company.example"),
        accounts=True,
    )
    return store, create_app(config, store)


def test_workspace_person_connects_agent_and_helper_gets_its_key(tmp_path, monkeypatch):
    store, app = workspace_app(tmp_path, monkeypatch)
    verifier, challenge = pkce()
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as helper:
        response, params = start(browser, challenge)
        assert response.status_code == 303 and response.headers["location"] == "/account/agents/connect"
        cookie = response.headers["set-cookie"].lower()
        assert all(
            part in cookie
            for part in (
                "__host-aa-agent-connect=",
                "secure",
                "httponly",
                "samesite=lax",
                f"max-age={REQUEST_TTL}",
            )
        )
        signed_out = browser.get("/account/agents/connect", follow_redirects=False)
        assert signed_out.headers["location"] == "/auth/login?return=/account/agents/connect"
        google_login(browser, "verified-subject", "/account/agents/connect")
        page = browser.get("/account/agents/connect")
        assert page.status_code == 200 and "Connect an agent?" in page.text
        assert "person@company.example" in page.text and re.search(r'id="agent-name"[^>]+value="Agent"', page.text)
        csp = page.headers["content-security-policy"]
        assert "form-action 'self' http://127.0.0.1:47900" in csp and "frame-ancestors 'none'" in csp
        assert page.headers["cache-control"] == "no-store"
        cancel = re.search(r'<a href="([^"]+)">Cancel</a>', page.text)[1].replace("&amp;", "&")
        assert parse_qs(urlsplit(cancel).query) == {
            "error": ["access_denied"],
            "state": [params["state"]],
        }
        assert (
            browser.post(
                "/account/agents/connect",
                data={"name": "laptop", "proof": proof(page)},
                follow_redirects=False,
            ).status_code
            == 403
        )
        answer = callback_params(connect(browser, page, "laptop"))
        assert answer["state"] == params["state"] and set(answer) == {"code", "state"}
        assert store.agent_info("laptop") is None  # no key before the exchange
        assert REQUEST_COOKIE not in browser.cookies

        token = exchange(helper, answer["code"], verifier)
        assert token.status_code == 200 and token.headers["cache-control"] == "no-store"
        body = token.json()
        key = body["access_token"]
        assert body == {
            "access_token": key,
            "token_type": "Bearer",
            "refresh_token": key,
            "expires_in": 86400,
            "agent": "laptop",
        }
        me = helper.get("/api/v1/me", headers={"Authorization": f"Bearer {key}"})
        assert me.status_code == 200 and me.json()["name"] == "laptop" and me.json()["admin"] is False
        assert exchange(helper, answer["code"], verifier).json()["error"] == "invalid_grant"
        assert "laptop" in browser.get("/account").text
        assert key not in browser.get("/account").text

        refreshed = helper.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": key,
                "client_id": "artifacts-cli",
            },
        )
        assert refreshed.status_code == 200
        assert refreshed.json() == {
            "access_token": key,
            "token_type": "Bearer",
            "expires_in": 86400,
            "agent": "laptop",
        }

        assert helper.post("/oauth/revoke", data={"token": key}).status_code == 200
        assert helper.get("/api/v1/me", headers={"Authorization": f"Bearer {key}"}).status_code == 401
        gone = helper.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": key})
        assert gone.status_code == 400 and gone.json()["error"] == "invalid_grant"
        assert helper.post("/oauth/revoke", data={"token": key}).status_code == 200
        assert "laptop" in browser.get("/account").text  # revoked, still listed with its files


@pytest.mark.parametrize(
    "change",
    [
        {"redirect_uri": "https://127.0.0.1:47900/callback"},
        {"redirect_uri": "http://localhost:47900/callback"},
        {"redirect_uri": "http://127.0.0.1:80/callback"},
        {"redirect_uri": "http://127.0.0.1:047900/callback"},
        {"redirect_uri": "http://127.0.0.1:47900/callback?x=1"},
        {"redirect_uri": "http://127.0.0.1:47900"},
        {"redirect_uri": "http://evil.example/callback"},
        {"redirect_uri": None},
        {"client_id": "two words"},
        {"client_id": None},
        {"state": None},
        {"state": "has space"},
    ],
)
def test_unverifiable_requests_never_redirect(tmp_path, monkeypatch, change):
    _, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as client:
        response, _ = start(client, pkce()[1], **change)
        assert response.status_code == 400 and "location" not in response.headers
        assert "set-cookie" not in response.headers and "not valid" in response.text


def test_checked_request_errors_go_back_to_the_helper(tmp_path, monkeypatch):
    _, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as client:
        cases = [
            ({"response_type": "token"}, "unsupported_response_type"),
            ({"code_challenge_method": "plain"}, "invalid_request"),
            ({"code_challenge_method": None}, "invalid_request"),
            ({"code_challenge": "short"}, "invalid_request"),
        ]
        for change, error in cases:
            response, params = start(client, pkce()[1], **change)
            assert callback_params(response) == {"error": error, "state": params["state"]}
            assert "set-cookie" not in response.headers
        twice = client.get(
            "/oauth/authorize?" + "&".join(f"{k}={v}" for k, v in authorize_params(pkce()[1]).items()) + "&state=again",
            follow_redirects=False,
        )
        assert twice.status_code == 400 and "location" not in twice.headers


def test_consent_checks_name_proof_and_expiry(tmp_path, monkeypatch):
    now = [time.time()]
    store = Store(tmp_path, max_total_bytes=1_000_000, clock=lambda: now[0])
    _, app = workspace_app(tmp_path, monkeypatch, store)
    verifier, challenge = pkce()
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as other:
        google_login(browser, "subject-a", "/account")
        start(browser, challenge)
        page = browser.get("/account/agents/connect")
        # The page's answers are in the table test below. Another account cannot use this account's form.
        google_login(other, "subject-b", "/account")
        other.cookies.set(REQUEST_COOKIE, browser.cookies.get(REQUEST_COOKIE))
        assert connect(other, page, "fine").status_code == 409
        # A newer request in the same browser replaces the one the old page showed.
        start(browser, pkce()[1])
        assert connect(browser, page, "fine").status_code == 409
        page = browser.get("/account/agents/connect")
        now[0] += REQUEST_TTL + 1
        expired = browser.get("/account/agents/connect")
        assert expired.status_code == 410 and "expired" in expired.text
        assert connect(browser, page, "fine").status_code == 410
        assert browser.get("/oauth/authorize", follow_redirects=False).status_code == 400

        start(browser, challenge)
        code = callback_params(connect(browser, browser.get("/account/agents/connect"), "fine"))["code"]
        now[0] += CODE_TTL + 1
        assert exchange(browser, code, verifier).json()["error"] == "invalid_grant"
        assert store.agent_info("fine") is None


def test_spaces_in_the_name_become_hyphens_and_the_helper_gets_that_name(tmp_path, monkeypatch):
    store, app = workspace_app(tmp_path, monkeypatch)
    verifier, challenge = pkce()
    with TestClient(app, base_url=BASE) as browser:
        google_login(browser, "subject-a", "/account")
        start(browser, challenge)
        page = browser.get("/account/agents/connect")
        field, note = name_field(page.text)
        assert note is None and "aria-invalid" not in field and "aria-describedby" not in field
        code = callback_params(connect(browser, page, " Claude - Code\u00a0 Work "))["code"]
        assert exchange(browser, code, verifier).json()["agent"] == "Claude-Code-Work"
        assert store.agent_info("Claude-Code-Work") is not None and store.agent_info("Claude Code Work") is None


def test_every_answer_on_the_consent_page_is_the_note_under_the_field(tmp_path, monkeypatch):
    store = Store(tmp_path, max_total_bytes=1_000_000)
    store.add_agent("Taken-Name")
    _, app = workspace_app(tmp_path, monkeypatch, store)
    taken = "This agent name is not available. Choose another name."
    full = "This account already has the maximum number of agents."
    changed = "This request changed. Check it again."
    with TestClient(app, base_url=BASE) as browser:
        google_login(browser, "subject-a", "/account")
        start(browser, pkce()[1])
        page = browser.get("/account/agents/connect")
        good = proof(page)
        # typed, proof, agents an account may hold: status, note, the name kept, marked invalid
        cases = (
            ("Агент Claude", good, MAX_AGENTS, 400, AGENT_NAME_REFUSED, "Агент-Claude", True),
            ("", good, MAX_AGENTS, 400, AGENT_NAME_REFUSED, "", True),
            ("Taken - Name", good, MAX_AGENTS, 409, taken, "Taken-Name", True),
            ("Fine  One", good, 0, 409, full, "Fine-One", False),
            ("Fine One", "0" * 64, MAX_AGENTS, 409, changed, "Fine-One", False),
        )
        for typed, sent, limit, status, text, kept, invalid in cases:
            monkeypatch.setattr("agent_artifacts.accounts.MAX_AGENTS", limit)
            answer = browser.post(
                "/account/agents/connect", data={"name": typed, "proof": sent}, headers=ORIGIN, follow_redirects=False
            )
            assert answer.status_code == status and "location" not in answer.headers, typed
            field, note = name_field(answer.text)
            assert note == text and f'value="{kept}"' in field, typed
            assert 'aria-describedby="agent-name-note"' in field and " autofocus" in field
            assert ('aria-invalid="true"' in field) is invalid, typed
            # Under the field, before the action; the text above it is unchanged.
            order = [answer.text.index(part) for part in ("An agent on your computer", field, text, "Connect agent<")]
            assert order == sorted(order) and answer.text.count(text) == 1

        monkeypatch.setattr("agent_artifacts.accounts.MAX_AGENTS", MAX_AGENTS)
        for _ in range(MAX_CODES_PER_ACCOUNT):
            start(browser, pkce()[1])
            callback_params(connect(browser, browser.get("/account/agents/connect"), "spare"))
        start(browser, pkce()[1])
        busy = connect(browser, browser.get("/account/agents/connect"), "spare")
        field, note = name_field(busy.text)
        assert busy.status_code == 503 and note == "Too many connections are waiting. Try again in a minute."
        assert 'aria-describedby="agent-name-note"' in field and "aria-invalid" not in field
        assert 'value="spare"' in field


def test_exchange_checks_the_consented_request(tmp_path, monkeypatch):
    store, app = workspace_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=BASE) as browser:
        google_login(browser, "subject", "/account")

        def code_for(name):
            verifier, challenge = pkce()
            start(browser, challenge)
            return callback_params(connect(browser, browser.get("/account/agents/connect"), name))["code"], verifier

        for wrong in (
            {"code_verifier": pkce()[0]},
            {"redirect_uri": "http://127.0.0.1:47901/callback"},
            {"client_id": "other"},
            {"client_id": None},
        ):
            code, verifier = code_for("agent-x")
            refused = exchange(browser, code, verifier, **wrong)
            assert refused.status_code == 400 and refused.json()["error"] == "invalid_grant"
            # The code is used up even by a wrong attempt.
            assert exchange(browser, code, verifier).json()["error"] == "invalid_grant"
        assert store.agent_info("agent-x") is None

        code, verifier = code_for("raced")
        store.add_agent("raced")
        assert exchange(browser, code, verifier).json()["error"] == "invalid_grant"
        code, verifier = code_for("agent-y")
        assert exchange(browser, code, "short").json()["error"] == "invalid_request"
        assert exchange(browser, code, verifier).status_code == 200

        assert browser.post("/oauth/token", json={"grant_type": "refresh_token"}).json()["error"] == "invalid_request"
        assert browser.post("/oauth/token", data={"grant_type": "password"}).json()["error"] == "unsupported_grant_type"
        assert browser.post("/oauth/token", content="grant_type=a&grant_type=b", headers=FORM).status_code == 400
        assert browser.post("/oauth/token", content="x" * 5000, headers=FORM).status_code == 400
        assert browser.post("/oauth/revoke", data={}).status_code == 400
        admin = store.add_agent("boss", admin=True)
        assert browser.post("/oauth/revoke", data={"token": admin}).status_code == 200
        assert browser.get("/api/v1/me", headers={"Authorization": f"Bearer {admin}"}).status_code == 200


def test_one_account_cannot_hold_every_pending_code():
    now = [1000.0]
    codes = Codes(lambda: now[0])

    def grant(account):
        return Grant(account, "n", "c", "http://127.0.0.1:5000/cb", "x" * 43, now[0] + CODE_TTL)

    held = [codes.issue(grant("a")) for _ in range(MAX_CODES_PER_ACCOUNT)]
    assert all(held) and codes.issue(grant("a")) is None
    assert codes.issue(grant("b"))  # other accounts still connect
    assert codes.take(held[0]).account_id == "a"
    assert codes.issue(grant("a"))  # an exchanged code frees its place
    now[0] += CODE_TTL
    assert all(codes.issue(grant("a")) for _ in range(MAX_CODES_PER_ACCOUNT))


def test_device_account_connects_and_signed_out_browser_goes_home(tmp_path):
    store = Store(tmp_path, max_total_bytes=1_000_000)
    key = store.add_agent("first")
    app = create_app(Config(tmp_path, BASE, raw_url=RAW, accounts=True), store)
    verifier, challenge = pkce()
    with TestClient(app, base_url=BASE) as browser:
        start(browser, challenge)
        assert browser.get("/account/agents/connect", follow_redirects=False).headers["location"] == "/"
        assert use_claim(browser, request_claim(browser, key)).status_code == 303
        page = browser.get("/account/agents/connect")
        assert page.status_code == 200 and "this account" in page.text
        for headers in ({}, {"Origin": "https://other.example"}):
            assert (
                browser.post(
                    "/account/agents/connect",
                    data={"name": "second", "proof": proof(page)},
                    headers=headers,
                    follow_redirects=False,
                ).status_code
                == 403
            )
        code = callback_params(connect(browser, page, "second"))["code"]
        token = exchange(browser, code, verifier).json()["access_token"]
        assert browser.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).json()["name"] == "second"
        assert "second" in browser.get("/account").text
        assert browser.get(RAW + "/oauth/authorize", params=authorize_params(challenge)).status_code == 404
        assert browser.post(RAW + "/oauth/token", data={"grant_type": "refresh_token"}).status_code == 404


def test_without_accounts_there_is_no_agent_connection(tmp_path):
    store = Store(tmp_path, max_total_bytes=1_000_000)
    with TestClient(create_app(Config(tmp_path, BASE), store), base_url=BASE) as client:
        assert client.get("/oauth/authorize", params=authorize_params(pkce()[1])).status_code == 404
        assert client.post("/oauth/token", data={"grant_type": "refresh_token"}).status_code == 404
        assert client.get("/account/agents/connect").status_code == 404
