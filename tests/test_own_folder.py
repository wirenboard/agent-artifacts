"""A person's own folder and the place of new files; never contacts Google."""

import pytest
import requests
from test_drive_web import upload
from test_workspace_drive import DATA, ROOT, env, login  # noqa: F401 (env is a fixture)

from agent_artifacts.drive_storage import DriveTransientError
from agent_artifacts.own_folder import PlaceError, Places

FOLDER = "application/vnd.google-apps.folder"
LINK = "https://drive.google.com/drive/folders/"


@pytest.fixture
def home(env):  # noqa: F811
    client, store, folder, keys, *_ = env
    folder.entries["my-drive"] = {"id": "my-drive", "mimeType": FOLDER}
    login(client, "author")
    account = store.accounts.google_account("author")
    return client, store, folder, keys["author"], client.app.state.own_folders, account


def add(folder, name, parent="my-drive", **fields):
    folder.entries[name] = {"id": name, "mimeType": FOLDER, "parents": [parent], **fields}
    return name


def place(client, key):
    return client.get("/api/v1/me", headers=key).json()["places"]


def test_without_an_own_folder_everything_goes_to_the_shared_one(home):
    client, store, folder, key, own, account = home
    assert place(client, key) == {"default": "shared", "own_folder_url": None}
    made = upload(client, key, "a.txt", DATA).json()
    project = client.post("/api/v1/projects", headers=key, json={"title": "P"}).json()
    assert made["place"] == project["place"] == "shared"
    for request in (
        lambda: upload(client, key, "a.txt", DATA, place="own"),
        lambda: client.post("/api/v1/projects", headers=key, json={"title": "P", "place": "own"}),
        lambda: client.patch("/api/v1/me", headers=key, json={"default_place": "own"}),
        lambda: client.patch("/api/v1/me", headers=key, json={"default_place": "ask"}),
    ):
        refused = request()
        assert refused.status_code == 409 and refused.json()["error"] == "no_own_folder"


def test_a_new_folder_and_files_in_both_places(home):
    client, store, folder, key, own, account = home
    made = own.create(account, "author")
    assert (
        folder.entries[made.own]["name"] == "Agent Artifacts"
        and place(client, key)["own_folder_url"] == LINK + made.own
    )
    mine = upload(client, key, "mine.txt", DATA, place="own").json()
    shared = upload(client, key, "ours.txt", DATA).json()
    assert (mine["place"], shared["place"]) == ("own", "shared")
    roots = [folder.entries[folder.entries[store.get_drive(i["id"])[1].file_id]["parents"][0]] for i in (mine, shared)]
    assert [r["parents"] for r in roots] == [[made.own], [ROOT]] and {r["name"] for r in roots} == {"Без проекта"}
    assert client.patch("/api/v1/me", headers=key, json={"default_place": "own"}).json()["places"]["default"] == "own"
    project = client.post("/api/v1/projects", headers=key, json={"title": "Salary"}).json()
    inside = upload(client, key, "b.txt", DATA, project=project["id"]).json()
    assert project["place"] == inside["place"] == upload(client, key, "c.txt", DATA).json()["place"] == "own"
    ours = client.post("/api/v1/projects", headers=key, json={"title": "Plans", "place": "shared"}).json()
    assert upload(client, key, "d.txt", DATA, project=ours["id"]).json()["place"] == "shared"
    listed = {a["id"]: a["place"] for a in client.get("/api/v1/artifacts", headers=key).json()}
    assert listed[mine["id"]] == listed[inside["id"]] == "own" and listed[shared["id"]] == "shared"
    assert {p["title"]: p["place"] for p in client.get("/api/v1/projects", headers=key).json()} == {
        "Salary": "own",
        "Plans": "shared",
    }
    detail = client.get(f"/api/v1/projects/{project['id']}", headers=key).json()
    assert detail["place"] == detail["artifacts"][0]["place"] == "own"


def test_the_place_of_a_project_is_the_place_of_its_files(home):
    client, store, folder, key, own, account = home
    own.create(account, "author")
    shared = client.post("/api/v1/projects", headers=key, json={"title": "P"}).json()["id"]
    refused = upload(client, key, "a.txt", DATA, project=shared, place="own")
    assert refused.status_code == 409 and refused.json()["error"] == "place_mismatch"
    assert upload(client, key, "a.txt", DATA, project=shared, place="shared").status_code == 201
    every_field = {"name": "c.txt", "title": "C", "project": shared, "section": "S", "place": "shared"}
    sent = client.post("/api/v1/artifacts", headers=key, files={"file": ("a.txt", DATA)}, data=every_field)
    assert sent.status_code == 201 and sent.json()["name"] == "c.txt"
    item = upload(client, key, "b.txt", DATA).json()["id"]
    assert upload(client, key, "b.txt", DATA, item, place="own").status_code == 400  # a replacement stays where it is
    assert upload(client, key, "b.txt", DATA, place="elsewhere").status_code == 400


