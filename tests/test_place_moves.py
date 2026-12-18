"""Moving projects and files between the shared folder and a person's own one; never contacts Google."""

import time
import types

import pytest
import requests
from test_drive_storage import Response
from test_drive_web import upload
from test_own_folder import home  # noqa: F401 (a fixture)
from test_workspace_drive import DATA, ROOT, env, login  # noqa: F401 (env is a fixture)

from agent_artifacts.drive_project_moves import DriveProjectMoves
from agent_artifacts.drive_storage import DriveStorage, DriveTransientError
from agent_artifacts.own_folder import PlaceError


@pytest.fixture
def moves(home, monkeypatch):  # noqa: F811
    """The author with an own folder; a colleague sees only the shared one."""
    monkeypatch.setattr("agent_artifacts.web._ERASE_INTERVAL_SECONDS", 3600)
    client, store, folder, key, own, account = home
    root = own.create(account, "author").own
    folder.own_root, folder.shared = root, set()
    return client, store, folder, key, root


def project(client, key, title="Plan", place="shared"):
    return client.post("/api/v1/projects", headers=key, json={"title": title, "place": place}).json()["id"]


def put(client, key, kind, item, place, **more):
    path = f"/api/v1/{'projects' if kind == 'project' else 'artifacts'}/{item}"
    return client.patch(path, headers=key, json={"place": place, **more})


def drive_id(store, item):
    return store.get_drive(item)[1].file_id


def later(store, client, after=301):
    """The service looks again at moves whose outcome it has not seen."""
    real = store.clock
    store.clock = lambda: time.time() + after
    for job in client.app.state.settle_moves:
        job()
    store.clock = real


def status_for(client, who, *paths):
    client.cookies.clear()
    login(client, who)
    found = [client.get(path).status_code for path in paths]
    client.cookies.clear()
    login(client, "author")
    return found


def test_a_project_goes_to_the_own_folder_and_back_with_all_it_has(moves):
    client, store, folder, key, root = moves
    project(client, key, place="own")  # the same name is used there
    item = project(client, key)
    upload(client, key, "x.txt", DATA, project=client.get("/api/v1/projects", headers=key).json()[0]["id"])
    made = [upload(client, key, f"{n}.txt", DATA, project=item, section="Notes").json() for n in "ab"]
    first = made[0]
    assert upload(client, key, "a.txt", b"second", first["id"]).status_code == 200
    client.post(f"/api/v1/artifacts/{first['id']}/comments", headers=key, json={"text": "Look"})
    paths = (f"/p/{item}", f"/a/{first['id']}", first["version_url"].partition("app.example")[2])
    assert status_for(client, "viewer", *paths) == [200, 200, 200]
    home_id, posts = store.drive_layout.project_access(item)[0], folder.folder_posts

    answer = put(client, key, "project", item, "own")
    assert answer.status_code == 200 and answer.json()["place"] == "own" and answer.json()["shared_directly"] is False
    assert folder.entries[home_id]["parents"] == [root] and folder.folder_posts == posts
    assert folder.entries[home_id]["name"] == f"Plan · {item[:8]}"
    assert (
        store.drive_layout.project_access(item)[0] == home_id and store.drive_layout.root_of_file(first["id"]) == root
    )
    assert status_for(client, "viewer", *paths) == [403, 403, 403]  # also what Google allowed a minute ago
    assert client.get(paths[2]).status_code == 200
    assert client.get(f"/a/{first['id']}/download").content == b"second"
    assert len(client.get(f"/api/v1/artifacts/{first['id']}/comments", headers=key).json()) >= 1
    assert upload(client, key, "c.txt", DATA, project=item).json()["place"] == "own"
    assert put(client, key, "project", item, "own").json()["place"] == "own"  # it is there already

    back = put(client, key, "project", item, "shared").json()
    assert back["place"] == "shared" and "shared_directly" not in back and back["files"] == 3
    assert folder.entries[home_id]["parents"] == [ROOT] and folder.entries[home_id]["name"] == "Plan"
    assert status_for(client, "viewer", *paths) == [200, 200, 200]


def test_a_project_without_a_folder_yet_and_one_with_an_old_file(moves):
    client, store, folder, key, root = moves
    item = project(client, key)
    assert put(client, key, "project", item, "own").json()["place"] == "own"
    file = upload(client, key, "a.txt", DATA, project=item).json()
    assert file["place"] == "own" and store.drive_layout.root_of_file(file["id"]) == root
    with store._conn(write=True) as db:  # as files were kept before the folders of projects
        db.execute("DELETE FROM drive_names WHERE artifact_id = ?", (file["id"],))
    refused = put(client, key, "project", item, "shared")
    assert refused.status_code == 409 and refused.json()["error"] == "project_not_movable"


