"""The pages of what is in the archive: read only, and Restore for its owner."""

import re

import pytest
from starlette.testclient import TestClient
from test_account_trash import account, claim, put, put_away  # noqa: F401 (account is a fixture)

from agent_artifacts.config import Config
from agent_artifacts.store import Store
from agent_artifacts.web import create_app

BAR = "In the archive: read only"


def bar(page):
    found = re.search(r'<div class="archive-bar">.*?</div>', page.text, re.S)
    return found and found[0]


@pytest.mark.parametrize("kind", ["file", "project"])
def test_the_page_says_so_and_its_owner_restores_it_there(account, kind):  # noqa: F811
    browser, public, store, _ = account
    item = put(store, name="report.md").id if kind == "file" else store.add_project("owner", "Plan").id
    address = f"/{'a' if kind == 'file' else 'p'}/{item}"
    before = browser.get(address)
    assert bar(before) is None and "form-action 'none'" in before.headers["Content-Security-Policy"]
    put_away(browser, "archive", kind, item)
    mine, theirs = browser.get(address), public.get(address)
    assert BAR in bar(mine) and BAR in bar(theirs)
    assert "<form" in bar(mine) and "<form" not in bar(theirs)
    assert "form-action 'self'" in mine.headers["Content-Security-Policy"]
    assert "form-action 'none'" in theirs.headers["Content-Security-Policy"]
    for page in (mine, theirs):
        assert "in the archive since <time datetime=" in page.text and "kept until deleted" not in page.text
    data = {"kind": kind, "target": item, "back": "here"}
    assert browser.post("/account/restore", data=data).status_code == 403
    back = browser.post("/account/restore", headers={"Origin": "https://app.example"}, data=data)
    assert back.url.path == address and bar(back) is None


def test_a_file_in_the_archive_takes_no_comments(account):  # noqa: F811
    browser, public, store, _ = account
    item = put(store, name="report.md").id
    assert " data-archived" not in public.get(f"/a/{item}").text
    put_away(browser, "archive", "file", item)
    page = public.get(f"/a/{item}").text
    assert " data-archived" in page and 'data-act="comments"' in page


def test_a_file_of_an_archived_project_returns_with_it(account):  # noqa: F811
    browser, _, store, _ = account
    project = store.add_project("owner", "Plan").id
    alone, inside = (put(store, name=f"{n}.md", project=project).id for n in ("alone", "inside"))
    put_away(browser, "archive", "file", alone)
    assert "<form" in bar(browser.get(f"/a/{alone}"))
    put_away(browser, "archive", "project", project)
    for item in (alone, inside):
        shown = bar(browser.get(f"/a/{item}"))
        assert "Its project is in the archive: read only" in shown and "<form" not in shown
    assert "<form" in bar(browser.get(f"/p/{project}"))


def test_only_the_owners_account_restores(account, tmp_path):  # noqa: F811
    browser, public, store, _ = account
    item = put(store, name="report.md").id
    put_away(browser, "archive", "file", item)
    _, _, outsider = claim(store, "outsider")
    public.cookies.set("__Host-aa-account-device", outsider["device_token"], domain="app.example", path="/")
    theirs = public.get(f"/a/{item}")
    assert BAR in bar(theirs) and "<form" not in bar(theirs)
    assert "form-action 'none'" in theirs.headers["Content-Security-Policy"]
    data = {"kind": "file", "target": item, "back": "here"}
    assert public.post("/account/restore", headers={"Origin": "https://app.example"}, data=data).status_code == 404
    assert store.get(item).archived_at


def test_a_server_without_accounts_says_it_too(tmp_path):
    store = Store(tmp_path, max_total_bytes=100_000)
    store.add_agent("owner")
    item = put(store, name="report.md").id
    store.archive.put("file", item, owner="owner")
    with TestClient(create_app(Config(tmp_path, "https://app.example"), store), base_url="https://app.example") as web:
        page = web.get(f"/a/{item}")
    assert BAR in bar(page) and "<form" not in bar(page)
    assert "form-action 'none'" in page.headers["Content-Security-Policy"]
