import re
from io import BytesIO

import pytest
from starlette.testclient import TestClient

from agent_artifacts.config import Config
from agent_artifacts.store import Store, hash_key
from agent_artifacts.web import create_app

BASE, RAW = "https://app.example", "https://raw.example"
SAME = {"Origin": BASE}


def claim(store, name):
    key = store.add_agent(name)
    result = store.accounts.claim_agent(store.accounts.issue_claim(hash_key(key)))
    return key, result.account_id, {"device_token": result.device_token}


def put(store, agent="owner", name="sample.md", project=None, size=5):
    return store.put(BytesIO(b"x" * size), owner=agent, name=name, kind="md", size=size, project=project)


@pytest.fixture
def account(tmp_path):
    store = Store(tmp_path, max_total_bytes=100_000)
    key, _, owner = claim(store, "owner")
    app = create_app(Config(tmp_path, BASE, raw_url=RAW, accounts=True), store)
    with TestClient(app, base_url=BASE) as browser, TestClient(app, base_url=BASE) as public:
        browser.cookies.set("__Host-aa-account-device", owner["device_token"], domain="app.example", path="/")
        yield browser, public, store, {"Authorization": f"Bearer {key}"}


def asked(page):
    """The fingerprint the question on the page is about."""
    return re.search(r'name="confirm" value="([a-f0-9]{64})"', page.text)[1]


def test_deletion_asks_once_and_is_for_good(tmp_path):
    store = Store(tmp_path, max_total_bytes=5, user_quota_bytes=5)
    _, _, owner = claim(store, "owner")
    _, _, outsider = claim(store, "outsider")
    file = put(store)
    assert store.trash.delete("file", file.id, **outsider).status == "missing"
    question = store.trash.delete("file", file.id, **owner)
    assert question.status == "confirm" and question.scope.title == "sample.md" and not question.in_drive
    assert store.get(file.id)
    confirm = question.scope.fingerprint
    assert store.trash.delete("file", file.id, confirm=confirm, **outsider).status == "missing"
    assert store.trash.delete("file", file.id, confirm=confirm, **owner).status == "deleted"
    assert store.get(file.id) is None and not store.storage.exists(file.id)
    assert store.trash.delete("file", file.id, confirm=confirm, **owner).status == "missing"
    put(store)  # its space is free at once


def test_a_project_is_deleted_only_as_it_was_shown(tmp_path):
    store = Store(tmp_path, max_total_bytes=100_000)
    _, _, owner = claim(store, "owner")
    project = store.add_project("owner", "My project")
    one, away = (put(store, name=f"{n}.md", project=project.id) for n in ("one", "away"))
    assert store.archive.put("file", away.id, owner="owner")
    question = store.trash.delete("project", project.id, **owner)
    assert question.status == "confirm" and question.scope.count == 2  # the one in the archive goes too
    store.delete(one.id, owner="owner")
    added = put(store, name="new.md", project=project.id)
    changed = store.trash.delete("project", project.id, confirm=question.scope.fingerprint, **owner)
    assert changed.status == "changed" and changed.scope.count == 2  # different files, same number
    assert store.public_project(project.id)[0].files == 1
    again = store.trash.delete("project", project.id, confirm=changed.scope.fingerprint, **owner)
    assert again.status == "deleted" and store.public_project(project.id) is None
    for file in (away, added):
        assert store.get(file.id) is None and not store.storage.exists(file.id)
    with store._conn() as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_the_account_asks_on_a_page_without_scripts_and_then_deletes(account):
    browser, public, store, headers = account
    item = put(store, name="standalone.md")
    params = {"kind": "file", "target": item.id}
    assert browser.post("/account/delete", data=params).status_code == 403
    page = browser.post("/account/delete", headers=SAME, data=params)
    assert page.status_code == 200 and "Delete “standalone.md” for good?" in page.text
    assert "Nobody can bring it back." in page.text and "Google Drive" not in page.text
    assert public.get(f"/a/{item.id}").status_code == 200
    # With scripts the dialog asks the same about the same.
    row = browser.get("/account").text
    assert (
        f'data-delete-confirm="{asked(page)}"' in row and 'data-delete-title="Delete “standalone.md” for good?"' in row
    )
    gone = browser.post("/account/delete", headers=SAME, data=params | {"confirm": asked(page)})
    assert gone.url.query == b"deleted=file" and "File deleted" in gone.text and "Undo" not in gone.text
    for suffix in ("", "/raw", "/download", "/comments", "/drafts"):
        assert public.get(f"/a/{item.id}{suffix}", headers={"X-Author-Key": "v" * 22}).status_code == 404
    assert public.get(f"{RAW}/a/{item.id}/raw").status_code == 404
    assert public.delete(f"/api/v1/artifacts/{item.id}", headers=headers).status_code == 404
    assert browser.post("/account/delete", headers=SAME, data=params | {"confirm": asked(page)}).status_code == 404