def test_a_file_outside_a_project_moves_alone(moves):
    client, store, folder, key, root = moves
    upload(client, key, "a.txt", DATA, title="Report", place="own")
    item = upload(client, key, "a.txt", DATA, title="Report").json()
    file_id = drive_id(store, item["id"])
    moved = put(client, key, "file", item["id"], "own").json()
    assert moved["place"] == "own" and moved["shared_directly"] is False and moved["url"] == item["url"]
    assert moved["version_url"] == item["version_url"] and drive_id(store, item["id"]) == file_id
    assert folder.entries[folder.entries[file_id]["parents"][0]]["parents"] == [root]
    assert folder.entries[file_id]["name"] == f"Report · {item['id'][:8]}.txt"
    assert client.get(f"/a/{item['id']}/download").content == DATA
    assert status_for(client, "viewer", f"/a/{item['id']}") == [403]
    back = put(client, key, "file", item["id"], "shared", title="Final report").json()
    assert back["place"] == "shared" and back["title"] == "Final report" and "shared_directly" not in back
    assert folder.entries[file_id]["name"] == "Final report.txt"
    assert put(client, key, "file", item["id"], "shared").json()["place"] == "shared"
    assert status_for(client, "viewer", f"/a/{item['id']}") == [200]


def test_a_file_goes_into_a_project_of_the_other_folder_and_out(moves):
    client, store, folder, key, root = moves
    ours, mine = project(client, key, "Ours"), project(client, key, "Mine", "own")
    item = upload(client, key, "a.txt", DATA, project=ours, section="S").json()["id"]
    path = f"/api/v1/artifacts/{item}"
    moved = client.patch(path, headers=key, json={"project": mine}).json()
    assert (moved["project"], moved["section"], moved["place"]) == (mine, "S", "own")
    assert moved["shared_directly"] is False and store.drive_layout.root_of_file(item) == root
    folder.direct[store.drive_layout.project_access(mine)[0]] = ["guest"]
    out = client.patch(path, headers=key, json={"project": None}).json()  # out of it, not out of the own folder
    assert out["project"] is None and out["place"] == "own" and out["shared_directly"] is False
    assert client.patch(path, headers=key, json={"project": mine, "place": "shared"}).status_code == 409
    moved = client.patch(path, headers=key, json={"project": mine, "place": "own"}).json()
    assert moved["place"] == "own" and moved["shared_directly"] is True  # the guest of that project
    out = client.patch(path, headers=key, json={"project": None, "place": "shared"}).json()
    assert out["project"] is None and out["place"] == "shared" and store.drive_layout.root_of_file(item) == ROOT


@pytest.mark.parametrize("shared", ["project", "file"])
def test_people_given_access_directly_are_told_about(moves, shared):
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, project=item).json()["id"]
    alone = upload(client, key, "b.txt", DATA).json()["id"]
    folder.direct[root] = ["assistant"]  # lets in to everything of the own folder: nothing to tell
    folder.direct[ROOT] = ["colleague"]
    assert put(client, key, "file", alone, "own").json()["shared_directly"] is False
    folder.direct[store.drive_layout.project_access(item)[0] if shared == "project" else drive_id(store, file)] = [
        "guest"
    ]
    assert put(client, key, "project", item, "own").json()["shared_directly"] is True
    assert put(client, key, "file", alone, "shared").status_code == 200
    folder.direct[drive_id(store, alone)] = ["guest"]
    assert put(client, key, "file", alone, "own").json()["shared_directly"] is True


def test_what_cannot_be_moved_is_explained(moves):
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, project=item).json()["id"]
    disk = client.get("/api/v1/artifacts", headers=key).json()
    assert len(disk) == 1
    mismatch = put(client, key, "file", file, "own")
    assert mismatch.status_code == 409 and mismatch.json()["error"] == "place_mismatch"
    assert put(client, key, "file", file, "shared").json()["place"] == "shared"
    assert put(client, key, "project", item, "own", title="Other").status_code == 400
    for kind, target in (("project", item), ("file", file)):
        assert put(client, key, kind, target, "elsewhere").status_code == 400
        assert put(client, key, kind, "a" * 22, "own").status_code == 404
    assert client.patch(f"/api/v1/projects/{item}", headers=key, json={}).status_code == 400
    folder.entries[store.drive_layout.project_access(item)[0]]["capabilities"] = {"canListChildren": True}
    refused = put(client, key, "project", item, "own")
    assert refused.status_code == 403 and refused.json()["error"] == "drive_access_denied"
    del folder.entries[store.drive_layout.project_access(item)[0]]["capabilities"]
    folder.entries[store.drive_layout.project_access(item)[0]]["parents"] = ["my-drive"]
    assert put(client, key, "project", item, "own").status_code == 409  # somebody put it elsewhere
    with store._conn() as db:
        assert db.execute("SELECT count(*) FROM drive_project_moves").fetchone() == (0,)


