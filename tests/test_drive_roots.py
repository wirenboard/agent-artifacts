"""A person's own folder beside the shared one: reading and writing; never contacts Google."""

import contextlib
import sqlite3
import time
from contextlib import closing
from io import BytesIO
from urllib.parse import urlsplit

import pytest
from test_archive import without_archive
from test_drive_web import upload
from test_workspace_drive import DATA, ROOT, env, login  # noqa: F401 (env is a fixture)
from test_workspace_web import page_marker

from agent_artifacts.drive_erase import DriveErasures
from agent_artifacts.drive_layout import _key
from agent_artifacts.drive_moves import DriveMoves
from agent_artifacts.drive_storage import DriveTransientError
from agent_artifacts.store import Store

OWN = "own-folder-of-author"
FOLDER = "application/vnd.google-apps.folder"


@pytest.fixture
def own(env):  # noqa: F811
    """The author's own folder; another person sees a project in it only once ``shared`` has its folder."""
    client, store, folder, keys, *_ = env
    folder.entries[OWN] = {"id": OWN, "mimeType": FOLDER, "parents": ["my-drive"]}
    folder.shared = set()
    folder.own_root = OWN
    login(client, "author")
    client.app.state.own_folders.use(store.accounts.google_account("author"), "author", OWN)
    return client, store, folder, keys["author"]


def personal_project(client, store, key, title="Salary review"):
    project = client.post("/api/v1/projects", headers=key, json={"title": title}).json()["id"]
    with store._conn(write=True) as db:
        db.execute("UPDATE projects SET drive_root = ? WHERE id = ?", (OWN, project))
    return project


def drive_id(store, artifact):
    return store.get_drive(artifact)[1].file_id


def test_a_project_in_an_own_folder_keeps_its_files_there(own):
    client, store, folder, key = own
    project = personal_project(client, store, key)
    made = upload(client, key, "pay.txt", DATA, project=project)
    assert made.status_code == 201
    item = made.json()["id"]
    home = store.drive_layout.project_access(project)[0]
    assert folder.entries[home]["parents"] == [OWN] and folder.entries[drive_id(store, item)]["parents"] == [home]
    assert store.drive_layout.root_of_file(item) == OWN
    assert upload(client, key, "pay.txt", b"second", item).status_code == 200
    assert client.get(f"/api/v1/artifacts/{item}/content", headers=key).content == b"second"
    # Files of the shared folder are where they were.
    shared = upload(client, key, "free.txt", DATA).json()["id"]
    assert store.drive_layout.root_of_file(shared) == ROOT


def test_only_people_google_lets_in_see_a_personal_project(own):
    client, store, folder, key = own
    project = personal_project(client, store, key)
    item = upload(client, key, "pay.txt", DATA, project=project, title="Pay of Ann").json()["id"]
    assert client.get(f"/a/{item}/download").content == DATA
    assert "Pay of Ann" in client.get(f"/p/{project}").text
    client.cookies.clear()
    login(client, "viewer")
    for path in (f"/a/{item}", f"/a/{item}/download", f"/p/{project}"):
        refused = client.get(path)
        assert refused.status_code == 403 and "Pay of Ann" not in refused.text and "Salary review" not in refused.text
    folder.shared.add(store.drive_layout.project_access(project)[0])  # the project alone, not the folder around it
    assert client.get(f"/a/{item}/download").content == DATA
    assert "Pay of Ann" in client.get(f"/p/{project}").text


def test_titles_change_in_an_own_folder(own):
    client, store, folder, key = own
    project = personal_project(client, store, key)
    item = upload(client, key, "pay.txt", DATA, project=project).json()["id"]
    home = store.drive_layout.project_access(project)[0]
    assert client.patch(f"/api/v1/artifacts/{item}", headers=key, json={"title": "Pay"}).status_code == 200
    assert client.patch(f"/api/v1/projects/{project}", headers=key, json={"title": "Pay 2027"}).status_code == 200
    assert folder.entries[drive_id(store, item)]["name"] == "Pay.txt" and folder.entries[home]["name"] == "Pay 2027"