def test_ask_makes_the_agent_ask_once_and_remember(home):
    client, store, folder, key, own, account = home
    own.create(account, "author")
    own.set_default(account, "ask")
    for refused in (
        upload(client, key, "a.txt", DATA),
        client.post("/api/v1/projects", headers=key, json={"title": "P"}),
    ):
        assert refused.status_code == 409 and refused.json()["error"] == "place_required"
        assert "place=own" in refused.json()["message"]
    assert store.list("agent-author") == [] and folder.blob_posts == 0
    assert upload(client, key, "a.txt", DATA, place="own").status_code == 201
    assert client.patch("/api/v1/me", headers=key, json={"default_place": "own"}).status_code == 200
    assert upload(client, key, "b.txt", DATA).json()["place"] == "own"
    assert client.patch("/api/v1/me", headers=key, json={"default_place": "nowhere"}).status_code == 400


def test_a_lost_answer_leads_to_the_same_folder(home, monkeypatch):
    client, store, folder, key, own, account = home
    folder.lose_folder_response = True
    made = own.create(account, "author")
    assert made.own in folder.entries and folder.folder_posts == 1


def test_a_creation_that_stopped_half_way_goes_on_with_the_same_folder(home, monkeypatch):
    client, store, folder, key, own, account = home
    make = own._make

    def stop(drive, folder_id):
        make(drive, folder_id)
        raise KeyboardInterrupt

    monkeypatch.setattr(own, "_make", stop)
    with pytest.raises(KeyboardInterrupt):
        own.create(account, "author")
    assert own.places(account) == Places()
    assert own.create(account, "author").own in folder.entries and folder.folder_posts == 1
    with pytest.raises(PlaceError, match="already have"):
        own.create(account, "author")


@pytest.mark.parametrize(
    "form", ["{}", LINK + "{}", LINK + "{}?usp=sharing", "https://drive.google.com/drive/u/0/folders/{}"]
)
def test_a_folder_the_person_has(home, form):
    client, store, folder, key, own, account = home
    mine = add(folder, "folder-of-mine")
    assert own.use(account, "author", f" {form.format(mine)} ") is False
    assert own.places(account) == Places("shared", mine)


def test_a_folder_others_can_open_is_said_to_be_shared(home):
    client, store, folder, key, own, account = home
    assert own.use(account, "author", add(folder, "folder-with-friends", shared=True)) is True


def test_folders_that_cannot_be_an_own_one(home):
    client, store, folder, key, own, account = home
    folder.entries[ROOT]["parents"] = [add(folder, "around-the-shared", "my-drive")]
    item = upload(client, key, "a.txt", DATA).json()["id"]
    file_id = store.get_drive(item)[1].file_id
    inside = add(folder, "inside-the-shared", ROOT)
    refused = [
        ROOT,
        "around-the-shared",
        inside,
        add(folder, "deep-in-the-shared", inside),
        folder.entries[file_id]["parents"][0],
        file_id.ljust(10, "x"),  # nothing there
        add(folder, "somebody-elses", ownedByMe=False),
        add(folder, "on-a-shared-drive", driveId="company"),
        add(folder, "in-the-trash", trashed=True),
        add(folder, "a-text-file", mimeType="text/plain"),
        "my-drive-itself",
        "https://example.com/drive/folders/folder-of-mine",
        "",
    ]
    folder.entries["my-drive-itself"] = {"id": "my-drive-itself", "mimeType": FOLDER}
    for link in refused:
        with pytest.raises(PlaceError):
            own.use(account, "author", link)
    assert own.places(account) == Places()


def test_the_shared_folder_is_refused_to_the_person_it_lives_with(home):
    client, store, folder, key, own, account = home
    folder.entries[ROOT] |= {"ownedByMe": True, "parents": [add(folder, "around-the-shared")]}
    with pytest.raises(PlaceError) as refused:
        own.use(account, "author", ROOT)
    assert refused.value.code == "folder_refused" and "used here already" in str(refused.value)
    assert own.places(account) == Places()


def test_one_folder_belongs_to_one_account(home):
    client, store, folder, key, own, account = home
    mine = add(folder, "folder-of-mine")
    own.use(account, "author", mine)
    other = store.accounts.google_account("somebody")
    for link in (mine, add(folder, "folder-inside-mine", mine)):
        with pytest.raises(PlaceError):
            own.use(other, "author", link)