def test_without_an_own_folder_nothing_moves(home):  # noqa: F811
    client, store, folder, key, own, account = home
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA).json()["id"]
    for kind, target in (("project", item), ("file", file)):
        refused = put(client, key, kind, target, "own")
        assert refused.status_code == 409 and refused.json()["error"] == "no_own_folder"
        assert put(client, key, kind, target, "shared").json()["place"] == "shared"


def test_while_a_project_moves_nothing_is_written_into_it(moves):
    client, store, folder, key, root = moves
    item, other = project(client, key), project(client, key, "Other")
    file = upload(client, key, "a.txt", DATA, project=item).json()["id"]
    free = upload(client, key, "b.txt", DATA).json()["id"]
    own, account = client.app.state.own_folders, store.accounts.google_account("author")
    seen = []

    def meanwhile():
        folder.on_move = None
        seen.extend(
            response.status_code
            for response in (
                upload(client, key, "new.txt", DATA, project=item),
                upload(client, key, "a.txt", b"second", file),
                client.patch(f"/api/v1/artifacts/{file}", headers=key, json={"title": "New title"}),
                client.patch(f"/api/v1/artifacts/{file}", headers=key, json={"project": other}),
                client.patch(f"/api/v1/artifacts/{free}", headers=key, json={"project": item}),
                client.patch(f"/api/v1/projects/{item}", headers=key, json={"title": "New title"}),
                put(client, key, "project", item, "own"),
                client.delete(f"/api/v1/projects/{item}", headers=key),
            )
        )
        assert store.trash.delete("project", item, google_subject="author", erase_drive=True).status == "busy"
        with pytest.raises(PlaceError, match="Move or delete"):
            own.forget(account)

    folder.on_move = meanwhile
    assert put(client, key, "project", item, "own").status_code == 200
    assert seen == [409] * 8
    assert client.get(f"/api/v1/projects/{item}", headers=key).json()["files"] == 1
    assert upload(client, key, "a.txt", b"second", file).status_code == 200


@pytest.mark.parametrize("made", [True, False])
@pytest.mark.parametrize("kind", ["project", "file"])
def test_a_lost_answer_is_settled_by_looking(moves, kind, made):
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, **({"project": item} if kind == "project" else {})).json()["id"]
    target = item if kind == "project" else file
    folder.on_move = lambda: "made" if made else "not made"
    assert put(client, key, kind, target, "own").status_code == 503
    folder.on_move = None
    assert upload(client, key, "a.txt", b"second", file).status_code == 409
    assert store.trash.delete(kind, target, google_subject="author", erase_drive=True).status == "busy"
    for job in client.app.state.settle_moves:
        job()  # too early: a late answer may be on its way
    assert upload(client, key, "a.txt", b"second", file).status_code == 409
    if kind == "file":
        assert client.delete(f"/api/v1/artifacts/{file}", headers=key).status_code == 409
    later(store, client)
    place = client.get("/api/v1/artifacts", headers=key).json()[0]["place"]
    assert place == ("own" if made else "shared")
    assert upload(client, key, "a.txt", b"second", file).status_code == 200
    assert put(client, key, kind, target, "own").json()["place"] == "own"