def test_a_name_is_taken_only_within_one_root(own):
    client, store, folder, key = own
    shared = client.post("/api/v1/projects", headers=key, json={"title": "Plan"}).json()["id"]
    mine = personal_project(client, store, key, "Plan")
    for project in (shared, mine):
        assert upload(client, key, "a.txt", DATA, project=project).status_code == 201
    names = [folder.entries[store.drive_layout.project_access(p)[0]]["name"] for p in (shared, mine)]
    assert names == ["Plan", "Plan"]


def test_deleting_erases_from_an_own_folder(own, monkeypatch):
    client, store, folder, key = own
    monkeypatch.setattr("agent_artifacts.web._ERASE_INTERVAL_SECONDS", 3600)
    project = personal_project(client, store, key)
    item = upload(client, key, "a.txt", DATA, project=project).json()["id"]
    shared = upload(client, key, "b.txt", DATA).json()["id"]
    files, home = [drive_id(store, i) for i in (item, shared)], store.drive_layout.project_access(project)[0]
    assert client.delete(f"/api/v1/projects/{project}", headers=key).status_code == 204
    assert client.delete(f"/api/v1/artifacts/{shared}", headers=key).status_code == 204
    assert client.app.state.erasures.run_due() == 3
    assert set(folder.erased) == set(files) and folder.trashed == [home] and OWN in folder.entries


def test_a_folder_that_left_the_own_root_is_not_used(own):
    client, store, folder, key = own
    project = personal_project(client, store, key)
    item = upload(client, key, "a.txt", DATA, project=project).json()["id"]
    folder.entries[store.drive_layout.project_access(project)[0]]["parents"] = [ROOT]
    assert client.get(f"/a/{item}/download").status_code == 403
    assert upload(client, key, "a.txt", b"new", item).status_code == 403


def test_the_first_file_may_go_to_an_own_folder(own):
    client, store, folder, key = own  # the write itself checks that the shared folder is pinned
    project = personal_project(client, store, key)
    assert upload(client, key, "a.txt", DATA, project=project).status_code == 201


def test_migration_keeps_folders_names_and_renames(tmp_path):
    store = Store(tmp_path, max_total_bytes=1000)
    store.add_agent("owner")
    project = store.add_project("owner", "Plan").id
    old = """
        CREATE TABLE f (scope TEXT PRIMARY KEY, root_id TEXT NOT NULL, folder_id TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, ready INTEGER NOT NULL CHECK(ready IN (0, 1)));
        DROP TABLE drive_folders;
        ALTER TABLE f RENAME TO drive_folders;
        ALTER TABLE projects DROP COLUMN drive_root;
        DROP TABLE account_places;
        DROP TABLE drive_project_moves;
        ALTER TABLE drive_moves DROP COLUMN new_root_id;
        ALTER TABLE drive_moves DROP COLUMN created_at;
        PRAGMA user_version = 28;
    """
    with closing(sqlite3.connect(tmp_path / "meta.sqlite")) as db:
        without_archive(db)
        db.executescript(old)
        db.execute("INSERT INTO drive_folders VALUES (?, 'root', 'f1', 'Plan', 'plan', 1)", ("p-" + project,))
        db.execute(
            "INSERT INTO drive_folders VALUES ('unfiled', 'root', 'f2', 'Без проекта', ?, 1)", (_key("Без проекта"),)
        )
        db.execute("INSERT INTO drive_names VALUES ('a', 'f1', 'a.txt', 'a.txt', 'a.txt')")
        db.execute(
            "INSERT INTO drive_project_renames VALUES (?, 'op', 'root', 'f1', 'Plan', 'New', 'Plan', 'New', 'new', 1)",
            (project,),
        )
        db.commit()
    with Store(tmp_path, max_total_bytes=1000)._conn() as db:
        assert db.execute("SELECT scope, folder_id, ready FROM drive_folders ORDER BY folder_id").fetchall() == [
            ("p-" + project, "f1", 1),
            ("unfiled", "f2", 1),
        ]
        assert db.execute("SELECT folder_id FROM drive_names").fetchone() == ("f1",)
        assert db.execute("SELECT sent, new_name FROM drive_project_renames").fetchone() == (1, "New")
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.execute("INSERT INTO drive_folders VALUES ('unfiled', 'own', 'f3', 'Без проекта', 'x', 1)")
        with pytest.raises(sqlite3.IntegrityError):  # a project has one folder, whatever the root
            db.execute("INSERT INTO drive_folders VALUES (?, 'own', 'f4', 'Plan', 'y', 1)", ("p-" + project,))


