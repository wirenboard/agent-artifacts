"""The Idempotency-Key header of POST /api/v1/artifacts."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from starlette.testclient import TestClient

from agent_artifacts.config import Config
from agent_artifacts.store import UPLOAD_KEY_SECONDS, Store
from agent_artifacts.web import create_app


@pytest.fixture
def env(tmp_path):
    config = Config(data_dir=tmp_path, public_url="https://art.example.org")
    store = Store(tmp_path, max_total_bytes=config.max_total_bytes)
    keys = {name: store.add_agent(name) for name in ("alice", "bob")}
    with TestClient(create_app(config, store)) as client:
        yield client, store, keys


def post(client, agent_key, key, data=b"one", **fields):
    headers = {"Authorization": f"Bearer {agent_key}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/api/v1/artifacts", headers=headers, files={"file": ("a.txt", data)}, data=fields)


def count(store, agent):
    return len(store.list(agent))


def test_retry_returns_the_first_artifact_and_creates_nothing(env):
    client, store, keys = env
    first = post(client, keys["alice"], "k1", title="T")
    again = post(client, keys["alice"], "k1", title="T")
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]
    assert count(store, "alice") == 1


def test_without_a_key_every_upload_is_new(env):
    client, store, keys = env
    assert post(client, keys["alice"], None).json()["id"] != post(client, keys["alice"], None).json()["id"]


@pytest.mark.parametrize("bad", ["", "a b", "x" * 256, "a\x7fb"])
def test_bad_key_is_refused(env, bad):
    client, store, keys = env
    response = post(client, keys["alice"], bad)
    assert response.status_code == 400 and response.json()["error"] == "bad_request"
    assert count(store, "alice") == 0


@pytest.mark.parametrize("change", [{"data": b"two"}, {"title": "Other"}, {"name": "b.txt"}])
def test_same_key_with_another_request_conflicts(env, change):
    client, store, keys = env
    post(client, keys["alice"], "k", title="T")
    response = post(client, keys["alice"], "k", **{"title": "T"} | change)
    assert response.status_code == 409 and response.json()["error"] == "idempotency_key_reused"
    assert count(store, "alice") == 1


def test_keys_are_per_agent(env):
    client, store, keys = env
    assert post(client, keys["alice"], "k").json()["id"] != post(client, keys["bob"], "k").json()["id"]


def test_current_json_is_returned_and_a_deleted_artifact_is_not_found(env):
    client, store, keys = env
    first = post(client, keys["alice"], "k").json()
    headers = {"Authorization": f"Bearer {keys['alice']}"}
    client.patch(f"/api/v1/artifacts/{first['id']}", headers=headers, json={"title": "New"})
    assert post(client, keys["alice"], "k").json()["title"] == "New"
    client.delete(f"/api/v1/artifacts/{first['id']}", headers=headers)
    assert post(client, keys["alice"], "k").status_code == 404


def test_a_refused_upload_frees_the_key(env):
    client, store, keys = env
    assert post(client, keys["alice"], "k", project="missing").status_code == 404
    assert post(client, keys["alice"], "k").status_code == 201


def test_rows_expire_after_a_day(env):
    client, store, keys = env
    first = post(client, keys["alice"], "k").json()
    now = store.clock()
    store.clock = lambda: now + UPLOAD_KEY_SECONDS + 1
    assert post(client, keys["alice"], "k").json()["id"] != first["id"]


def test_concurrent_requests_create_one_artifact(env):
    client, store, keys = env
    put = store.put

    def slow(*args, **kwargs):
        time.sleep(0.5)
        return put(*args, **kwargs)

    store.put = slow
    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(lambda _: post(client, keys["alice"], "k"), range(4)))
    assert {r.status_code for r in responses} == {201}
    assert len({r.json()["id"] for r in responses}) == 1
    assert count(store, "alice") == 1