@pytest.mark.parametrize("made", [True, False])
@pytest.mark.parametrize("place", ["shared", "own"])
def test_a_lost_answer_between_two_projects_of_one_folder_is_settled_too(moves, place, made, monkeypatch):
    client, store, folder, key, root = moves
    monkeypatch.setattr("agent_artifacts.drive_reparent._permissions", lambda *_: frozenset())
    source, target = (project(client, key, title, place) for title in "AB")
    file = upload(client, key, "a.txt", DATA, project=source).json()["id"]
    upload(client, key, "b.txt", DATA, project=target)
    path = f"/api/v1/artifacts/{file}"
    folder.on_move = lambda: "made" if made else "not made"
    assert client.patch(path, headers=key, json={"project": target}).status_code == 503
    folder.on_move = None
    for item in (source, target):  # Drive may have the file in either of them
        assert client.delete(f"/api/v1/projects/{item}", headers=key).status_code == 409
        assert store.trash.delete("project", item, google_subject="author", erase_drive=True).status == "busy"
    later(store, client)
    where = {row["id"]: row["project"] for row in client.get("/api/v1/artifacts", headers=key).json()}
    assert where[file] == (target if made else source)
    assert upload(client, key, "a.txt", b"second", file).status_code == 200
    assert client.patch(f"/api/v1/projects/{target}", headers=key, json={"archived": True}).status_code == 200
    assert client.delete(f"/api/v1/projects/{source}", headers=key).status_code == 204
    client.app.state.erasures.run_due()
    assert (store.get_drive(file) is not None) is made and len(folder.erased) == (0 if made else 1)


def test_a_project_deleted_while_a_file_leaves_it_does_not_take_the_file_along(moves, monkeypatch):
    client, store, folder, key, root = moves
    monkeypatch.setattr("agent_artifacts.drive_reparent._permissions", lambda *_: frozenset())
    source, target = project(client, key, "A"), project(client, key, "B")
    file = upload(client, key, "a.txt", DATA, project=source).json()["id"]
    upload(client, key, "b.txt", DATA, project=target)
    asked = []
    folder.on_move = lambda: asked.append(client.delete(f"/api/v1/projects/{source}", headers=key).status_code)
    moved = client.patch(f"/api/v1/artifacts/{file}", headers=key, json={"project": target})
    folder.on_move = None
    client.app.state.erasures.run_due()
    assert asked == [409] and moved.json()["project"] == target and folder.erased == []


def failing_upload(folder, monkeypatch, answer):
    """The next request with a file in it gets this answer, or none at all."""
    real = folder.request

    def request(method, url, **kwargs):
        if "/upload/" not in url:
            return real(method, url, **kwargs)
        if answer is None:
            raise requests.ConnectionError
        return Response(status=answer)

    monkeypatch.setattr(folder, "request", request)


@pytest.mark.parametrize("place", ["shared", "own"])
def test_an_upload_that_got_no_answer_does_not_hold_the_project_or_the_own_folder_for_good(moves, place, monkeypatch):
    client, store, folder, key, root = moves
    own, account = client.app.state.own_folders, store.accounts.google_account("author")
    item = project(client, key, "P", place)
    upload(client, key, "a.txt", DATA, project=item)
    with monkeypatch.context() as patch:
        failing_upload(folder, patch, None)
        assert upload(client, key, "b.txt", DATA, project=item).status_code == 503
        assert upload(client, key, "c.txt", DATA, place="own").status_code == 503
    other = "own" if place == "shared" else "shared"
    assert put(client, key, "project", item, other).status_code == 409  # it may still be running
    now = time.time() + 3601
    monkeypatch.setattr(store, "clock", lambda: now)
    monkeypatch.setattr(own, "_clock", lambda: now)
    assert put(client, key, "project", item, other).json()["place"] == other
    assert client.delete(f"/api/v1/projects/{item}", headers=key).status_code == 204
    own.forget(account)
    with store._conn() as db:
        assert not db.execute("SELECT 1 FROM drive_attempts").fetchone()
        left = db.execute("SELECT marker FROM drive_erasures WHERE kind = 'file'").fetchall()
        assert len(left) == 3  # the file, and what the two uploads may have left in Drive
        assert not db.execute("PRAGMA foreign_key_check").fetchone()


def test_the_own_folder_is_not_given_up_under_a_running_upload(moves, monkeypatch):
    client, store, folder, key, root = moves
    own, account = client.app.state.own_folders, store.accounts.google_account("author")
    with monkeypatch.context() as patch:
        failing_upload(folder, patch, None)
        assert upload(client, key, "c.txt", DATA, place="own").status_code == 503
    with pytest.raises(PlaceError, match="being saved") as refused:
        own.forget(account)
    assert refused.value.code == "own_folder_in_use"


