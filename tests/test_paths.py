"""Addresses no route is meant for; never contacts Google."""

from urllib.parse import urlsplit

import pytest
from test_drive_web import upload
from test_workspace_drive import DATA, env, login, page_marker  # noqa: F401 (env is a fixture)
from test_workspace_web import MAIN


@pytest.mark.parametrize("tail", ["%0A", "%0D", "%00", "%0A%0A", "%7F"])
def test_a_control_character_does_not_lead_past_the_access_check(env, tail):  # noqa: F811
    client, store, _, keys, *_, disk = env
    login(client, "author")
    project = client.post("/api/v1/projects", headers=keys["author"], json={"title": "Plan"}).json()["id"]
    item = upload(client, keys["author"], "a.txt", DATA, project=project).json()["id"]
    note = {"text": "for those with access"}
    assert client.post(f"/api/v1/artifacts/{item}/comments", headers=keys["author"], json=note).status_code == 201
    page = f"/a/{item}"
    login(client, "denied", destination=page)
    headers = {"X-Author-Key": "v" * 22, "Origin": MAIN}
    marker = {"X-Workspace-Session": page_marker(client, urlsplit(disk["url"]).path)}
    for path in (f"{page}/comments", f"{page}/drafts", f"/p/{project}/summary"):
        assert client.get(path, headers=headers | marker).json()["error"] == "drive_access_denied", path
        odd = client.get(path + tail, headers=headers)
        assert odd.status_code == 404 and "for those with access" not in odd.text and item not in odd.text, path
    written = client.post(f"{page}/drafts{tail}", headers=headers, json={"text": "x"})
    assert written.status_code == 404 and store.drafts(item, "v" * 22) == []
