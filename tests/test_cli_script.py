"""The skill's artifacts_cli.py against a real server on a free port."""

import base64
import hashlib
import html
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
import uvicorn

from agent_artifacts.config import Config
from agent_artifacts.store import Store
from agent_artifacts.web import create_app

CLI = Path(__file__).parent.parent / "skill" / "agent-artifacts" / "scripts" / "artifacts_cli.py"


@pytest.fixture
def server(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    store = Store(tmp_path / "data", max_total_bytes=10**6)
    app = create_app(Config(data_dir=tmp_path / "data", public_url=url), store)
    srv = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.01)
    yield url, store, tmp_path
    srv.should_exit = True
    thread.join()


def cli(home, *args, stdin=None, env=None):
    r = subprocess.run(  # noqa: S603 (our own script)
        [sys.executable, str(CLI), *args],
        input=stdin,
        capture_output=True,
        text=True,
        env={"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), **(env or {})},
    )
    return r.returncode, r.stdout, r.stderr


def test_setup_upload_and_new_key(server):
    url, store, home = server
    key = store.add_agent("alice")
    assert cli(home, "me")[0] == 2  # no key yet
    code, out, _ = cli(home, "setup", stdin=f"AGENT_ARTIFACTS_URL={url}\nAGENT_ARTIFACTS_KEY={key}\n")
    env_file = home / ".config" / "agent-artifacts" / "env"
    assert code == 0 and str(env_file) in out
    assert env_file.stat().st_mode & 0o777 == 0o600

    page = home / "a;b.html"
    page.write_text("<h1>hi</h1>")
    code, out, _ = cli(home, "upload", str(page), "@etc.html")
    art = json.loads(out)
    assert code == 0 and art["name"] == "@etc.html"
    assert json.loads(cli(home, "list")[1])[0]["id"] == art["id"]
    code, out, _ = cli(home, "upload", str(page), "--title", "Q3 report")
    titled = json.loads(out)
    assert code == 0 and (titled["name"], titled["title"]) == ("a;b.html", "Q3 report")
    titled = json.loads(cli(home, "replace", titled["id"], str(page), "c.html")[1])
    assert (titled["name"], titled["title"]) == ("c.html", "Q3 report")
    out = cli(home, "replace", titled["id"], str(page), "--title", "Q4 report")[1]
    assert json.loads(out)["title"] == "Q4 report"
    assert json.loads(cli(home, "set", titled["id"], "--title", "Final")[1])["title"] == "Final"
    assert cli(home, "set", titled["id"])[0] == 2

    code, out, _ = cli(home, "new-key")
    assert code == 0 and "saved" in out and key not in env_file.read_text()
    assert json.loads(cli(home, "me")[1])["name"] == "alice"
    assert cli(home, "replace", art["id"], str(page))[0] == 0
    assert cli(home, "delete", art["id"])[1].strip() == "deleted"

    old = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    code, _, err = cli(home, "me", env=old)  # the old key, from env
    assert code == 1 and "unauthorized" in err


def test_cli_download_and_guarded_replace(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    file = home / "source.png"
    file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    code, out, error = cli(home, "upload", str(file), env=env)
    assert code == 0, error
    source = json.loads(out)
    copy = home / "edit.png"
    code, out, error = cli(home, "download", source["url"], "--output", str(copy), env=env)
    assert code == 0, error
    assert json.loads(out) == {
        "id": source["id"],
        "path": str(copy),
        "revision": source["revision"],
        "size": file.stat().st_size,
    }
    assert copy.read_bytes() == file.read_bytes()
    copy.write_bytes(copy.read_bytes() + b"edited")
    code, _, error = cli(home, "download", source["id"], "--output", str(copy), env=env)
    assert code == 2 and "output already exists" in error and copy.read_bytes().endswith(b"edited")
    replace = ("replace", source["id"], str(copy), "--if-revision", source["revision"])
    code, out, error = cli(home, *replace, env=env)
    assert code == 0, error
    assert json.loads(out)["revision"] != source["revision"]
    code, _, error = cli(home, *replace, env=env)
    assert code == 1 and '"revision_conflict"' in error
    assert not list(home.glob(".artifact-*"))


def test_projects(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<h1>hi</h1>")
    p = json.loads(cli(home, "project-new", "Landing", env=env)[1])
    assert p["title"] == "Landing" and p["url"] == f"{url}/p/{p['id']}"
    out = cli(home, "upload", str(page), "--project", p["id"], "--section", "Mockups", env=env)[1]
    art = json.loads(out)
    assert (art["project"], art["section"], art["expires_at"]) == (p["id"], "Mockups", None)
    out = cli(home, "replace", art["id"], str(page), "--section", "Docs", env=env)[1]
    assert (json.loads(out)["project"], json.loads(out)["section"]) == (p["id"], "Docs")
    assert json.loads(cli(home, "set", art["id"], "--order", "-2", env=env)[1])["order"] == -2
    assert json.loads(cli(home, "project-section-order", p["id"], "Docs", "3", env=env)[1])["order"] == 3
    assert json.loads(cli(home, "project", p["id"], env=env)[1])["sections"] == [{"name": "Docs", "order": 3}]
    assert json.loads(cli(home, "set", art["id"], "--order", "none", env=env)[1])["order"] is None
    assert json.loads(cli(home, "set", art["id"], "--section", "none", env=env)[1])["section"] is None
    out = json.loads(cli(home, "set", art["id"], "--project", "none", env=env)[1])
    assert out["project"] is None and out["expires_at"] is not None
    cli(home, "set", art["id"], "--project", p["id"], "--title", "Hero", env=env)
    assert cli(home, "project-rename", p["id"], "Site", env=env)[0] == 0
    [listed] = json.loads(cli(home, "projects", env=env)[1])
    assert (listed["title"], listed["files"]) == ("Site", 1)
    one = json.loads(cli(home, "project", p["id"], env=env)[1])
    assert [a["title"] for a in one["artifacts"]] == ["Hero"]
    assert cli(home, "project-delete", p["id"], env=env)[1].strip() == "deleted"
    code, _, err = cli(home, "project", p["id"], env=env)
    assert code == 1 and "not_found" in err


def test_setup_keeps_a_different_key(server):
    url, store, home = server
    first, second = store.add_agent("admin", admin=True), store.add_agent("pi")
    env_file = home / ".config" / "agent-artifacts" / "env"
    for key in (first, first, second):
        cli(home, "setup", stdin=f"AGENT_ARTIFACTS_URL={url}\nAGENT_ARTIFACTS_KEY={key}\n")
    (backup,) = env_file.parent.glob("env.bak-*")  # the same key again is not backed up
    assert first in backup.read_text() and second in env_file.read_text()
    assert backup.stat().st_mode & 0o777 == 0o600


def test_setup_refuses_a_wrong_key(server):
    url, _, home = server
    code, _, err = cli(home, "setup", stdin=f"AGENT_ARTIFACTS_URL={url}\nAGENT_ARTIFACTS_KEY=nope\n")
    assert code == 1 and "unauthorized" in err
    assert not (home / ".config" / "agent-artifacts" / "env").exists()


def test_help_distinguishes_replies_from_claims_and_reports(tmp_path):
    code, out, _ = cli(tmp_path, "--help")
    assert code == 0
    assert "Taking work is not a reply." in out
    assert "answer in thread N, even after review closure" in out
    for command in ("review-notes-update", "review-finalize"):
        line = next(line for line in out.splitlines() if line.lstrip().startswith(command + " "))
        assert "does not reply to threads" in line


def test_help_admin_and_env_key(server):
    url, store, home = server
    code, out, _ = cli(home, "version")  # works without a key
    assert code == 0 and re.fullmatch(r"\d{4}-\d{2}-\d{2}\n", out)
    root = store.add_agent("root", admin=True)
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": root}
    code, out, _ = cli(home, "invite", "petrov", "2", env=env)
    assert json.loads(out)["expires_at"] < json.loads(cli(home, "invite", "ivanov", env=env)[1])["expires_at"]
    assert code == 0 and json.loads(out)["url"].startswith(f"{url}/join/")
    assert json.loads(cli(home, "quota", "root", "10", env=env)[1])["quota_bytes"] == 10 * 1024**2
    out = json.loads(cli(home, "settings", "ttl-hours", "24", env=env)[1])
    assert out["ttl_seconds"] == 86400
    assert json.loads(cli(home, "settings", env=env)[1]) == out
    assert cli(home, "settings", "ttl", "24", env=env)[0] == 2
    code, out, _ = cli(home, "new-key", env=env)  # from the environment: printed, not saved
    assert code == 0 and out.splitlines()[-1].startswith("aa_")
    assert not (home / ".config" / "agent-artifacts" / "env").exists()


def test_a_redirect_is_an_error_and_keeps_the_key(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = []

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.headers.get("Authorization"))
            self.send_response(301)
            self.send_header("Location", "http://127.0.0.1:9/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    env = {"AGENT_ARTIFACTS_URL": f"http://127.0.0.1:{srv.server_port}", "AGENT_ARTIFACTS_KEY": "k"}
    code, _, err = cli(tmp_path, "me", env=env)
    srv.server_close()
    assert code == 1 and "301" in err and len(seen) == 1


def test_plain_http_only_for_a_local_server(tmp_path):
    env = {"AGENT_ARTIFACTS_URL": "http://art.example.org", "AGENT_ARTIFACTS_KEY": "k"}
    code, _, err = cli(tmp_path, "me", env=env)
    assert code == 2 and "https://" in err


def test_comments_resolve_delete_and_drop_drafts(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    art_id = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    for text in ("one", "two"):
        store.add_draft(art_id, "h", author="p", text=text, anchor=None)
    store.publish(art_id, "h", author="p", text=None)
    code, out, _ = cli(home, "comments", art_id, env=env)
    assert code == 0 and [c["text"] for c in json.loads(out)] == ["one", "two"]
    assert json.loads(cli(home, "resolve", art_id, "1", env=env)[1])["resolved"] is True
    assert json.loads(cli(home, "list", env=env)[1])[0]["open_comments"] == 1
    assert json.loads(cli(home, "reopen", art_id, "1", env=env)[1])["resolved"] is False
    assert cli(home, "delete-comment", art_id, "2", env=env)[1].strip() == "deleted"
    assert cli(home, "resolve", art_id, "x", env=env)[0] == 2
    store.add_draft(art_id, "h", author="p", text="unsent", anchor=None)
    assert cli(home, "drop-drafts", art_id, env=env)[1].strip() == "drafts deleted"
    assert store.drafts(art_id, "h") == []


def test_comments_save_the_spots_of_pictures(server, tmp_path):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<img alt=shot>")
    art_id = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    webp = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8
    anchor = {
        "type": "element",
        "selector": "img",
        "text": "shot",
        "x": 0.5,
        "y": 0.02,
        "width": 390,
        "spot": "data:image/webp;base64," + base64.b64encode(webp).decode(),
        "box": [300, 0, 200],
        "pic": "800x1600:0123456789abcdef",
    }
    store.add_draft(art_id, "h", author="p", text="this", anchor=json.dumps(anchor))
    store.add_draft(art_id, "h", author="p", text="whole file", anchor=None)
    store.publish(art_id, "h", author="p", text=None)
    # Without a folder: a note instead of the picture's bytes.
    first = json.loads(cli(home, "comments", art_id, env=env)[1])[0]["anchor"]
    assert "base64" not in first["spot"] and "--spots" in first["spot"]
    code, out, _ = cli(home, "comments", art_id, "--spots", str(tmp_path / "spots"), env=env)
    rows = json.loads(out)
    saved = Path(rows[0]["anchor"]["spot"])
    assert code == 0 and saved == tmp_path / "spots" / f"{art_id}-1.webp" and saved.read_bytes() == webp
    # A square of 200 pixels at the top: the point is above its middle.
    assert rows[0]["anchor"]["spot_point"] == {"x": 0.5, "y": 0.16}
    assert rows[1]["anchor"] is None


def test_comments_save_a_jpeg_spot_and_use_its_box(server, tmp_path):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<img alt=shot>")
    art_id = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    jpeg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"\x00" * 8).decode()
    base = {"type": "element", "selector": "img", "text": "shot", "x": 0.5, "y": 0.5, "width": 390}
    # Where its square was, not where it would be worked out today (300, 300).
    pic = "800x800:0123456789abcdef"
    boxed = base | {"spot": jpeg, "box": [350, 250, 200], "pic": pic}
    store.add_draft(art_id, "h", author="p", text="boxed", anchor=json.dumps(boxed))
    store.add_draft(art_id, "h", author="p", text="no box", anchor=json.dumps(base | {"spot": jpeg, "pic": pic}))
    store.publish(art_id, "h", author="p", text=None)
    code, out, _ = cli(home, "comments", art_id, "--spots", str(tmp_path / "spots"), env=env)
    first, second = (row["anchor"] for row in json.loads(out))
    assert code == 0 and first["spot"] == str(tmp_path / "spots" / f"{art_id}-1.jpg")
    assert first["spot_point"] == {"x": 0.25, "y": 0.75}
    assert second["spot"].endswith(f"{art_id}-2.jpg") and "spot_point" not in second


def test_take_and_reply(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    art_id = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    store.add_draft(art_id, "h", author="p", text="make it green", anchor=None)
    store.publish(art_id, "h", author="p", text=None, for_agent=True)
    code, out, _ = cli(home, "take", art_id, env=env)
    assert code == 0 and [(c["n"], c["agent"]) for c in json.loads(out)] == [(1, "working")]
    code, out, _ = cli(home, "reply", art_id, "1", "Green now", env=env)
    c = json.loads(out)
    assert code == 0 and c["agent"] == "done" and c["replies"][0]["text"] == "Green now"
    for args, state, text in (
        (("--asked", art_id, "1", "Which?"), "asked", "Which?"),
        ((art_id, "1", "Hm", "--wrote"), "wrote", "Hm"),
        # A text that looks like the option is still the text.
        ((art_id, "1", "--wrote"), "done", "--wrote"),
    ):
        c = json.loads(cli(home, "reply", *args, env=env)[1])
        assert (c["agent"], c["replies"][-1]["text"]) == (state, text)
    assert cli(home, "reply", art_id, "1", "x", "--wrote", "--asked", env=env)[0] == 2
    assert cli(home, "reply", art_id, "1", "--asked", "x", env=env)[0] == 2
    assert cli(home, "reply", art_id, "1", env=env)[0] == 2


def _load_cli(monkeypatch, url, key, sleep):
    """The script imported, so wait's polls need not sleep for real; its
    ``time`` is swapped, not the module's own, which the server uses too."""
    import importlib.util
    import types

    spec = importlib.util.spec_from_file_location("artifacts_cli", CLI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "time", types.SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
    monkeypatch.setenv("AGENT_ARTIFACTS_URL", url)
    monkeypatch.setenv("AGENT_ARTIFACTS_KEY", key)
    return mod


def test_wait_waiting_gone_and_timeout(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    art_id = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    start = time.monotonic()
    assert json.loads(cli(home, "wait", art_id, "--timeout", "1", env=env)[1]) == {"event": "timeout"}
    assert time.monotonic() - start < 5  # the timeout cuts the poll sleep short
    store.add_draft(art_id, "h", author="p", text="plain", anchor=None)
    store.publish(art_id, "h", author="p", text=None)
    store.add_draft(art_id, "h", author="p", text="make it green", anchor=None)
    store.publish(art_id, "h", author="p", text=None, for_agent=True)
    code, out, _ = cli(home, "wait", art_id, "--once", env=env)
    event = json.loads(out)
    assert code == 0 and event["event"] == "waiting"
    assert [c["text"] for c in event["comments"]] == ["make it green"]
    assert cli(home, "wait", art_id, "--every", "1", env=env)[0] == 2
    cli(home, "delete", art_id, env=env)
    assert json.loads(cli(home, "wait", art_id, env=env)[1]) == {"event": "gone"}


@pytest.mark.parametrize(("options", "interval"), [((), 5), (("--every", "7"), 7)])
def test_wait_accepted_counts_only_new(server, monkeypatch, options, interval):
    url, store, home = server
    key = store.add_agent("alice")
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    art_id = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    for text in ("old", "new"):
        store.add_draft(art_id, "h", author="p", text=text, anchor=None)
    store.publish(art_id, "h", author="p", text=None)
    store.resolve_comment(art_id, 1, True, owner="alice")
    polls = []

    def sleep(seconds):  # between polls: the person accepts comment 2
        polls.append(seconds)
        if len(polls) == 2:
            store.resolve_comment(art_id, 2, True, owner="alice")

    mod = _load_cli(monkeypatch, url, key, sleep)
    event = json.loads(mod.run(["wait", art_id, "--once", *options]))
    assert event["event"] == "accepted" and [c["n"] for c in event["comments"]] == [2]
    assert polls == [interval, interval]


def test_wait_on_a_project(server, monkeypatch):
    url, store, home = server
    key = store.add_agent("alice")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    p = json.loads(cli(home, "project-new", "Site", env=env)[1])
    a = json.loads(cli(home, "upload", str(page), "--project", p["id"], env=env)[1])["id"]
    store.add_draft(a, "h", author="p", text="old", anchor=None)
    store.publish(a, "h", author="p", text=None)
    added = []

    def sleep(seconds):  # between polls: a new file gets a comment for the agent
        if not added:
            out = cli(home, "upload", str(page), "--project", p["id"], "--title", "New", env=env)
            added.append(json.loads(out[1])["id"])
            store.add_draft(added[0], "h", author="p", text="fix", anchor=None)
            store.publish(added[0], "h", author="p", text=None, for_agent=True)

    mod = _load_cli(monkeypatch, url, key, sleep)
    # A bare id: the server knows it as a project.
    assert json.loads(mod.run(["wait", p["id"], "--once"])) == {
        "event": "waiting",
        "project": p["id"],
        "files": [{"id": added[0], "title": "New", "waiting": 1}],
    }
    store.take(added[0], owner="alice")

    def accept(seconds):
        store.resolve_comment(a, 1, True, owner="alice")

    mod = _load_cli(monkeypatch, url, key, accept)
    assert json.loads(mod.run(["wait", p["url"], "--once"])) == {
        "event": "accepted",
        "project": p["id"],
        "files": [{"id": a, "title": "a.html", "accepted": 1}],
    }
    # Nothing new: the comment accepted before the start does not count.
    assert json.loads(cli(home, "wait", p["url"], "--timeout", "1", env=env)[1]) == {"event": "timeout"}
    cli(home, "project-delete", p["id"], env=env)
    for target in (p["url"], p["id"]):
        assert json.loads(cli(home, "wait", target, env=env)[1]) == {"event": "gone"}


def test_the_archive_from_the_command_line(server, monkeypatch):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<p>hi</p>")

    def ask(*args):
        code, out, err = cli(home, *args, env=env)
        return json.loads(out if code == 0 else err)

    project = ask("project-new", "Plan")
    art, inside = ask("upload", str(page)), ask("upload", str(page), "--project", project["id"])
    assert ask("list", "--archived") == ask("projects", "--archived") == []
    assert ask("archive", art["url"])["archived_at"] and ask("project-archive", project["url"])["archived_at"]
    assert ask("list") == ask("projects") == []
    assert [a["id"] for a in ask("list", "--archived")] == [art["id"]]
    assert [p["id"] for p in ask("projects", "--archived")] == [project["id"]]
    assert ask("replace", art["id"], str(page))["error"] == "archived"
    assert ask("restore", inside["id"])["error"] == "project_archived"
    assert "archived_at" not in ask("restore", art["id"])
    assert "archived_at" not in ask("project-restore", project["id"])
    assert len(ask("list")) == 2
    for wrong in (["list", "--all"], ["archive"], ["archive", project["url"]], ["project-restore", art["url"]]):
        assert cli(home, *wrong, env=env)[0] == 2, wrong
    # A service from before the archive ignores the question.
    old = _load_cli(monkeypatch, url, env["AGENT_ARTIFACTS_KEY"], lambda _: None)
    monkeypatch.setattr(old.Client, "call", lambda *_: json.dumps([{"id": art["id"]}]))
    with pytest.raises(old.Usage, match="no archive"):
        old.run(["list", "--archived"])


@pytest.mark.parametrize("kind", ["artifact", "project"])
def test_the_watch_says_once_that_it_is_in_the_archive_and_goes_on(server, monkeypatch, capsys, kind):
    url, store, home = server
    key = store.add_agent("alice")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    project = store.add_project("alice", "Plan").id
    aid = json.loads(cli(home, "upload", str(page), "--project", project, env=env)[1])["id"]
    target = project if kind == "project" else aid
    for text in ("fix this", "fine"):
        store.add_draft(aid, "h", author="p", text=text, anchor=None)
    store.publish(aid, "h", author="p", text=None, for_agent=True)
    polls = []

    def sleep(seconds):
        if seconds != 5:
            return  # between two requests of one poll
        polls.append(seconds)
        if len(polls) == 1:  # accepted just before it was put away: both are said
            store.resolve_comment(aid, 2, True, owner="alice")
            store.archive.put(kind, target, owner="alice")
        if len(polls) == 3:
            # A wait that starts now waits for the return, however often it is restarted.
            code, out, err = cli(home, "wait", target, "--once", "--timeout", "0.1", env=env)
            assert json.loads(out) == {"event": "timeout"} and "in the archive" in err
            store.archive.restore(kind, target, owner="alice")
        if len(polls) == 4:
            store.delete(aid, owner="alice") if kind == "artifact" else store.delete_project(project, owner="alice")

    mod = _load_cli(monkeypatch, url, key, sleep)
    assert mod.run(["wait", f"{url}/{'p' if kind == 'project' else 'a'}/{target}"]) is None
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["event"] for r in rows] == ["waiting", "accepted", "archived", "waiting", "gone"]
    assert rows[2] == {"event": "archived"}
    again = rows[3]["files"] if kind == "project" else rows[3]["comments"]
    assert again == ([{"id": aid, "waiting": 1}] if kind == "project" else [{"n": 1}])


@pytest.mark.parametrize("kind", ["artifact", "project"])
def test_a_single_wait_reports_the_archive_only_when_it_happens(server, monkeypatch, kind):
    url, store, home = server
    key = store.add_agent("alice")
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    project = store.add_project("alice", "Plan").id
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    aid = json.loads(cli(home, "upload", str(page), "--project", project, env=env)[1])["id"]
    target = project if kind == "project" else aid
    mod = _load_cli(monkeypatch, url, key, lambda _: store.archive.put(kind, target, owner="alice"))
    one = mod.Client(url, key)
    if kind == "project":
        assert mod.wait_project(one, target, 5, 60, maybe_file=False) == {"event": "archived"}
    else:
        assert mod.wait(one, target, 5, 60) == {"event": "archived"}


def test_subscription_reports_new_file_events_without_restarting(server, monkeypatch, capsys):
    url, store, home = server
    key = store.add_agent("alice")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    art = json.loads(cli(home, "upload", str(page), env=env)[1])
    aid = art["id"]
    for text in ("old resolved", "the next approval"):
        store.add_draft(aid, "h", author="p", text=text, anchor=None)
    store.publish(aid, "h", author="p", text=None)
    store.resolve_comment(aid, 1, True, owner="alice")
    store.add_draft(aid, "h", author="p", text="untrusted text", anchor=None)
    store.publish(aid, "h", author="p", text=None, for_agent=True)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            store.add_draft(aid, "h", author="p", text="untrusted reply", anchor=None, kind="reply", of_n=3)
            store.publish(aid, "h", author="p", text=None, for_agent=True)
            store.resolve_comment(aid, 2, True, owner="alice")
        if len(sleeps) == 4:
            store.delete(aid, owner="alice")

    mod = _load_cli(monkeypatch, url, key, sleep)
    assert mod.run(["wait", art["url"]]) is None
    assert sleeps == [5] * 4
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows == [
        {"event": "waiting", "comments": [{"n": 3}]},
        {"event": "waiting", "comments": [{"n": 3}]},
        {"event": "accepted", "comments": [{"n": 2}]},
        {"event": "gone"},
    ]


def test_subscription_project_detects_same_count_changes_and_late_files(server, monkeypatch):
    url, store, home = server
    key = store.add_agent("alice")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    p = json.loads(cli(home, "project-new", "Site", env=env)[1])
    pid = p["id"]

    def add_file():
        out = cli(home, "upload", str(page), "--project", pid, env=env)[1]
        return json.loads(out)["id"]

    def publish(aid):
        store.add_draft(aid, "h", author="p", text="not in notifications", anchor=None)
        store.publish(aid, "h", author="p", text=None, for_agent=True)

    aid = add_file()
    publish(aid)
    added = []
    sleeps = []

    def sleep(seconds):
        if seconds < 5:  # pacing individual project detail reads
            return
        sleeps.append(seconds)
        if len(sleeps) == 2:
            store.take(aid, owner="alice")
            store.resolve_comment(aid, 1, True, owner="alice")
            publish(aid)  # a different thread, still one waiting
            added.append(add_file())
            publish(added[0])
        if len(sleeps) == 4:
            store.delete_project(pid, owner="alice")

    mod = _load_cli(monkeypatch, url, key, sleep)
    events = []
    assert mod.run(["wait", pid, "--every", "7"], emit=events.append) is None
    assert sleeps == [7] * 4
    assert events == [
        {"event": "waiting", "project": pid, "files": [{"id": aid, "waiting": 1}]},
        {
            "event": "waiting",
            "project": pid,
            "files": [
                {"id": aid, "waiting": 1},
                {"id": added[0], "waiting": 1},
            ],
        },
        {"event": "accepted", "project": pid, "files": [{"id": aid, "accepted": 1}]},
        {"event": "gone"},
    ]


def test_subscription_project_rotates_paced_batches_and_keeps_partial_events(monkeypatch):
    import urllib.error

    ids = [f"{n:022d}" for n in range(15)]
    pid = "p" * 22
    clock = [100.0]

    def sleep(seconds):
        clock[0] += seconds

    mod = _load_cli(monkeypatch, "http://127.0.0.1:8000", "k", sleep)
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])

    class Proxy:
        batch = 0
        absent = None
        last_request = None
        details = []
        throttled = False

        def send(self, method, path):
            previous = self.last_request
            self.last_request = clock[0]
            assert previous is None or clock[0] - previous >= 0.5
            if "/summary" in path:
                assert len(self.details) <= 6
                self.details = []
                self.batch += 1
                return json.dumps(
                    {
                        "now": clock[0],
                        "files": [
                            {
                                "id": fid,
                                "waiting": 1,
                                "accepted": int(fid == ids[0] and self.batch > 1),
                            }
                            for fid in ids
                            if fid != self.absent
                        ],
                    }
                )
            fid = path.split("/")[-2]
            self.details.append(fid)
            if fid == ids[8] and not self.throttled:
                self.throttled = True  # another client shared the proxy burst
                raise urllib.error.HTTPError(path, 429, "limited", {}, None)
            return json.dumps([{"n": 1, "agent": "waiting", "replies": []}])

    proxy = Proxy()
    sub = mod._Subscription(proxy, pid, "p")
    seen = []

    def tick():
        clock[0] += 10
        events = sub.poll()
        seen.extend(f["id"] for e in events if e["event"] == "waiting" for f in e["files"])
        return events

    tick()
    assert proxy.details == ids[:6]
    throttled = tick()
    assert proxy.details == ids[6:9] and proxy.throttled
    assert throttled == [
        {
            "project": pid,
            "event": "waiting",
            "files": [{"id": fid, "waiting": 1} for fid in ids[6:8]],
        },
        {"project": pid, "event": "accepted", "files": [{"id": ids[0], "accepted": 1}]},
    ]
    tick()
    assert proxy.details == ids[8:14]  # start at the throttled file, not the beginning
    tick()
    assert seen == ids  # all waiting notifications arrived, once each
    proxy.absent = ids[0]
    tick()
    proxy.absent = None
    assert all(e["event"] != "accepted" for e in tick())  # no repeated approval on rejoin


def test_subscription_does_not_start_another_poll_after_deadline(monkeypatch):
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds

    mod = _load_cli(monkeypatch, "http://127.0.0.1:8000", "k", sleep)
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    calls = []

    class Empty:
        def send(self, _method, path):
            calls.append(path)
            return "[]"

    rows = list(mod.subscribe(Empty(), "a" * 22, "a", 10, 1))
    assert rows == [{"event": "timeout"}]
    assert clock == [1.0] and len(calls) == 1


def test_subscription_does_not_start_file_fallback_after_deadline(monkeypatch):
    import urllib.error

    clock = [0.0]
    mod = _load_cli(monkeypatch, "http://127.0.0.1:8000", "k", lambda _: None)
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    calls = []

    class SlowProjectLookup:
        def send(self, _method, path):
            calls.append(path)
            clock[0] = 2.0
            raise urllib.error.HTTPError(path, 404, "not a project", {}, None)

    target = "a" * 22
    assert list(mod.subscribe(SlowProjectLookup(), target, None, 10, 1)) == [{"event": "timeout"}]
    assert calls == [f"/api/v1/projects/{target}/summary"]


def test_wait_retries_a_failed_poll_and_stops_on_auth(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    waiting = [{"n": 1, "agent": "waiting", "resolved": False}]
    answers = [(503, "busy"), (502, "<html>proxy</html>"), (200, "not json")]
    answers += [(200, json.dumps(waiting)), (401, '{"error": "unauthorized"}')]

    class Flaky(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            # A bare id is tried as a project first: not one here.
            code, body = (404, "{}") if "/projects/" in self.path else answers.pop(0)
            self.send_response(code)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Flaky)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mod = _load_cli(monkeypatch, f"http://127.0.0.1:{srv.server_port}", "k", lambda s: None)
    try:
        event = json.loads(mod.run(["wait", "x" * 22, "--once"]))
        assert event == {"event": "waiting", "comments": waiting}
        with pytest.raises(SystemExit) as e:
            mod.run(["wait", "x" * 22, "--once"])
        assert e.value.code == 1 and answers == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_ids_bare_or_as_links(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    p = json.loads(cli(home, "project-new", "Site", env=env)[1])
    art = json.loads(cli(home, "upload", str(page), "--project", p["url"], env=env)[1])
    assert art["project"] == p["id"]
    assert json.loads(cli(home, "project", p["url"] + "/", env=env)[1])["id"] == p["id"]
    # A link is not a deleted file to wait reports as gone.
    out = cli(home, "wait", art["url"], "--timeout", "1", env=env)[1]
    assert json.loads(out) == {"event": "timeout"}
    for args in (
        ("delete", f"{art['id']}/drafts"),  # would reach drop-drafts
        ("delete", p["url"]),  # a project's link is not a file's
        ("comments", "nope"),
        ("project", art["url"]),
        ("upload", str(page), "--project", "../x"),
    ):
        code, _, err = cli(home, *args, env=env)
        assert code == 2 and "22 letters" in err, args
    assert cli(home, "delete", art["url"], env=env)[1].strip() == "deleted"


def test_url_and_key_come_from_one_place(server):
    url, store, home = server
    key = store.add_agent("alice")
    setup = f"AGENT_ARTIFACTS_URL={url}\nAGENT_ARTIFACTS_KEY={key}\n"
    assert cli(home, "setup", stdin=setup)[0] == 0
    # A URL alone in the environment must not get the saved key.
    code, _, err = cli(home, "me", env={"AGENT_ARTIFACTS_URL": "https://other.example.org"})
    assert code == 2 and "AGENT_ARTIFACTS_KEY is not" in err
    code, _, err = cli(home, "me", env={"AGENT_ARTIFACTS_KEY": key})
    assert code == 2 and "AGENT_ARTIFACTS_URL is not" in err
    code, out, _ = cli(home, "setup", stdin=setup, env={"AGENT_ARTIFACTS_KEY": "old"})
    assert code == 0 and "AGENT_ARTIFACTS_KEY in the environment win" in out


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root writes anyway")
def test_new_key_stops_before_the_change_when_it_cannot_save(server):
    url, store, home = server
    key = store.add_agent("alice")
    cli(home, "setup", stdin=f"AGENT_ARTIFACTS_URL={url}\nAGENT_ARTIFACTS_KEY={key}\n")
    folder = home / ".config" / "agent-artifacts"
    folder.chmod(0o500)
    try:
        code, _, err = cli(home, "new-key")
    finally:
        folder.chmod(0o700)
    assert code == 1 and "the key is not changed" in err
    assert json.loads(cli(home, "me")[1])["name"] == "alice"  # the old key still works


def test_new_key_printed_when_saving_fails(server, monkeypatch, capsys):
    import importlib.util

    url, store, home = server
    key = store.add_agent("alice")
    env_file = home / "env"
    env_file.write_text(f"AGENT_ARTIFACTS_URL={url}\nAGENT_ARTIFACTS_KEY={key}\n")
    spec = importlib.util.spec_from_file_location("artifacts_cli", CLI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.delenv("AGENT_ARTIFACTS_URL", raising=False)
    monkeypatch.delenv("AGENT_ARTIFACTS_KEY", raising=False)
    monkeypatch.setenv("AGENT_ARTIFACTS_ENV", str(env_file))

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(mod, "write_settings", full)
    with pytest.raises(SystemExit) as e:
        mod.run(["new-key"])
    out = capsys.readouterr().out
    assert e.value.code == 1 and "No space left" in out
    new = out.splitlines()[-1].removeprefix("AGENT_ARTIFACTS_KEY=")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": new}
    assert json.loads(cli(home, "me", env=env)[1])["name"] == "alice"


def test_output_is_utf8_on_a_narrow_console(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    art_id = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    store.add_draft(art_id, "h", author="p", text="сделай зелёным \U0001f600", anchor=None)
    store.publish(art_id, "h", author="p", text=None, for_agent=True)
    r = subprocess.run(  # noqa: S603 (our own script)
        [sys.executable, str(CLI), "take", art_id],
        capture_output=True,
        env={"HOME": str(home), "PYTHONIOENCODING": "cp1252", **env},
    )
    assert r.returncode == 0 and "сделай зелёным" in r.stdout.decode()


def test_owner_comment_command(server):
    url, store, home = server
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "proposal.html"
    page.write_text("<main><p>Hi</p></main>")
    art = json.loads(cli(home, "upload", str(page), env=env)[1])
    anchor = {
        "type": "element",
        "selector": "main > p",
        "text": "Hi",
        "x": 0.5,
        "y": 1,
        "width": 1280,
    }
    code, out, _ = cli(home, "comment", art["url"], "A", "--anchor", json.dumps(anchor), env=env)
    assert code == 0 and json.loads(out)["anchor"] == anchor
    code, out, _ = cli(home, "comment", art["id"], "--anchor", env=env)
    assert code == 0 and json.loads(out)["text"] == "--anchor"
    assert json.loads(cli(home, "take", art["id"], env=env)[1]) == []
    assert cli(home, "comment", art["id"], "A", "--anchor", "bad", env=env)[0] == 2


@pytest.fixture
def account_server(tmp_path):
    """An accounts server on a free port: the CLI talks plain HTTP to it, the
    browser (a TestClient on the same app) as https, so Secure cookies work."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    public = f"https://127.0.0.1:{port}"
    store = Store(tmp_path / "data", max_total_bytes=10**6)
    app = create_app(Config(data_dir=tmp_path / "data", public_url=public, accounts=True), store)
    srv = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{port}", public, store, app, tmp_path
    srv.should_exit = True
    thread.join()


def start_login(home, url):
    """Run `login URL --no-browser`; the process and the address it asks to open."""
    process = subprocess.Popen(  # noqa: S603 (our own script)
        [sys.executable, str(CLI), "login", url, "--no-browser"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")},
    )
    for line in process.stderr:
        if line.startswith(url + "/oauth/authorize?"):
            return process, line.strip()
    raise AssertionError(process.communicate())


def signed_in_browser(app, public, store):
    """A browser whose device is linked to an account (no Google here)."""
    from starlette.testclient import TestClient

    browser = TestClient(app, base_url=public)
    key = store.add_agent("first")
    claim = browser.post("/api/v1/me/account-claim", headers={"Authorization": f"Bearer {key}"})
    code, origin = claim.json()["code"], {"Origin": public}
    preview = browser.post("/account/claim", data={"code": code}, headers=origin | {"Accept": "application/json"})
    claimed = browser.post(
        "/account/claim",
        data={"code": code, "confirm": "1", "proof": preview.json()["proof"]},
        headers=origin,
        follow_redirects=False,
    )
    assert claimed.status_code == 303
    return browser, key


def open_page(browser, address):
    parts = urllib.parse.urlsplit(address)
    assert browser.get(f"{parts.path}?{parts.query}", follow_redirects=False).status_code == 303
    page = browser.get("/account/agents/connect")
    assert page.status_code == 200 and "Connect an agent?" in page.text
    return page


def deliver(location):
    """The browser following the redirect back to the CLI's loopback address."""
    with urllib.request.urlopen(location, timeout=10) as response:  # noqa: S310 (loopback)
        return response.status, response.read().decode()


def test_login_connects_a_new_agent_and_saves_its_key(account_server):
    url, public, store, app, home = account_server
    browser, first = signed_in_browser(app, public, store)
    process, address = start_login(home, url)
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))
    assert query["client_id"] == "artifacts-cli" and query["code_challenge_method"] == "S256"
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/callback", query["redirect_uri"])
    page = open_page(browser, address)
    proof = re.search(r'name="proof" value="([a-f0-9]{64})"', page.text)[1]
    done = browser.post(
        "/account/agents/connect",
        data={"name": "laptop", "proof": proof},
        headers={"Origin": public},
        follow_redirects=False,
    )
    location = done.headers["location"]
    assert location.startswith(query["redirect_uri"] + "?")
    # Another state is not this sign-in: the CLI keeps waiting.
    wrong = location.replace(f"state={query['state']}", "state=other")
    with pytest.raises(urllib.error.HTTPError) as stale:
        deliver(wrong)
    assert stale.value.code == 404
    # A connection that sends nothing, like a browser's preconnect, does not
    # hold up the real one for long.
    with socket.create_connection(("127.0.0.1", urllib.parse.urlsplit(location).port)):
        assert deliver(location)[0] == 200
    out, err = process.communicate(timeout=30)
    env_file = home / ".config" / "agent-artifacts" / "env"
    assert process.returncode == 0, err
    assert out.startswith("connected as laptop; saved to ") and str(env_file) in out
    saved = env_file.read_text()
    assert f"AGENT_ARTIFACTS_URL={url}\n" in saved and first not in saved
    key = saved.split("AGENT_ARTIFACTS_KEY=")[1].strip()
    assert key not in out + err
    assert json.loads(cli(home, "me")[1])["name"] == "laptop"
    # Connecting again keeps the previous key in a backup.
    process, address = start_login(home, url)
    page = open_page(browser, address)
    proof = re.search(r'name="proof" value="([a-f0-9]{64})"', page.text)[1]
    done = browser.post(
        "/account/agents/connect",
        data={"name": "laptop-2", "proof": proof},
        headers={"Origin": public},
        follow_redirects=False,
    )
    deliver(done.headers["location"])
    out, _ = process.communicate(timeout=30)
    (backup,) = env_file.parent.glob("env.bak-*")
    assert key in backup.read_text() and "the previous one is kept in" in out


def test_login_cancelled_in_the_browser_saves_nothing(account_server):
    url, public, store, app, home = account_server
    browser, _ = signed_in_browser(app, public, store)
    process, address = start_login(home, url)
    page = open_page(browser, address)
    cancel = html.unescape(re.search(r'href="(http://127\.0\.0\.1:[^"]+)"', page.text)[1])
    assert "error=access_denied" in cancel
    assert deliver(cancel)[0] == 200
    _, err = process.communicate(timeout=30)
    assert process.returncode == 1 and "cancelled in the browser" in err
    assert not (home / ".config" / "agent-artifacts" / "env").exists()


def test_login_says_what_to_do_when_the_new_key_fails(server, monkeypatch):
    url, _, home = server
    mod = _load_cli(monkeypatch, url, "unused", lambda _: None)
    monkeypatch.delenv("AGENT_ARTIFACTS_URL")
    monkeypatch.delenv("AGENT_ARTIFACTS_KEY")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setattr(mod, "login", lambda *_, **__: ("not-a-key", "laptop"))
    with pytest.raises(SystemExit) as failed:
        mod.run(["login", url])
    assert "'laptop' was connected" in str(failed.value) and "Agent keys" in str(failed.value)
    assert "not-a-key" not in str(failed.value)
    assert not (home / ".config" / "agent-artifacts" / "env").exists()


def test_login_without_browser_sign_in_points_to_setup(server):
    url, _, home = server
    code, _, err = cli(home, "login", url)
    assert code == 2 and "use setup" in err


def test_login_needs_an_address(tmp_path):
    code, _, err = cli(tmp_path, "login", "--no-browser")
    assert code == 2 and "login needs the service's address" in err


def send_to_agent(store, aid, text="fix it"):
    store.add_draft(aid, "h", author="p", text=text, anchor=None)
    store.publish(aid, "h", author="p", text=None, for_agent=True)


def agent_states(home, aid, env):
    return [c["agent"] for c in json.loads(cli(home, "comments", aid, env=env)[1])]


def test_wait_take_claims_the_work_it_reports(server, monkeypatch):
    url, store, home = server
    key = store.add_agent("alice")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    art = json.loads(cli(home, "upload", str(page), env=env)[1])
    send_to_agent(store, art["id"])
    code, out, _ = cli(home, "wait", art["id"], "--once", "--take", env=env)
    event = json.loads(out)
    assert code == 0 and (event["event"], event["taken"]) == ("waiting", [1])
    assert agent_states(home, art["id"], env) == ["working"]

    # A project's watcher takes the work of each file it reports.
    pid = json.loads(cli(home, "project-new", "Site", env=env)[1])["id"]
    aid = json.loads(cli(home, "upload", str(page), "--project", pid, env=env)[1])["id"]
    send_to_agent(store, aid)
    event = json.loads(cli(home, "wait", pid, "--once", "--take", env=env)[1])
    assert [(f["id"], f["taken"]) for f in event["files"]] == [(aid, [1])]
    assert agent_states(home, aid, env) == ["working"]

    # The subscription takes each new request, the person's answer too.
    aid = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    send_to_agent(store, aid)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            store.add_draft(aid, "h", author="p", text="and", anchor=None, kind="reply", of_n=1)
            store.publish(aid, "h", author="p", text=None, for_agent=True)
        if len(sleeps) == 3:
            store.delete(aid, owner="alice")

    mod = _load_cli(monkeypatch, url, key, sleep)
    events = []
    assert mod.run(["wait", aid, "--take"], emit=events.append) is None
    assert events == [
        {"event": "waiting", "comments": [{"n": 1}], "taken": [1]},
        {"event": "waiting", "comments": [{"n": 1}], "taken": [1]},
        {"event": "gone"},
    ]

    # A failed take still reports the work, so the agent takes it itself.
    aid = json.loads(cli(home, "upload", str(page), env=env)[1])["id"]
    send_to_agent(store, aid)
    real = mod.Client.send

    def send(self, method, path, *args, **kwargs):
        if path.endswith("/take"):
            raise OSError("down")
        return real(self, method, path, *args, **kwargs)

    monkeypatch.setattr(mod.Client, "send", send)
    event = json.loads(mod.run(["wait", aid, "--once", "--take"]))
    assert event["event"] == "waiting" and event["taken"] is None
    assert agent_states(home, aid, env) == ["waiting"]


def test_cli_says_when_nothing_watches_or_work_waits(server, monkeypatch):
    url, store, home = server
    key = store.add_agent("alice")
    env = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": key}
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    code, out, err = cli(home, "upload", str(page), env=env)
    art = json.loads(out)
    assert code == 0 and f"nothing on this computer watches {art['url']} " in err
    assert f"`wait {art['url']} --take`" in err

    # A wait running here covers its file, a project's wait the project's files.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.syspath_prepend(str(CLI.parent))
    mod = _load_cli(monkeypatch, url, key, lambda _: None)
    client = mod.Client(url, key)

    def replace():
        return cli(home, "replace", art["id"], str(page), env=env)[2]

    with mod._watching(client, art["id"]):
        assert "nothing on this computer" not in replace()
    assert "nothing on this computer" in replace()
    pid = json.loads(cli(home, "project-new", "Site", env=env)[1])["id"]
    err = cli(home, "upload", str(page), "--project", pid, env=env)[2]
    assert f"watches {url}/p/{pid} " in err
    with mod._watching(client, pid):
        assert "nothing on" not in cli(home, "upload", str(page), "--project", pid, env=env)[2]

    # So does a reliable watch collector, which holds its lock exclusively.
    from watch_lock import acquire

    name = hashlib.sha256(json.dumps([url, "a", art["id"]]).encode()).hexdigest()
    lock = home / ".local" / "state" / "agent-artifacts" / "reliable-watch" / f"{name}.lock"
    lock.parent.mkdir(parents=True)
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        assert acquire(fd)
        assert "nothing on this computer" not in replace()
    finally:
        os.close(fd)

    # comments names the work waiting to be taken, until it is taken.
    send_to_agent(store, art["id"])
    err = cli(home, "comments", art["id"], env=env)[2]
    assert f"threads 1 wait for the agent; before working on them run `take {art['id']}`" in err
    cli(home, "take", art["id"], env=env)
    assert cli(home, "comments", art["id"], env=env)[2] == ""

    # A wait that ends at its time limit says to start it again.
    code, out, err = cli(home, "wait", art["id"], "--timeout", "1", env=env)
    assert json.loads(out) == {"event": "timeout"} and "start it again" in err


def test_watch_hint_leaves_another_agents_comments_alone(server, monkeypatch, capsys):
    url, store, home = server
    mod = _load_cli(monkeypatch, url, store.add_agent("alice"), lambda _: None)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.syspath_prepend(str(CLI.parent))
    link = f"{url}/a/{'a' * 22}"
    answer = {"id": "a" * 22, "url": link, "project": "p" * 22}
    client = mod.Client(url, "k")
    mod._watch_hint(client, json.dumps(answer))
    assert f"`wait {url}/p/{'p' * 22} --take`" in capsys.readouterr().err
    mod._watch_hint(client, json.dumps(answer | {"agent": "peer"}))
    assert f"`wait {link}` in the background" in capsys.readouterr().err


def test_watch_hints_never_break_a_command(server, monkeypatch, capsys):
    url, store, home = server
    key = store.add_agent("alice")
    page = home / "a.html"
    page.write_text("<p>hi</p>")
    mod = _load_cli(monkeypatch, url, key, lambda _: None)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    # A copy of the CLI without its sibling modules: no marker, no hint.
    monkeypatch.setitem(sys.modules, "watch_lock", None)
    art = json.loads(mod.run(["upload", str(page)]))
    send_to_agent(store, art["id"])
    event = json.loads(mod.run(["wait", art["id"], "--once", "--take"]))
    assert event["taken"] == [1]
    assert "nothing on this computer" not in capsys.readouterr().err
    # No home directory to keep the markers in.
    monkeypatch.delitem(sys.modules, "watch_lock")
    monkeypatch.syspath_prepend(str(CLI.parent))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)

    def no_home():
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(mod.Path, "home", staticmethod(no_home))
    assert json.loads(mod.run(["replace", art["id"], str(page)]))["id"] == art["id"]
    ended = json.loads(mod.run(["wait", art["id"], "--once", "--timeout", "1"]))
    assert ended == {"event": "timeout"}
    assert "nothing on this computer" not in capsys.readouterr().err


def test_cli_clears_a_section_order_and_refuses_a_non_number(server):
    url, store, home = server
    settings = {"AGENT_ARTIFACTS_URL": url, "AGENT_ARTIFACTS_KEY": store.add_agent("alice")}
    page = home / "a.html"
    page.write_text("<h1>hi</h1>")
    p = json.loads(cli(home, "project-new", "Landing", env=settings)[1])["id"]
    art = json.loads(cli(home, "upload", str(page), "--project", p, "--section", "Docs", env=settings)[1])["id"]
    assert json.loads(cli(home, "project-section-order", p, "Docs", "3", env=settings)[1])["order"] == 3
    assert cli(home, "project-section-order", p, "Docs", "first", env=settings)[0] == 2
    assert json.loads(cli(home, "project", p, env=settings)[1])["sections"] == [{"name": "Docs", "order": 3}]
    assert json.loads(cli(home, "project-section-order", p, "Docs", "none", env=settings)[1])["order"] is None
    assert json.loads(cli(home, "set", art, "--order", "5", env=settings)[1])["order"] == 5
    assert cli(home, "set", art, "--order", "first", env=settings)[0] == 2
    assert json.loads(cli(home, "list", env=settings)[1])[0]["order"] == 5


def test_places_and_moves(monkeypatch):
    sent, service = [], '{"places": {"default": "shared", "own_folder_url": null}}'

    class Recorder:
        def __init__(self, *_):
            pass

        def call(self, method, path):
            return service

        def json(self, method, path, data):
            sent.append((method, path, data))
            return "{}"

        def upload(self, method, path, file, fields, *, if_revision=None):
            sent.append((method, path, {k: v for k, v in fields.items() if v is not None}))
            return "{}"

    cli_module = _load_cli(monkeypatch, "https://art.example", "key", lambda _: None)
    monkeypatch.setattr(cli_module, "Client", Recorder)
    monkeypatch.setattr(cli_module, "_watch_hint", lambda c, answer: answer)
    item, project = "a" * 22, "p" * 22
    cli_module.run(["upload", "x.txt", "--place", "own"])
    cli_module.run(["project-new", "Plan", "--place", "shared"])
    cli_module.run(["project-new", "Plan"])
    cli_module.run(["move", item, "own"])
    cli_module.run(["project-move", f"https://art.example/p/{project}", "shared"])
    cli_module.run(["default-place", "ask"])
    assert sent == [
        ("POST", "/api/v1/artifacts", {"place": "own"}),
        ("POST", "/api/v1/projects", {"title": "Plan", "place": "shared"}),
        ("POST", "/api/v1/projects", {"title": "Plan"}),
        ("PATCH", f"/api/v1/artifacts/{item}", {"place": "own"}),
        ("PATCH", f"/api/v1/projects/{project}", {"place": "shared"}),
        ("PATCH", "/api/v1/me", {"default_place": "ask"}),
    ]
    for wrong in (
        ["upload", "x.txt", "--place", "ask"],
        ["replace", item, "x.txt", "--place", "own"],  # a file moves by itself, not with a new version
        ["move", item],
        ["move", item, "ask"],
        ["move", f"https://art.example/p/{project}", "own"],
        ["project-move", f"https://art.example/a/{item}", "own"],
        ["default-place", "mine"],
    ):
        with pytest.raises(cli_module.Usage):
            cli_module.run(wrong)
    service = '{"name": "alice"}'  # an older service, or files on the server's own disk
    for command in (["upload", "x.txt", "--place", "own"], ["project-new", "Plan", "--place", "own"]):
        with pytest.raises(cli_module.Usage, match="no second place"):
            cli_module.run(command)
    assert len(sent) == 6
