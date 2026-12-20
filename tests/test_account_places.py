"""Where files are saved, in the account: the person's own folder and the default place."""

import pytest
from test_drive_web import upload
from test_own_folder import LINK, add, home  # noqa: F401 (home is a fixture)
from test_workspace_drive import DATA, env, login  # noqa: F401 (env is a fixture)
from test_workspace_web import MAIN

from agent_artifacts.own_folder import Places

SAME = {"Origin": MAIN}


def send(client, headers=SAME, **fields):
    return client.post("/account/places", headers=headers, data=fields, follow_redirects=False)


def test_the_person_adds_a_folder_and_chooses_the_default(home):  # noqa: F811
    client, store, folder, key, own, account = home
    page = client.get("/account").text
    assert "Where files are saved" in page and "Add my folder" in page and "Save new files to" not in page
    made = send(client, action="create")
    assert made.status_code == 303 and made.headers["location"] == "/account?folder=created#account-places"
    page = client.get("/account?folder=created").text
    mine = own.places(account).own
    again = send(client, action="create")  # the button pressed twice
    assert again.status_code == 303 and again.headers["location"] == "/account#account-places"
    assert (
        own.places(account).own == mine
        and "Folder created." in page
        and f'href="{LINK}{mine}"' in page
        and "Change my folder" in page
    )
    assert send(client, default="own").headers["location"] == "/account#account-places"
    assert own.places(account) == Places("own", mine)
    kept = send(client, SAME | {"Accept": "application/json"}, default="ask")
    assert kept.json() == {"default": "ask"} and "Your agents ask you before" in client.get("/account").text
    assert send(client, action="forget").status_code == 303 and own.places(account) == Places()


def test_a_link_is_taken_or_the_page_says_why_not(home):  # noqa: F811
    client, store, folder, key, own, account = home
    refused = send(client, action="use", link="somewhere <b>")
    assert refused.status_code == 409 and "This is not a link to a Google Drive folder." in refused.text
    assert 'value="somewhere &lt;b&gt;"' in refused.text
    shared = send(client, action="use", link=LINK + add(folder, "folder-with-friends", shared=True))
    assert shared.headers["location"] == "/account?folder=shared#account-places"
    assert "People you share it with in Google Drive" in client.get("/account?folder=shared").text
    folder.own_root = "folder-with-friends"
    assert upload(client, key, "a.txt", DATA, place="own").status_code == 201
    assert "first move or delete" in client.get("/account").text
    assert send(client, action="forget").status_code == 409 and own.places(account).own == "folder-with-friends"


def test_only_the_person_from_this_page_changes_it(home):  # noqa: F811
    client, store, folder, key, own, account = home
    assert send(client, {"Origin": "https://elsewhere.example"}, action="create").status_code == 403
    assert send(client, {}, action="create").status_code == 403
    for fields in ({}, {"action": "share"}, {"default": "nowhere"}, {"action": "create", "more": "1"}):
        assert send(client, **fields).status_code == 400
    client.cookies.clear()
    assert send(client, key | SAME, action="create").status_code != 200  # an agent's key opens no account page
    assert own.places(account) == Places()


def test_google_that_does_not_answer_or_has_no_grant(home, monkeypatch):  # noqa: F811
    from agent_artifacts.drive_storage import DriveAccessError, DriveTransientError
    from agent_artifacts.workspace_drive import DriveGrantRequired

    client, store, folder, key, own, account = home

    def fail(error):
        def create(*args):
            raise error

        monkeypatch.setattr(own, "create", create)
        return send(client, action="create")

    down = fail(DriveTransientError("down"))
    assert down.status_code == 503 and "Google Drive did not answer" in down.text
    refused = fail(DriveAccessError("no"))
    assert refused.status_code == 403 and "Google Drive refused this" in refused.text
    assert fail(DriveGrantRequired("none")).headers["location"] == "/auth/drive-access?return=/account"


@pytest.mark.parametrize("place", ["own", "shared"])
def test_share_leads_to_the_access_of_an_own_item_for_its_owner_only(home, place):  # noqa: F811
    client, store, folder, key, own, account = home
    own.create(account, "author")
    folder.own_root, folder.shared = own.places(account).own, set()
    project = client.post("/api/v1/projects", headers=key, json={"title": "Salary", "place": place}).json()["id"]
    empty = client.get(f"/p/{project}").text
    item = upload(client, key, "a.html", b"<p>a</p>", project=project).json()["id"]
    alone = upload(client, key, "b.html", b"<p>b</p>", place=place).json()["id"]
    of_project = LINK + store.drive_layout.project_access(project)[0]
    of_file = f"https://drive.google.com/file/d/{store.get_drive(item)[1].file_id}/view"
    note, access = "This is in your folder", 'id="share-access"'
    mine = place == "own"
    assert (note in empty) == mine and ('href="" target="_blank" rel="noopener" hidden' in empty) == mine
    account_page = client.get("/account").text
    assert (f'data-share-access="{of_project}"' in account_page) == mine
    assert (f'data-share-access="{of_file}"' in account_page) == mine
    assert account_page.count("My folder · ") == (2 if mine else 0)  # the project and the file outside it
    for path, link in ((f"/p/{project}", of_project), (f"/a/{item}", of_file)):
        page = client.get(path).text
        assert (note in page and f'{access} class="btn row" href="{link}"' in page) == mine
    folder.shared |= {store.drive_layout.project_access(project)[0], store.get_drive(alone)[1].file_id}
    client.cookies.clear()
    login(client, "viewer")
    for path in (f"/p/{project}", f"/a/{item}", f"/a/{alone}"):  # a colleague the owner let in
        opened = client.get(path)
        assert opened.status_code == 200 and note not in opened.text


def test_a_page_without_access_says_whom_to_ask_and_not_whose_folder_it_is(home):  # noqa: F811
    client, store, folder, key, own, account = home
    own.create(account, "author")
    folder.own_root, folder.shared = own.places(account).own, set()
    project = client.post("/api/v1/projects", headers=key, json={"title": "Salary", "place": "own"}).json()["id"]
    item = upload(client, key, "pay.html", DATA, project=project, title="Pay").json()["id"]
    shared = upload(client, key, "pay.html", DATA, title="Pay", place="shared").json()["id"]
    client.cookies.clear()
    login(client, "viewer")
    for path in (f"/p/{project}", f"/a/{item}", f"/a/{item}/download"):
        refused = client.get(path)
        assert refused.status_code == 403 and "Ask the person who sent the link" in refused.text
        assert f'href="{path}"' in refused.text
        assert "Pay" not in refused.text and "Salary" not in refused.text and "folder" not in refused.text
    client.cookies.clear()
    login(client, "denied")  # no access to the shared folder either: the same page
    other = client.get(f"/a/{shared}")
    assert other.status_code == 403 and other.text.replace(shared, "") == client.get(f"/a/{item}").text.replace(
        item, ""
    )


def test_a_file_shared_alone_is_read_only_if_the_service_made_it(home):  # noqa: F811
    client, store, folder, key, own, account = home
    own.create(account, "author")
    folder.own_root, folder.shared = own.places(account).own, set()
    item = upload(client, key, "pay.html", DATA, title="Pay", place="own").json()["id"]
    file_id = store.get_drive(item)[1].file_id
    folder.shared.add(file_id)
    client.cookies.clear()
    login(client, "viewer")
    assert client.get(f"/a/{item}/download").content == DATA
    folder.entries[file_id]["appProperties"] = {}
    assert client.get(f"/a/{item}/download").status_code == 403
