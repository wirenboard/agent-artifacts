"""Agents linked to one account have equal rights on each other's files and projects."""

import pytest
from starlette.testclient import TestClient

from agent_artifacts.config import Config
from agent_artifacts.store import Store, hash_key
from agent_artifacts.web import create_app


@pytest.fixture
def env(tmp_path):
    config = Config(data_dir=tmp_path, public_url="https://art.example.org", max_file_bytes=1000)
    store = Store(tmp_path, max_total_bytes=10**6)
    keys = {name: store.add_agent(name) for name in ("pc", "laptop", "stranger")}
    # pc and laptop are one person's; stranger is someone else's.
    a = store.accounts
    first = a.claim_agent(a.issue_claim(hash_key(keys["pc"])))
    a.claim_agent(a.issue_claim(hash_key(keys["laptop"])), device_token=first.device_token)
    a.claim_agent(a.issue_claim(hash_key(keys["stranger"])))
    with TestClient(create_app(config, store)) as client:
        yield client, store, keys


MISSING = "A" * 22


def auth(key):
    return {"Authorization": f"Bearer {key}"}


def make(client, key):
    project = client.post("/api/v1/projects", headers=auth(key), json={"title": "Spec"}).json()
    art = client.post(
        "/api/v1/artifacts", headers=auth(key), data={"project": project["id"]}, files={"file": ("a.txt", b"hello")}
    ).json()
    return project, art


def test_peer_lists_and_reads_files_and_projects(env):
    client, _, keys = env
    project, art = make(client, keys["pc"])
    listed = client.get("/api/v1/artifacts", headers=auth(keys["laptop"])).json()
    assert [(a["id"], a["agent"]) for a in listed] == [(art["id"], "pc")]
    projects = client.get("/api/v1/projects", headers=auth(keys["laptop"])).json()
    assert [(p["id"], p["agent"]) for p in projects] == [(project["id"], "pc")]
    detail = client.get(f"/api/v1/projects/{project['id']}", headers=auth(keys["laptop"])).json()
    assert detail["agent"] == "pc" and [a["id"] for a in detail["artifacts"]] == [art["id"]]
    assert client.get(f"/api/v1/projects/{project['id']}/summary", headers=auth(keys["laptop"])).status_code == 200
    content = client.get(f"/api/v1/artifacts/{art['id']}/content", headers=auth(keys["laptop"]))
    assert content.status_code == 200 and content.content == b"hello"
    assert client.get(f"/api/v1/artifacts/{art['id']}/comments", headers=auth(keys["laptop"])).status_code == 200


def test_own_files_carry_no_agent_field(env):
    client, _, keys = env
    make(client, keys["pc"])
    listed = client.get("/api/v1/artifacts", headers=auth(keys["pc"])).json()
    assert len(listed) == 1 and "agent" not in listed[0]


def test_peer_replaces_edits_and_renames_but_owner_stays(env):
    client, store, keys = env
    project, art = make(client, keys["pc"])
    h = auth(keys["laptop"])
    replaced = client.put(f"/api/v1/artifacts/{art['id']}", headers=h, files={"file": ("a.txt", b"new")})
    assert replaced.status_code == 200
    revision = replaced.json()["revision"]
    assert revision != art["revision"]
    by_content = client.put(
        f"/api/v1/artifacts/{art['id']}/content",
        headers={**h, "If-Match": f'"{revision}"'},
        files={"file": ("a.txt", b"newer")},
    )
    assert by_content.status_code == 200
    assert client.get(f"/api/v1/artifacts/{art['id']}/content", headers=auth(keys["pc"])).content == b"newer"
    edited = client.patch(f"/api/v1/artifacts/{art['id']}", headers=h, json={"title": "Renamed"})
    assert edited.status_code == 200 and edited.json()["title"] == "Renamed"
    renamed = client.patch(f"/api/v1/projects/{project['id']}", headers=h, json={"title": "Spec 2"})
    assert renamed.status_code == 200 and renamed.json()["title"] == "Spec 2"
    assert store.get(art["id"]).owner == "pc"
    assert store.list("laptop") == []


def test_stale_revision_still_conflicts_for_a_peer(env):
    client, _, keys = env
    _, art = make(client, keys["pc"])
    stale = client.put(
        f"/api/v1/artifacts/{art['id']}/content",
        headers={**auth(keys["laptop"]), "If-Match": '"' + "0" * 32 + '"'},
        files={"file": ("a.txt", b"x")},
    )
    assert stale.status_code == 412


