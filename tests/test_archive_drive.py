"""The archive with files in Google Drive: only a mark here; never contacts Google."""

import pytest
from test_drive_erase import move
from test_own_folder import home  # noqa: F401 (a fixture)
from test_workspace_drive import DATA, env, login  # noqa: F401 (env is a fixture)


def opens(client, who, *paths):
    client.cookies.clear()
    login(client, who)
    found = [client.get(path).status_code for path in paths]
    client.cookies.clear()
    login(client, "author")
    return found


def test_in_google_drive_nothing_moves(home):  # noqa: F811
    client, store, folder, key, own, account = home
    project = client.post("/api/v1/projects", headers=key, json={"title": "Plan"}).json()["id"]
    put = client.post("/api/v1/artifacts", headers=key, files={"file": ("a.txt", DATA)}, data={"project": project})
    item = put.json()["id"]
    before = {name: dict(entry) for name, entry in folder.entries.items()}
    links = f"/a/{item}", f"/p/{project}"
    seen = {who: opens(client, who, *links) for who in ("author", "viewer")}
    assert seen["author"] == [200, 200] and seen["viewer"] == [200, 200]
    for kind, target in (("artifacts", item), ("projects", project)):
        done = client.patch(f"/api/v1/{kind}/{target}", headers=key, json={"archived": True})
        assert done.status_code == 200 and done.json()["place"] == "shared"
    assert folder.entries == before
    page = client.get("/account")
    lists, _, archive = page.text.partition('<details id="account-archive"')
    assert "Plan" not in lists and f"/a/{item}" not in lists and "Plan" in archive and f"/a/{item}" in archive
    assert {who: opens(client, who, *links) for who in seen} == seen


def test_a_drive_file_comes_back_from_the_archive_with_no_lifetime(env):  # noqa: F811
    client, _, _, keys, *_ = env
    login(client, "author")
    item = client.post("/api/v1/artifacts", headers=keys["author"], files={"file": ("a.txt", DATA)}).json()["id"]
    for archived in (True, False):
        done = client.patch(f"/api/v1/artifacts/{item}", headers=keys["author"], json={"archived": archived})
        assert done.status_code == 200
    assert done.json()["expires_at"] is None


def test_the_page_names_the_project_only_to_those_who_can_open_it(env):  # noqa: F811
    client, store, _, keys, *_, disk = env
    login(client, "author")
    project = client.post("/api/v1/projects", headers=keys["author"], json={"title": "Plan"}).json()["id"]
    client.post("/api/v1/artifacts", headers=keys["author"], files={"file": ("a.txt", DATA)}, data={"project": project})
    # A file from before Drive opens for everyone signed in, its project's folder does not.
    with store._conn(write=True) as db:
        db.execute("UPDATE artifacts SET project = ?, expires_at = NULL WHERE id = ?", (project, disk["id"]))
        db.execute("UPDATE projects SET archived_at = ? WHERE id = ?", (store.clock(), project))
    for who, says in (("viewer", "Its project is in the archive: read only"), ("denied", "In the archive: read only")):
        client.cookies.clear()
        login(client, who)
        page = client.get(f"/a/{disk['id']}").text
        assert says in page and ("Its project" in page) == (who == "viewer"), who


@pytest.mark.parametrize("sent", [0, 1])
def test_what_is_being_moved_waits(home, sent):  # noqa: F811
    client, store, _, key, *_ = home
    projects = [client.post("/api/v1/projects", headers=key, json={"title": t}).json()["id"] for t in ("A", "B")]
    item, _ = (
        client.post("/api/v1/artifacts", headers=key, files={"file": (f"{p}.txt", DATA)}, data={"project": p}).json()[
            "id"
        ]
        for p in projects
    )
    move(store, item, projects, [store.drive_layout.project_access(p)[0] for p in projects], sent=sent)
    for kind, target in (("artifacts", item), ("projects", projects[0]), ("projects", projects[1])):
        answer = client.patch(f"/api/v1/{kind}/{target}", headers=key, json={"archived": True})
        assert answer.status_code == (409 if sent else 200)
        if sent:
            assert answer.json()["error"] == "storage_conflict"
        else:
            client.patch(f"/api/v1/{kind}/{target}", headers=key, json={"archived": False})