def test_a_database_of_version_27_keeps_its_unfinished_moves_and_deletions(tmp_path):
    store = Store(tmp_path, max_total_bytes=10**6)
    account = store.accounts.google_account("sub")
    assert store.accounts.issue_agent_key("owner", google_subject="sub")
    old, new, gone = (store.add_project("owner", t).id for t in ("Old", "New", "Gone"))
    item = store.put(BytesIO(b"x"), owner="owner", name="a.txt", kind="txt", size=1, project=old).id
    start = time.time()
    with closing(sqlite3.connect(tmp_path / "meta.sqlite")) as db:
        without_archive(db)
        db.executescript(
            """
            CREATE TABLE f (scope TEXT PRIMARY KEY, root_id TEXT NOT NULL, folder_id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, ready INTEGER NOT NULL CHECK(ready IN (0, 1)));
            DROP TABLE drive_folders;
            ALTER TABLE f RENAME TO drive_folders;
            ALTER TABLE projects DROP COLUMN drive_root;
            DROP TABLE account_places;
            DROP TABLE drive_project_moves;
            DROP TABLE drive_erasures;
            ALTER TABLE drive_moves DROP COLUMN new_root_id;
            ALTER TABLE drive_moves DROP COLUMN created_at;
            PRAGMA user_version = 27;
            """
        )
        for project, folder in ((old, "f-old"), (new, "f-new"), (gone, "f-gone")):
            db.execute(
                "INSERT INTO drive_folders VALUES (?, 'root', ?, ?, ?, 1)", ("p-" + project, folder, folder, folder)
            )
        db.execute(
            "INSERT INTO drive_moves (artifact_id, operation_id, file_id, revision_id, root_id, old_project, "
            "new_project, old_folder, new_folder, old_name, new_name, new_name_key, preferred, request, blob_sent) "
            "VALUES (?, 'op', 'file', '1', 'root', ?, ?, 'f-old', 'f-new', 'a', 'a', 'a', 'a', '{}', 1)",
            (item, old, new),
        )
        db.execute(
            "INSERT INTO account_deletions VALUES ('d', ?, NULL, ?, 'Gone', 0, ?, ?)",
            (account, gone, start, start + 1000),
        )
        db.commit()
    now = [start]
    again = Store(tmp_path, max_total_bytes=10**6)
    again.clock = lambda: now[0]
    with again._conn() as db:
        root, created = db.execute("SELECT new_root_id, created_at FROM drive_moves").fetchone()
        assert root == "root" and abs(created - start) < 60
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    # The move is looked at again once it is old enough, and goes on into the root it was bound for.
    seen, drives = [], contextlib.nullcontext
    moves = DriveMoves(again)
    moves._parent = lambda drive, object_id: "f-new"
    moves._execute = lambda drive, target, move, owner: (seen.append((move.root_id, move.new_root)), moves._drop(move))
    now[0] = start + 301
    moves.settle_due(lambda subject, root=None: drives(), lambda drive, root: None)
    assert seen == [("root", "root")]
    with again._conn() as db:
        assert db.execute("SELECT count(*) FROM drive_moves").fetchone() == (0,)

    # The deletion waits for its deadline; then its folder is queued, and the project goes.
    def refuse(subject, root=None):
        raise DriveTransientError("down")

    erasures = DriveErasures(again, refuse)
    erasures.run_due()
    again.clean_up()
    assert has_project(again, gone) and queued(again) == []
    now[0] = start + 1001
    erasures.run_due()
    assert queued(again) == [("folder", "f-gone")]
    again.clean_up()
    assert not has_project(again, gone)