def test_peer_comments_replies_resolves_and_deletes(env):
    client, store, keys = env
    project, art = make(client, keys["pc"])
    h = auth(keys["laptop"])
    posted = client.post(f"/api/v1/artifacts/{art['id']}/comments", headers=h, json={"text": "AI: note"})
    assert posted.status_code == 201
    n = posted.json()["n"]
    assert client.post(f"/api/v1/artifacts/{art['id']}/take", headers=h).status_code == 200
    assert (
        client.post(
            f"/api/v1/artifacts/{art['id']}/comments/{n}/reply", headers=h, json={"text": "AI: done"}
        ).status_code
        == 201
    )
    assert (
        client.patch(f"/api/v1/artifacts/{art['id']}/comments/{n}", headers=h, json={"resolved": True}).status_code
        == 200
    )
    assert client.delete(f"/api/v1/artifacts/{art['id']}/comments/{n}", headers=h).status_code == 204
    assert client.delete(f"/api/v1/artifacts/{art['id']}/drafts", headers=h).status_code == 204
    assert client.delete(f"/api/v1/artifacts/{art['id']}", headers=h).status_code == 204
    assert client.get(f"/api/v1/artifacts/{art['id']}/content", headers=auth(keys["pc"])).status_code == 404
    assert client.delete(f"/api/v1/projects/{project['id']}", headers=h).status_code == 204
    assert client.get(f"/api/v1/projects/{project['id']}", headers=auth(keys["pc"])).status_code == 404


def test_other_accounts_and_unlinked_agents_see_nothing(env):
    client, store, keys = env
    project, art = make(client, keys["pc"])
    h = auth(keys["stranger"])
    assert client.get("/api/v1/artifacts", headers=h).json() == []
    assert client.get("/api/v1/projects", headers=h).json() == []
    assert client.get(f"/api/v1/projects/{project['id']}", headers=h).status_code == 404
    assert client.get(f"/api/v1/artifacts/{art['id']}/content", headers=h).status_code == 404
    assert client.put(f"/api/v1/artifacts/{art['id']}", headers=h, files={"file": ("a.txt", b"x")}).status_code == 404
    assert client.patch(f"/api/v1/artifacts/{art['id']}", headers=h, json={"title": "t"}).status_code == 404
    assert client.patch(f"/api/v1/projects/{project['id']}", headers=h, json={"title": "t"}).status_code == 404
    assert client.delete(f"/api/v1/artifacts/{art['id']}", headers=h).status_code == 404
    assert client.post(f"/api/v1/artifacts/{art['id']}/comments", headers=h, json={"text": "x"}).status_code == 404
    loner = store.add_agent("loner")
    assert client.get("/api/v1/artifacts", headers=auth(loner)).json() == []
    assert store.account_peers("loner") == ["loner"]


def test_listings_mix_own_and_peer_items_oldest_first(env):
    client, store, keys = env
    later = store.clock
    project_pc, art_pc = make(client, keys["pc"])
    store.clock = lambda: later() + 10
    project_laptop, art_laptop = make(client, keys["laptop"])
    for me, mirror in (("laptop", ("pc", None)), ("pc", (None, "laptop"))):
        arts = client.get("/api/v1/artifacts", headers=auth(keys[me])).json()
        assert [(a["id"], a.get("agent")) for a in arts] == [
            (art_pc["id"], mirror[0]),
            (art_laptop["id"], mirror[1]),
        ]
        projects = client.get("/api/v1/projects", headers=auth(keys[me])).json()
        assert [(p["id"], p.get("agent")) for p in projects] == [
            (project_pc["id"], mirror[0]),
            (project_laptop["id"], mirror[1]),
        ]


def test_files_go_into_the_project_owners_project_and_never_across_owners(env):
    client, store, keys = env
    project, art = make(client, keys["pc"])
    h = auth(keys["laptop"])
    up = client.post(
        "/api/v1/artifacts", headers=h, data={"project": project["id"]}, files={"file": ("b.txt", b"from laptop")}
    )
    assert up.status_code == 201 and up.json()["agent"] == "pc" and up.json()["project"] == project["id"]
    assert store.get(up.json()["id"]).owner == "pc"
    own = client.post("/api/v1/artifacts", headers=h, files={"file": ("c.txt", b"mine")}).json()
    other = client.post("/api/v1/projects", headers=h, json={"title": "Laptop's"}).json()
    moved = client.patch(f"/api/v1/artifacts/{own['id']}", headers=h, json={"project": project["id"]})
    assert moved.status_code == 409 and moved.json()["error"] == "project_owner_mismatch"
    crossed = client.patch(f"/api/v1/artifacts/{art['id']}", headers=h, json={"project": other["id"]})
    assert crossed.status_code == 409
    assert client.patch(f"/api/v1/artifacts/{own['id']}", headers=h, json={"project": other["id"]}).status_code == 200
    stranger = auth(keys["stranger"])
    refused = client.post(
        "/api/v1/artifacts", headers=stranger, data={"project": project["id"]}, files={"file": ("d.txt", b"x")}
    )
    assert refused.status_code == 404