def test_a_changed_project_is_asked_about_again(account):
    browser, public, store, _ = account
    project = store.add_project("owner", "Project with upload")
    linked = put(store, project=project.id)
    params = {"kind": "project", "target": project.id}
    page = browser.post("/account/delete", headers=SAME, data=params)
    assert "Delete “Project with upload” with its file for good?" in page.text
    put(store, name="new.md", project=project.id)
    changed = browser.post("/account/delete", headers=SAME, data=params | {"confirm": asked(page)})
    assert changed.status_code == 409 and "with its 2 files for good?" in changed.text
    assert "It changed while you looked at it." in changed.text and public.get(f"/p/{project.id}").status_code == 200
    done = browser.post("/account/delete", headers=SAME, data=params | {"confirm": asked(changed)})
    assert "Project deleted" in done.text
    assert public.get(f"/p/{project.id}").status_code == public.get(f"/a/{linked.id}").status_code == 404
    empty = store.add_project("owner", "Nothing in it")
    page = browser.post("/account/delete", headers=SAME, data={"kind": "project", "target": empty.id})
    assert "Delete “Nothing in it” for good?" in page.text and "It has no files." in page.text


def put_away(browser, action, kind, item, follow=True):
    data = {"kind": kind, "target": item}
    return browser.post(f"/account/{action}", headers=SAME, data=data, follow_redirects=follow)


def section(page):
    """The text of the archive on the account page, None when there is none."""
    found = re.search(r'<details id="account-archive".*?</details>', page.text, re.S)
    return found and re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", found[0]))


def test_a_file_goes_to_the_archive_and_back(account):
    browser, public, store, _ = account
    item = put(store, name="report.md")
    assert section(browser.get("/account")) is None
    assert browser.post("/account/archive", data={"kind": "file", "target": item.id}).status_code == 403
    sent = put_away(browser, "archive", "file", item.id, follow=False)
    assert sent.headers["location"] == f"/account?archived=file&item={item.id}#account-undo-archive"
    page = browser.get(sent.headers["location"])
    assert "Archived · report.md" in page.text and 'id="account-undo-archive"' in page.text
    assert "Archive · 1" in section(page) and "Archived just now" in section(page)
    assert "Archive report.md" not in page.text and 'aria-label="Restore report.md"' in page.text
    assert public.get(f"/a/{item.id}").status_code == 200
    back = put_away(browser, "restore", "file", item.id)
    assert "Restored · report.md" in back.text and section(back) is None
    # An old link to the message says nothing that is not so.
    assert "Archived ·" not in browser.get(sent.headers["location"]).text


def test_a_file_in_a_project_comes_back_with_no_lifetime(account):
    browser, _, store, _ = account
    item = put(store, project=store.add_project("owner", "Plan").id)
    for action in ("archive", "restore"):
        assert put_away(browser, action, "file", item.id).status_code == 200
    assert store.get(item.id).expires_at is None


def test_the_archive_lists_projects_first_and_the_newest_first(account):
    browser, _, store, headers = account
    now = [store.clock()]
    store.clock = lambda: now[0]
    landing, old = store.add_project("owner", "Landing"), store.add_project("owner", "Old onboarding")
    screen = put(store, name="screen.md", project=landing.id)
    inside, single = (put(store, name=f"{n}.md", project=old.id) for n in ("inside", "single"))
    notes = put(store, name="notes.md")
    for kind, item in (("file", single), ("file", screen), ("project", old), ("file", notes)):
        assert put_away(browser, "archive", kind, item.id).status_code == 200
        now[0] += 10 * 3600
    text = section(browser.get("/account"))
    assert "Archive · 4" in text and "Old onboarding Archived" in text and "1 file" in text
    order = [text.index(t) for t in ("Old onboarding", "inside.md", "notes.md", "screen.md", "single.md")]
    assert order == sorted(order)
    assert "from Landing" in text and "from Old onboarding" in text
    page = browser.get("/account").text
    assert page.count('aria-label="Restore inside.md"') == 0 and page.count('aria-label="Delete inside.md…"') == 1
    assert page.count('aria-label="Restore single.md"') == 0 and page.count('aria-label="Restore screen.md"') == 2
    # What went with its project, or lies in it, waits for the project.
    for item in (inside, single):
        refused = put_away(browser, "restore", "file", item.id)
        assert refused.status_code == 409 and "Restore the project first." in refused.text
    assert "Restored · Old onboarding" in put_away(browser, "restore", "project", old.id).text
    assert put_away(browser, "restore", "file", single.id).status_code == 200
    assert store.get(single.id).project == old.id and "Archive · 2" in section(browser.get("/account"))


def test_only_the_accounts_own_items(account, tmp_path):
    browser, _, store, _ = account
    store.add_agent("stranger")
    item = put(store, agent="stranger")
    for action in ("archive", "restore", "delete"):
        assert put_away(browser, action, "file", item.id).status_code == 404
        assert put_away(browser, action, "file", "nonsense").status_code == 404
    assert "sample.md" not in browser.get(f"/account?archived=file&item={item.id}").text


@pytest.mark.parametrize("action", ["archive", "restore", "delete"])
def test_another_accounts_project_is_not_found(account, action):
    browser, _, store, _ = account
    claim(store, "stranger")
    project = store.add_project("stranger", "Theirs")
    assert put_away(browser, action, "project", project.id).status_code == 404
    assert store.public_project(project.id)[0].archived_at is None
