"""A second agent of one account on Drive-backed files: it writes as itself, the file stays its owner's."""

from urllib.parse import urlsplit

import pytest
from test_drive_moves import transport
from test_drive_project_rename import folder_transport
from test_drive_rename import rename_transport
from test_drive_store import expire
from test_drive_web import upload
from test_review_submissions import browser, submission
from test_workspace_review_routes import endpoint
from test_workspace_review_routes import env as report_env  # noqa: F401


def peer_of(store):
    return {"Authorization": "Bearer " + store.accounts.issue_agent_key("author-2", google_subject="author")}


def test_peer_renames_a_drive_file(report_env, monkeypatch):
    client, store, _, _, _, first, _ = report_env
    patches, _ = rename_transport(report_env, monkeypatch)
    r = client.patch("/api/v1/artifacts/" + first["id"], headers=peer_of(store), json={"title": "By a peer"})
    assert r.status_code == 200 and (r.json()["title"], r.json()["agent"]) == ("By a peer", "author")
    assert len(patches) == 1 and store.get(first["id"]).owner == "author"


def test_peer_moves_a_drive_file_and_finishes_an_expired_move(report_env, monkeypatch):
    client, store, _, keys, _, first, _ = report_env
    peer = peer_of(store)
    item = upload(client, keys["author"], "loose.txt", b"unfiled").json()
    _, revision = store.get_drive(item["id"], owner="author")
    actions = transport(report_env, monkeypatch, lose=(revision.file_id,))
    href, change = "/api/v1/artifacts/" + item["id"], {"project": first["project"]}
    assert client.patch(href, headers=peer, json=change).status_code == 503
    expire(store, item["id"], store.clock() - 1)
    done = client.patch(href, headers=peer, json=change)
    assert done.status_code == 200 and done.json()["project"] == first["project"]
    assert actions == [revision.file_id] and store.get(item["id"]).owner == "author"


def test_order_is_refused_together_with_a_drive_move_or_rename(report_env):
    client, store, _, keys, _, first, _ = report_env
    item = upload(client, keys["author"], "loose.txt", b"unfiled").json()
    href = "/api/v1/artifacts/" + item["id"]
    for change in ({"project": first["project"]}, {"title": "New"}):
        r = client.patch(href, headers=keys["author"], json=change | {"order": 3})
        assert r.status_code == 409 and r.json()["error"] == "storage_conflict"
    assert client.patch(href, headers=keys["author"], json={"order": 3}).json()["order"] == 3


def test_peer_renames_a_drive_project(report_env, monkeypatch):
    client, store, _, _, _, first, _ = report_env
    _, patches = folder_transport(report_env, monkeypatch)
    r = client.patch("/api/v1/projects/" + first["project"], headers=peer_of(store), json={"title": "By a peer"})
    assert r.status_code == 200 and (r.json()["title"], r.json()["agent"]) == ("By a peer", "author")
    assert len(patches) == 1


@pytest.mark.parametrize("report_env", [False], indirect=True)
def test_review_requests_stay_with_the_owners_key(report_env):
    client, store, _, keys, config, first, second = report_env
    peer, path = peer_of(store), urlsplit(first["url"]).path
    headers = browser(client, config, path)
    assert client.post(path + "/review", headers=headers, json=submission(first, "n", text="Note")).status_code == 201
    assert client.post(path + "/review", headers=headers, json=submission(second, "q", close=True)).status_code == 201
    client.cookies.clear()
    project, art = "/api/v1/projects/" + first["project"], "/api/v1/artifacts/" + first["id"]
    for h, asked in ((keys["author"], True), (peer, False)):
        rows = (
            client.get(project, headers=h).json()["artifacts"][0],
            client.get(project + "/summary", headers=h).json()["files"][0],
            client.get(art + "/comments?watch=1", headers=h).json(),
        )
        for row in rows:
            assert (bool(row.get("review_closure")), bool(row.get("review_notes"))) == (asked, asked)
        for source in ("source", "notes/source"):
            assert client.get(endpoint(first, source), headers=h).status_code == (200 if asked else 404)


def test_peer_upload_into_a_drive_project_is_the_callers_most_recent(report_env):
    client, store, _, _, _, first, _ = report_env
    peer = peer_of(store)
    before = {i.name: i.last_upload_at for i in store.agent_infos()}
    made = client.post(
        "/api/v1/artifacts", headers=peer, data={"project": first["project"]}, files={"file": ("p.txt", b"peer")}
    )
    assert made.status_code == 201 and made.json()["agent"] == "author"
    assert store.get_drive(made.json()["id"], owner="author") is not None
    after = {i.name: i.last_upload_at for i in store.agent_infos()}
    assert after["author-2"] is not None and after["author"] == before["author"]