def test_an_upload_stops_when_its_folder_was_given_up_before_anything_was_sent(moves, monkeypatch):
    client, store, folder, key, root = moves
    own, account = client.app.state.own_folders, store.accounts.google_account("author")
    upload(client, key, "a.txt", DATA)  # fixes the shared folder
    real = DriveStorage.create

    def create(self, *args, before_write, **kwargs):
        def late():
            own.forget(account)
            before_write()

        return real(self, *args, before_write=late, **kwargs)

    monkeypatch.setattr(DriveStorage, "create", create)
    files = len(folder.entries)
    assert upload(client, key, "b.txt", DATA, place="own").status_code == 409
    assert len(client.get("/api/v1/artifacts", headers=key).json()) == 1
    assert len(folder.entries) == files + 1  # the service's folder under the own one, and no file


@pytest.mark.parametrize("status", [403, 429])
def test_a_refused_upload_leaves_nothing_open(moves, status, monkeypatch):
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, project=item).json()["id"]
    with monkeypatch.context() as patch:
        failing_upload(folder, patch, status)
        assert upload(client, key, "b.txt", DATA, project=item).status_code in (403, 507)
        assert upload(client, key, "a.txt", b"second", file).status_code in (403, 507)
    assert store.drive_attempts() == []
    assert upload(client, key, "a.txt", b"second", file).status_code == 200
    assert put(client, key, "project", item, "own").json()["place"] == "own"


@pytest.mark.parametrize("lost", ["erased", "trashed", "no access"])
@pytest.mark.parametrize("kind", ["project", "file"])
def test_an_unfinished_move_does_not_hold_anything_for_good(moves, kind, lost, monkeypatch):
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, **({"project": item} if kind == "project" else {})).json()["id"]
    target = item if kind == "project" else file
    moving = store.drive_layout.project_access(item)[0] if kind == "project" else drive_id(store, file)
    folder.on_move = lambda: "made"
    assert put(client, key, kind, target, "own").status_code == 503
    folder.on_move = None
    with monkeypatch.context() as patch:
        if lost == "erased":
            del folder.entries[moving]
        elif lost == "trashed":
            folder.entries[moving]["trashed"] = True
        else:
            patch.setattr("agent_artifacts.drive_project_moves.metadata", refuse)
            patch.setattr("agent_artifacts.drive_moves.metadata", refuse)
        later(store, client)
        waits = lost == "no access" or (kind, lost) == ("file", "trashed")
        deleted = store.trash.delete(kind, target, google_subject="author", erase_drive=True)
        assert (deleted.status == "busy") is waits
        if not waits:
            return
        later(store, client, after=86_500)
    if kind == "project":  # asked again, it finds the folder where it is
        assert put(client, key, kind, target, "own").json()["place"] == "own"
    assert store.trash.delete(kind, target, google_subject="author", erase_drive=True).status != "busy"


def refuse(*_):
    raise DriveTransientError("no answer")


def test_the_time_of_a_move_starts_when_it_is_sent(moves, monkeypatch):
    client, store, folder, key, root = moves
    item = project(client, key)
    upload(client, key, "a.txt", DATA, project=item)
    real, slow = store.clock, time.time() + 400  # all that came before the request took so long
    job = client.app.state.settle_moves[0]
    claim = DriveProjectMoves._claim

    def late(self, move):
        store.clock = lambda: slow
        return claim(self, move)

    def meanwhile():
        job()
        return "made"

    monkeypatch.setattr(DriveProjectMoves, "_claim", late)
    folder.on_move = meanwhile
    assert put(client, key, "project", item, "own").status_code == 503
    folder.on_move = None
    assert upload(client, key, "b.txt", DATA, project=item).status_code == 409  # still open
    store.clock = lambda: slow + 301
    job()
    store.clock = real
    assert upload(client, key, "b.txt", DATA, project=item).json()["place"] == "own"


def test_a_file_put_into_a_shared_project_of_the_own_folder_is_told_about(moves):
    client, store, folder, key, root = moves
    closed, shared = (project(client, key, title, "own") for title in ("Closed", "Shared"))
    file = upload(client, key, "a.txt", DATA, project=closed).json()["id"]
    upload(client, key, "b.txt", DATA, project=shared)
    folder.direct[store.drive_layout.project_access(shared)[0]] = ["guest"]
    moved = client.patch(f"/api/v1/artifacts/{file}", headers=key, json={"project": shared})
    assert moved.status_code == 200 and moved.json()["shared_directly"] is True


def test_the_same_request_again_finishes_a_moved_file(moves):
    client, store, folder, key, root = moves
    file = upload(client, key, "a.txt", DATA).json()["id"]
    folder.on_move = lambda: "made"
    assert put(client, key, "file", file, "own").status_code == 503
    folder.on_move = None
    assert put(client, key, "file", file, "shared").status_code in (200, 409)
    assert put(client, key, "file", file, "own").json()["place"] == "own"