def test_the_folder_changes_only_while_nothing_is_in_it(home):
    client, store, folder, key, own, account = home
    first, second = add(folder, "first-folder"), add(folder, "second-folder")
    own.use(account, "author", first)
    folder.own_root = first
    own.set_default(account, "own")
    item = upload(client, key, "a.txt", DATA).json()["id"]
    for change in (lambda: own.use(account, "author", second), lambda: own.forget(account)):
        with pytest.raises(PlaceError, match="Move or delete"):
            change()
    client.delete(f"/api/v1/artifacts/{item}", headers=key)
    own.use(account, "author", second)
    folder.own_root = second
    assert own.places(account) == Places("own", second)  # the default stays
    assert upload(client, key, "b.txt", DATA).json()["place"] == "own"
    project = client.post("/api/v1/projects", headers=key, json={"title": "Empty"}).json()["id"]
    with pytest.raises(PlaceError):
        own.forget(account)
    client.delete(f"/api/v1/projects/{project}", headers=key)
    for artifact in client.get("/api/v1/artifacts", headers=key).json():
        client.delete(f"/api/v1/artifacts/{artifact['id']}", headers=key)
    own.forget(account)
    assert own.places(account) == Places() and second in folder.entries


def test_the_place_is_part_of_the_request_an_idempotency_key_stands_for(home):
    client, store, folder, key, own, account = home
    own.create(account, "author")
    headers = key | {"Idempotency-Key": "once"}
    first = upload(client, headers, "a.txt", DATA, place="own")
    assert upload(client, headers, "a.txt", DATA, place="own").json()["id"] == first.json()["id"]
    assert upload(client, headers, "a.txt", DATA, place="shared").json()["error"] == "idempotency_key_reused"


def test_no_folder_is_taken_while_google_does_not_answer(home, monkeypatch):
    client, store, folder, key, own, account = home

    def down(method, url, **kw):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(folder, "request", down)
    with pytest.raises(DriveTransientError):
        own.use(account, "author", "folder-of-mine")
    assert own.places(account) == Places()


def test_a_folder_given_up_during_an_upload_gets_nothing(home, monkeypatch):
    """The root was read, then the person stopped using the folder, at each step of the first upload."""
    client, store, folder, key, own, account = home
    layout = store.drive_layout
    for step in ("folder", "reserve_name"):
        mine = add(folder, "folder-of-mine-" + step)
        own.use(account, "author", mine)
        folder.own_root = mine
        with monkeypatch.context() as patch:
            real = getattr(layout, step)

            def given_up(*args, real=real, **kwargs):
                own.forget(account)
                return real(*args, **kwargs)

            patch.setattr(layout, step, given_up)
            refused = upload(client, key, "a.txt", DATA, place="own")
        assert refused.status_code == 409 and refused.json()["error"] == "storage_conflict"
        assert store.list("agent-author") == [] and folder.blob_posts == 0
    with store._conn() as db:
        assert db.execute("SELECT COUNT(*) FROM drive_folders").fetchone() == (0,)
    client.app.state.erasures.run_due()
    made = [e for e in folder.entries.values() if e.get("name") == "Без проекта"]
    assert len(made) == 1 and folder.trashed == [made[0]["id"]]  # the empty folder the second upload had made


def test_a_project_is_not_added_to_a_folder_given_up_just_before(home, monkeypatch):
    client, store, folder, key, own, account = home
    own.use(account, "author", add(folder, "folder-of-mine"))
    add_project = store.add_project

    def given_up(*args, **kwargs):
        own.forget(account)
        return add_project(*args, **kwargs)

    monkeypatch.setattr(store, "add_project", given_up)
    refused = client.post("/api/v1/projects", headers=key, json={"title": "P", "place": "own"})
    assert refused.status_code == 409 and refused.json()["error"] == "storage_conflict"
    assert client.get("/api/v1/projects", headers=key).json() == []


def test_a_folder_chosen_while_another_is_being_made_wins(home, monkeypatch):
    client, store, folder, key, own, account = home
    mine, make = add(folder, "folder-of-mine"), own._make

    def meanwhile(drive, folder_id):
        own.use(account, "author", mine)
        return make(drive, folder_id)

    monkeypatch.setattr(own, "_make", meanwhile)
    with pytest.raises(PlaceError, match="at the same time"):
        own.create(account, "author")
    assert own.places(account) == Places("shared", mine)


def test_an_agent_without_an_account_is_told_where_places_are_set(home):
    client, store, *_ = home
    stray = {"Authorization": "Bearer " + store.add_agent("stray")}
    refused = client.patch("/api/v1/me", headers=stray, json={"default_place": "own"})
    assert refused.status_code == 409 and refused.json()["account_url"].endswith("/account")
