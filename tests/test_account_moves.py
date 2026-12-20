"""Moves between the two folders from the account page; never contacts Google."""

import pytest
from test_drive_web import upload
from test_own_folder import home  # noqa: F401 (a fixture)
from test_place_moves import moves, project  # noqa: F401 (moves is a fixture)
from test_workspace_drive import DATA, env, login  # noqa: F401 (env is a fixture)
from test_workspace_web import MAIN

SAME = {"Origin": MAIN}
LINK = "https://drive.google.com/drive/folders/"


def send(client, headers=SAME, **fields):
    return client.post("/account/move", headers=headers, data=fields, follow_redirects=False)


def where(client, key):
    return {a["id"]: a["place"] for a in client.get("/api/v1/artifacts", headers=key).json()}


def test_a_project_and_a_file_there_and_back(moves):  # noqa: F811
    client, store, folder, key, root = moves
    item = project(client, key, "Plan & <b>")
    inside = [upload(client, key, f"{n}.txt", DATA, project=item).json()["id"] for n in "ab"]
    file = upload(client, key, "c.txt", DATA, title="Report").json()["id"]
    page = client.get("/account").text
    assert page.count(">Move to my folder<") == 2 and "Move to the shared folder…" not in page  # not for files inside
    for kind, target, title in (("project", item, "Plan &amp; &lt;b&gt;"), ("file", file, "Report")):
        done = send(client, kind=kind, target=target, place="own")
        assert done.status_code == 303
        assert done.headers["location"] == f"/account?moved={kind}&item={target}#account-undo-move"
        page = client.get(done.headers["location"]).text
        assert f"Moved to your folder · {title}" in page and "can still open" not in page
    assert set(where(client, key).values()) == {"own"} and page.count("Move to the shared folder…") == 2
    assert "will be able to open its 2 files, their earlier versions and comments." in page
    assert "will be able to open it, its earlier versions and comments." in page

    asked = send(client, kind="project", target=item, place="shared")  # without scripts a page asks
    assert asked.status_code == 200 and "Move “Plan &amp; &lt;b&gt;” to the shared folder?" in asked.text
    assert "open its 2 files" in asked.text and where(client, key)[inside[0]] == "own"
    done = send(client, kind="project", target=item, place="shared", confirm="1")
    page = client.get(done.headers["location"]).text
    assert "Moved to the shared folder · Plan" in page and 'id="account-undo-move"' not in page
    assert where(client, key) == {inside[0]: "shared", inside[1]: "shared", file: "own"}


@pytest.mark.parametrize("told", [True, False])
def test_the_page_tells_who_still_has_access(moves, told, monkeypatch):  # noqa: F811
    client, store, folder, key, root = moves
    item = project(client, key)
    upload(client, key, "a.txt", DATA, project=item)
    home_id = store.drive_layout.project_access(item)[0]
    folder.direct[home_id] = ["guest"]
    if not told:
        monkeypatch.setattr("agent_artifacts.drive_project_moves.shared_directly", lambda *a, **k: None)
    done = send(client, kind="project", target=item, place="own").headers["location"]
    page = client.get(done).text
    note = "Some people were given access directly" if told else "Google Drive did not say who else can open “Plan”"
    assert note in page and f'href="{LINK}{home_id}"' in page


def test_only_the_person_from_this_page_moves_their_own(moves):  # noqa: F811
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, project=item).json()["id"]
    fields = {"kind": "project", "target": item, "place": "own"}
    assert send(client, {}, **fields).status_code == 403
    assert send(client, {"Origin": "https://elsewhere.example"}, **fields).status_code == 403
    for bad in (
        fields | {"place": "ask"},
        fields | {"kind": "folder"},
        fields | {"target": "a" * 22},
        fields | {"target": "../x"},
        fields | {"more": "1"},
        fields | {"kind": "file", "target": file},  # it goes with its project
    ):
        assert send(client, **bad).status_code == 404
    client.cookies.clear()
    login(client, "viewer")
    assert send(client, **fields).status_code == 404
    loose = upload(client, key, "b.txt", DATA).json()["id"]  # somebody else's file outside a project
    assert send(client, kind="file", target=loose, place="own").status_code == 404
    assert "Moved" not in client.get(f"/account?moved=project&item={item}&people=1").text
    client.cookies.clear()
    assert send(client, **fields).status_code in (303, 401)  # signed out
    assert where(client, key) == {file: "shared", loose: "shared"}


def test_what_is_in_the_archive_is_not_moved(moves):  # noqa: F811
    client, store, folder, key, root = moves
    item = project(client, key)
    upload(client, key, "a.txt", DATA, project=item)
    loose = upload(client, key, "b.txt", DATA).json()["id"]
    for kind, target in (("projects", item), ("artifacts", loose)):
        assert client.patch(f"/api/v1/{kind}/{target}", headers=key, json={"archived": True}).status_code == 200
    before = store.drive_layout.root_of_project(item), store.drive_layout.root_of_file(loose)
    for kind, target in (("project", item), ("file", loose)):
        assert send(client, kind=kind, target=target, place="own").status_code == 404
    assert (store.drive_layout.root_of_project(item), store.drive_layout.root_of_file(loose)) == before


def test_what_went_wrong_is_said_on_the_page(moves):  # noqa: F811
    client, store, folder, key, root = moves
    item = project(client, key)
    upload(client, key, "a.txt", DATA, project=item)
    for outcome, status, text in (
        (403, 403, "Plan: Google Drive refused to move it with your account."),
        ("made", 503, "Plan: Google Drive did not answer."),
        (None, 409, "Plan: Something of it is being saved or moved."),
    ):
        folder.on_move = lambda outcome=outcome: outcome
        answer = send(client, kind="project", target=item, place="own")
        assert answer.status_code == status and text in answer.text
    busy = client.post("/account/delete", headers=SAME, data={"kind": "project", "target": item})
    assert busy.status_code == 409 and "It is being saved or moved." in busy.text


def test_without_an_own_folder_there_is_nothing_to_move(home):  # noqa: F811
    client, store, folder, key, own, account = home
    item = project(client, key)
    assert "/account/move" not in client.get("/account").text
    refused = send(client, kind="project", target=item, place="own")
    assert refused.status_code == 409 and "You have no folder of your own here now." in refused.text