def has_project(store, project):
    with store._conn() as db:
        return bool(db.execute("SELECT 1 FROM projects WHERE id = ?", (project,)).fetchone())


def queued(store):
    with store._conn() as db:
        return db.execute("SELECT kind, object_id FROM drive_erasures").fetchall()


def test_links_to_versions_open_from_an_own_folder(own):
    client, store, folder, key = own
    project = personal_project(client, store, key)
    made = upload(client, key, "a.txt", DATA, project=project).json()
    upload(client, key, "a.txt", b"second", made["id"])
    assert client.get(urlsplit(made["version_url"]).path + "/download").content == DATA


def test_an_empty_personal_project_shows_its_title_to_its_owner_only(own):
    client, store, folder, key = own
    project = personal_project(client, store, key)
    shared = client.post("/api/v1/projects", headers=key, json={"title": "Open plans"}).json()["id"]
    assert "Salary review" in client.get(f"/p/{project}").text
    client.cookies.clear()
    login(client, "viewer")
    refused = client.get(f"/p/{project}")
    assert refused.status_code == 403 and "Salary review" not in refused.text
    assert "Open plans" in client.get(f"/p/{shared}").text  # as before: anyone signed in with the link


def test_a_person_let_into_one_project_can_read_all_of_it_and_write_nothing(own):
    client, store, folder, key = own
    project = personal_project(client, store, key)
    made = upload(client, key, "a.html", b"<p>one</p>", project=project).json()
    shared = upload(client, key, "b.html", b"<p>two</p>").json()["id"]
    item, home = made["id"], store.drive_layout.project_access(project)[0]
    client.cookies.clear()
    login(client, "viewer")
    session = {"X-Workspace-Session": page_marker(client, f"/a/{shared}")}
    reads = (f"/a/{item}", f"/a/{item}/comments", f"/p/{project}/summary", urlsplit(made["version_url"]).path)
    assert [client.get(path, headers=session).status_code for path in reads] == [403] * 4
    folder.shared.add(home)
    assert [client.get(path, headers=session).status_code for path in reads] == [200] * 4


def test_a_write_needs_the_folder_around_the_project(own):
    """What Google hides from a reader must not be taken on trust before a write."""
    client, store, folder, key = own
    project = personal_project(client, store, key)
    item = upload(client, key, "a.txt", DATA, project=project).json()["id"]
    del folder.entries[store.drive_layout.project_access(project)[0]]["parents"]
    assert client.get(f"/a/{item}/download").content == DATA
    assert upload(client, key, "a.txt", b"new", item).status_code == 403
    assert client.patch(f"/api/v1/artifacts/{item}", headers=key, json={"title": "B"}).status_code == 403
    client.delete(f"/api/v1/artifacts/{item}", headers=key)
    client.app.state.erasures.run_due()
    assert folder.erased == folder.trashed == []


def test_a_file_that_changed_roots_is_not_written_under_the_old_one(own, monkeypatch):
    client, store, folder, key = own
    item = upload(client, key, "a.txt", DATA).json()["id"]
    monkeypatch.setattr(store.drive_layout, "root_of_file", lambda artifact: OWN)  # read just before a move back
    refused = upload(client, key, "a.txt", b"new", item)
    assert refused.status_code == 409 and folder.revisions[drive_id(store, item)] == [DATA]