@pytest.mark.parametrize("status", [403, 429])
def test_a_refusal_of_google_leaves_the_project_as_it_was(moves, status):
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, project=item).json()["id"]
    folder.on_move = lambda: status
    assert put(client, key, "project", item, "own").status_code == (403 if status == 403 else 503)
    folder.on_move = None
    assert upload(client, key, "a.txt", b"second", file).json()["place"] == "shared"


def test_what_was_deleted_is_erased_where_the_project_is(moves):
    client, store, folder, key, root = moves
    item = project(client, key)
    files = [upload(client, key, f"{n}.txt", DATA, project=item).json()["id"] for n in "abc"]
    ids = [drive_id(store, f) for f in files]
    erasures = client.app.state.erasures
    assert client.delete(f"/api/v1/artifacts/{files[0]}", headers=key).status_code == 204
    assert put(client, key, "project", item, "own").status_code == 409  # its file is still to be erased
    assert erasures.run_due() == 1
    folder.on_move = lambda: "made"
    assert put(client, key, "project", item, "own").status_code == 503
    folder.on_move = None
    assert client.delete(f"/api/v1/artifacts/{files[1]}", headers=key).status_code == 204
    assert erasures.run_due() == 0 and folder.erased == ids[:1]  # nobody knows yet where it is
    later(store, client)
    assert erasures.run_due() == 1 and folder.erased == ids[:2]
    assert client.delete(f"/api/v1/projects/{item}", headers=key).status_code == 204
    assert erasures.run_due() == 2 and folder.erased == ids


@pytest.mark.parametrize("busy", ["project rename", "file rename", "review operation"])
def test_a_project_is_not_moved_while_something_in_it_is_unfinished(moves, busy):
    client, store, folder, key, root = moves
    item = project(client, key)
    file = upload(client, key, "a.txt", DATA, project=item).json()["id"]
    home_id, file_id = store.drive_layout.project_access(item)[0], drive_id(store, file)
    with store._conn(write=True) as db:
        if busy == "project rename":
            db.execute(
                "INSERT INTO drive_project_renames VALUES (?, 'op', ?, ?, 'Plan', 'New', 'Plan', 'New', 'new', 1)",
                (item, ROOT, home_id),
            )
        elif busy == "file rename":
            db.execute(
                "INSERT INTO drive_renames VALUES "
                "(?, 'op', ?, '1', ?, 'file', 'a', 'b', 'a.txt', 'b.txt', 'b.txt', 'b.txt', 1)",
                (file, file_id, home_id),
            )
        else:
            db.execute("INSERT INTO review_documents VALUES (?, ?, 1, NULL, NULL)", (file, file_id))
            db.execute(
                "INSERT INTO review_operations (artifact_id, operation_key, kind, payload_hash, requested_at) "
                "VALUES (?, 'k', 'round', 'h', 1)",
                (file,),
            )
    refused = put(client, key, "project", item, "own")
    assert refused.status_code == 409 and refused.json()["error"] == "storage_conflict"
    with store._conn() as db:
        assert db.execute("SELECT count(*) FROM drive_project_moves").fetchone() == (0,)
    assert store.drive_layout.root_of_project(item) != root


def test_a_colleague_who_read_a_project_just_before_it_moved_is_refused_after(moves):
    client, store, folder, key, root = moves
    item = project(client, key)
    upload(client, key, "a.txt", DATA, project=item)
    assert status_for(client, "viewer", f"/p/{item}/summary") == [200]
    assert put(client, key, "project", item, "own").status_code == 200
    assert status_for(client, "viewer", f"/p/{item}/summary") == [403]


def test_a_remembered_permission_ends_after_a_minute(moves, monkeypatch):
    client, store, folder, key, root = moves
    item = project(client, key, place="own")
    upload(client, key, "a.txt", DATA, project=item)
    folder.shared = {store.drive_layout.project_access(item)[0]}
    path = f"/p/{item}/summary"
    assert status_for(client, "viewer", path) == [200]
    folder.shared = set()  # Google no longer lets the person in
    offset = [0.0]
    real = time.monotonic
    monkeypatch.setattr("agent_artifacts.web.time", types.SimpleNamespace(monotonic=lambda: real() + offset[0]))
    assert status_for(client, "viewer", path) == [200]  # still remembered
    offset[0] = 61
    assert status_for(client, "viewer", path) == [403]