def test_peer_orders_a_section_of_another_agents_project(env):
    client, _, keys = env
    project = client.post("/api/v1/projects", headers=auth(keys["pc"]), json={"title": "Spec"}).json()
    client.post(
        "/api/v1/artifacts",
        headers=auth(keys["pc"]),
        data={"project": project["id"], "section": "Docs"},
        files={"file": ("a.txt", b"hello")},
    )
    url = f"/api/v1/projects/{project['id']}/sections/order"
    body = {"section": "Docs", "order": 3}
    assert client.put(url, headers=auth(keys["laptop"]), json=body).status_code == 200
    assert client.put(url, headers=auth(keys["stranger"]), json=body).status_code == 404
    detail = client.get(f"/api/v1/projects/{project['id']}", headers=auth(keys["pc"])).json()
    assert detail["sections"] == [{"name": "Docs", "order": 3}]


def test_replay_of_an_upload_into_a_peers_project(env):
    client, store, keys = env
    project, _ = make(client, keys["pc"])
    h = auth(keys["laptop"]) | {"Idempotency-Key": "k1"}
    first, again = (
        client.post("/api/v1/artifacts", headers=h, data={"project": project["id"]}, files={"file": ("b.txt", b"x")})
        for _ in range(2)
    )
    assert first.status_code == again.status_code == 201
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["agent"] == "pc"


def test_put_of_a_file_into_another_owners_project(env):
    client, store, keys = env
    _, art = make(client, keys["pc"])
    h = auth(keys["laptop"])
    mine = client.post("/api/v1/projects", headers=h, json={"title": "Laptop's"}).json()
    r = client.put(
        f"/api/v1/artifacts/{art['id']}", headers=h, data={"project": mine["id"]}, files={"file": ("a.txt", b"v2")}
    )
    assert r.status_code == 409 and r.json()["error"] == "project_owner_mismatch"
    assert store.get(art["id"]).revision == art["revision"]


def test_a_missing_or_foreign_project_is_not_found_for_a_peers_file_too(env):
    client, _, keys = env
    _, art = make(client, keys["pc"])
    foreign, _ = make(client, keys["stranger"])
    h, url = auth(keys["laptop"]), f"/api/v1/artifacts/{art['id']}"
    for project in (MISSING, foreign["id"]):
        assert client.patch(url, headers=h, json={"project": project}).status_code == 404
        assert (
            client.put(url, headers=h, data={"project": project}, files={"file": ("a.txt", b"v2")}).status_code == 404
        )


def test_files_in_a_peers_project_carry_their_owner(env):
    client, _, keys = env
    project, _ = make(client, keys["pc"])
    files = client.get("/api/v1/projects/" + project["id"], headers=auth(keys["laptop"])).json()["artifacts"]
    assert [f.get("agent") for f in files] == ["pc"]


def test_a_missing_file_and_a_peers_project_is_not_found(env):
    client, _, keys = env
    project, _ = make(client, keys["pc"])
    h = auth(keys["laptop"])
    r = client.patch(f"/api/v1/artifacts/{MISSING}", headers=h, json={"project": project["id"]})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


def test_edits_of_a_peers_items_carry_their_owner(env):
    client, _, keys = env
    project, art = make(client, keys["pc"])
    h = auth(keys["laptop"])
    assert client.patch(f"/api/v1/artifacts/{art['id']}", headers=h, json={"title": "T"}).json()["agent"] == "pc"
    assert client.patch(f"/api/v1/projects/{project['id']}", headers=h, json={"title": "T"}).json()["agent"] == "pc"


def test_full_space_names_the_agent_whose_space_it_is(env):
    client, store, keys = env
    project, _ = make(client, keys["pc"])
    for name in ("pc", "laptop"):
        store.set_quota(name, 8)
    h = auth(keys["laptop"])
    file = {"file": ("b.txt", b"four")}
    peer = client.post("/api/v1/artifacts", headers=h, data={"project": project["id"]}, files=file)
    assert peer.status_code == 507
    assert (peer.json()["agent"], peer.json()["used_bytes"]) == ("pc", 5)
    assert "counts against pc" in peer.json()["message"] and "your files" not in peer.json()["message"]
    assert client.post("/api/v1/artifacts", headers=h, files=file).status_code == 201
    own = client.post("/api/v1/artifacts", headers=h, files={"file": ("c.txt", b"fives")})
    assert own.status_code == 507 and "agent" not in own.json()
    assert own.json()["message"].startswith("your files take")


def test_an_upload_into_a_peers_project_is_the_callers_most_recent(env):
    client, store, keys = env
    project, _ = make(client, keys["pc"])
    before = {i.name: i.last_upload_at for i in store.agent_infos()}
    now = store.clock() + 10
    store.clock = lambda: now
    h = auth(keys["laptop"])
    data = {"project": project["id"]}
    assert client.post("/api/v1/artifacts", headers=h, data=data, files={"file": ("b.txt", b"x")}).status_code == 201
    after = {i.name: i.last_upload_at for i in store.agent_infos()}
    assert (after["laptop"], after["pc"]) == (now, before["pc"])
