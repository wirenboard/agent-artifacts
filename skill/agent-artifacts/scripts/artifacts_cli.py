#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""artifacts_cli: command line for agent-artifacts. Python standard library only.

Run it with `uv run artifacts_cli.py <command>` or `python artifacts_cli.py <command>`.

The service URL and key come together from AGENT_ARTIFACTS_URL and
AGENT_ARTIFACTS_KEY if both are set (one alone is an error), otherwise from
the env file that the setup command writes:
%APPDATA%\\agent-artifacts\\env on Windows, else
$XDG_CONFIG_HOME/agent-artifacts/env (~/.config by default).
AGENT_ARTIFACTS_ENV points to another file. The file is written with mode
600; on Windows, where that has no effect, it is as private as the user's
%APPDATA% folder.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import http.server
import ipaddress
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NoReturn

# The date of the last change to this script or the skill; bump it with
# every such change. `version` prints it.
VERSION = "2026-12-17"

USAGE = """usage: artifacts_cli.py <command> [args]

  setup                     read AGENT_ARTIFACTS_URL=... and AGENT_ARTIFACTS_KEY=...
                            lines from stdin and save them for later calls;
                            a different key already there is copied to env.bak-*
  login [URL] [--no-browser]
                            connect a new agent in the browser on this computer:
                            the person signs in and presses Connect agent, and
                            the key is saved as setup saves it (waits up to 10
                            minutes; URL: the saved one by default; with
                            --no-browser only print the address to open)
  upload FILE [NAME] [--title TEXT] [--project ID] [--section TEXT] [--place shared|own]
                            upload a file, print the artifact JSON (url, id,
                            expires_at); pages show TEXT, else the name; in
                            project ID (kept until deleted), under a section;
                            --place: in the shared Google Drive folder or in
                            the person's own one, when the service has both
  download ID --output PATH  save exact uploaded bytes without overwriting,
                            print JSON with the path and published revision
  replace ID FILE [NAME] [--if-revision REVISION] [--title TEXT] [--project ID] [--section TEXT]
                            replace the file behind an existing link; use the
                            downloaded revision to guard against newer edits
  set ID [--title TEXT] [--project ID|none] [--section TEXT|none] [--order INTEGER|none]
                            change a file's details without uploading it
                            again; none takes it out of its project (a new
                            lifetime starts, except in Google Drive) or clears
                            the section or order
  move ID shared|own        move a file outside a project to the shared Google
                            Drive folder or to the person's own one; only when
                            they ask, shared lets more people open it
  default-place shared|own|ask
                            where new files of the person go without --place;
                            only as they answered (me shows it: places)
  project-new TITLE [--place shared|own]
                            a new project; prints its JSON (id, url)
  projects [--archived]     your projects and those of your account's other
                            agents (agent: the owner), with files and used_bytes;
                            --archived: those in the archive
  project ID                one project with its files in page order
  project-rename ID TITLE   a project's new title
  project-move ID shared|own  move a project with its files, as move does
  project-section-order ID SECTION INTEGER|none  set or clear a section's order
  project-archive ID        put a project away with its files, as archive does
  project-restore ID        bring it back with them
  project-delete ID         delete a project with every file in it, for good
  list [--archived]         your live files and those of your account's other
                            agents (agent: the owner), with comments and
                            open_comments counts; --archived: those put away
                            in the archive one by one
  archive ID                put a file away: out of the lists and read only,
                            the link still opens; restore brings it back.
                            This is what "remove it" means
  restore ID                bring a file back from the archive
  delete ID                 delete a file for good; only when asked to delete
  comments ID [--spots DIR]  the comments on a file, oldest first; says on
                            stderr when some wait for the agent (take them);
                            --spots saves the picture under each pin on an
                            image or a picture of a page as DIR/ID-N.webp
                            (or .jpg, .png); its path is in anchor.spot
  review-notes-source ID      read the next ordinary round awaiting notes
  review-notes-evidence ID SUBMISSION N read one captured thread from an ordinary round
  review-notes-update ID JSON_FILE update the living Doc; does not reply to threads
  review-source ID            read the exact versions and published thread numbers of a closed review
  review-evidence ID CLOSURE N read one published thread as it was at closure
  review-finalize ID JSON_FILE write the closing outcome in the Doc; does not reply to threads
  take ID                   set all waiting threads to working; verify the
                            returned thread numbers. Taking work is not a reply.
  comment ID TEXT [--anchor JSON]
  reply ID N TEXT [--wrote|--asked]
                            answer in thread N, even after review closure.
                            Say what changed, what you propose, or what is open.
                            Default: done; --wrote: answer with a note;
                            --asked: need an answer to continue. Does not
                            resolve the thread. Option goes after TEXT or before ID.
  wait ID [--once] [--take] [--every S] [--timeout S]
                            subscribe to a file or project (including new files)
                            and flush one JSON line per review_closed, waiting or
                            accepted event (IDs, comment numbers or counts only),
                            and archived once when it is put in the archive: no
                            work comes from there until it is brought back.
                            Poll every S seconds (default 5, minimum 5).
                            Stop on gone, Ctrl+C, or --timeout (default 0: none).
                            --once: return the first event with the full legacy
                            payload and exit (default timeout: 6 hours).
                            --take: take the waiting threads of each waiting
                            event before printing it; "taken" lists them, or
                            is null when that failed (run take then).
                            upload and replace say on stderr when no wait or
                            watch collector here covers the file or its project.
  resolve ID N              mark comment N done
  reopen ID N               mark comment N open again
  delete-comment ID N       delete comment N; the other numbers stay
  drop-drafts ID            delete every unpublished draft on a file, unread
  me                        your name, space used and quota, admin or not,
                            and "limits": file lifetime, sizes, types
  account-claim             issue a one-time setup code to link this agent to an account
  new-key                   replace your key (after a leak) and save the new one
  version                   this skill's version

admin keys only:
  users                     people with their space and last upload
  stats                     totals and free disk
  settings                  the service settings
  settings ttl-hours N      keep new uploads N hours
  settings user-quota-mb N  everyone's space, unless set per person
  settings max-total-mb N   all files together
  invite NAME [DAYS]        a one-time link that gives NAME a key (7 days by default)
  invites                   open invites
  cancel-invite ID          cancel one
  quota NAME MB|null        NAME's own quota, or back to the common one
  remove NAME               revoke NAME's key and delete their files

An ID is the 22 characters the service gave (letters, digits, - and _) or
the link itself: .../a/ID for a file, .../p/ID for a project.

Answers are JSON as the service sends them: sizes in bytes, times in seconds.
A wrong command or argument exits 2; an error from the service exits 1.
"""

URL_VAR, KEY_VAR = "AGENT_ARTIFACTS_URL", "AGENT_ARTIFACTS_KEY"
MB, HOUR, DAY = 1024 * 1024, 3600, 86400
WATCH_EVERY = 5
# settings NAME -> (API field, unit it is given in)
SETTINGS = {
    "ttl-hours": ("ttl_seconds", HOUR),
    "user-quota-mb": ("user_quota_bytes", MB),
    "max-total-mb": ("max_total_bytes", MB),
}
PLACES = ("shared", "own")


ID_RE = re.compile(r"[A-Za-z0-9_-]{22}")
REVISION_RE = re.compile(r"[0-9a-f]{32}")


class Usage(Exception):
    pass


def _id(value: str, kind: str = "a") -> str:
    """A file's (kind "a") or project's ("p") id, bare or from its link.
    Anything else would land in the URL path: a link 404s, which wait takes
    for a deleted file, and "ID/drafts" reaches another call."""
    bare = value
    parts = urllib.parse.urlsplit(value)
    if parts.scheme in ("http", "https"):
        m = re.fullmatch(rf"(?:/.*)?/{kind}/([^/]*)/?", parts.path)
        bare = m.group(1) if m else ""
    if not ID_RE.fullmatch(bare):
        what = "file" if kind == "a" else "project"
        raise Usage(f"not a {what} id: {value}; an id is 22 letters, digits, - or _, or give the link .../{kind}/ID")
    return bare


def _wait_target(value: str) -> tuple[str, str | None]:
    """The id ``wait`` watches and its kind: "p" or "a" from a link, None
    for a bare id."""
    if urllib.parse.urlsplit(value).scheme not in ("http", "https"):
        return _id(value), None
    try:
        return _id(value, "p"), "p"
    except Usage:
        return _id(value), "a"


def env_file() -> Path:
    if os.environ.get("AGENT_ARTIFACTS_ENV"):
        return Path(os.environ["AGENT_ARTIFACTS_ENV"])
    if os.name == "nt" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"])
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "agent-artifacts" / "env"


def parse_settings(text: str) -> dict[str, str]:
    """KEY=VALUE lines, as on the invite page; 'export ' and quotes allowed."""
    found = {}
    for line in text.splitlines():
        line = line.strip().removeprefix("export ").strip()
        name, sep, value = line.partition("=")
        if sep and name in (URL_VAR, KEY_VAR):
            found[name] = value.strip().strip("'\"")
    return found


def write_settings(path: Path, url: str, key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"{URL_VAR}={url}\n{KEY_VAR}={key}\n")
    os.replace(tmp, path)


def _check_writable(path: Path) -> None:
    """Create and remove a file next to the env file, as write_settings
    would, so a read-only folder stops new-key before the key changes."""
    # Its own name: not the .tmp a setup running at the same time writes.
    probe = path.with_name(f"{path.name}.probe-{os.getpid()}")
    try:
        os.close(os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        os.unlink(probe)
        os.close(os.open(path, os.O_WRONLY | os.O_APPEND))
    except OSError as e:
        sys.exit(f"artifacts_cli: cannot write {path} ({e}); the key is not changed")


def back_up(path: Path) -> Path:
    """Copy the env file aside before setup overwrites a different key."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(1, 100):
        backup = path.with_name(f"{path.name}.bak-{stamp}" + (f"-{n}" if n > 1 else ""))
        try:
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileExistsError:
            continue
    else:
        raise Usage(f"too many backups of {path} this second")
    with os.fdopen(fd, "wb") as f:
        f.write(path.read_bytes())
    return backup


def save_settings(path: Path, url: str, key: str) -> str:
    """Save a checked URL and key as setup and login do; what to tell the person."""
    found = {URL_VAR: url, KEY_VAR: key}
    old = parse_settings(path.read_text()) if path.is_file() else {}
    backup = back_up(path) if old and old != found else None
    write_settings(path, url, key)
    out = f"saved to {path}" + (f"; the previous one is kept in {backup}" if backup else "")
    if set_in_env := [v for v in (URL_VAR, KEY_VAR) if os.environ.get(v)]:
        names = " and ".join(set_in_env)
        out += f"\nbut {names} in the environment win over the file: unset them to use it"
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect means a wrong URL (http:// to https://, say). Following it
    would turn an upload into a GET and send the key to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201, PLR0913
        raise urllib.error.HTTPError(req.full_url, code, f"redirected to {newurl}; fix {URL_VAR}", headers, fp)


_opener = urllib.request.build_opener(_NoRedirect)


class Client:
    def __init__(self, url: str, key: str) -> None:
        parts = urllib.parse.urlsplit(url)
        # Plain http:// would send the key in the clear before any redirect
        # to https:// could be refused; only a local test server may use it.
        if not (parts.scheme == "https" or parts.scheme == "http" and _is_local(parts.hostname)):
            raise Usage(f"{URL_VAR} must start with https:// (http:// only for a local server)")
        self.url = url.rstrip("/")
        self.key = key

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        ctype: str = "",
        *,
        if_revision: str | None = None,
    ) -> urllib.request.Request:
        req = urllib.request.Request(self.url + path, data=body, method=method)  # noqa: S310 (checked above)
        req.add_header("Authorization", f"Bearer {self.key}")
        if ctype:
            req.add_header("Content-Type", ctype)
        if if_revision is not None:
            req.add_header("If-Match", f'"{if_revision}"')
        return req

    def send(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        ctype: str = "",
        *,
        if_revision: str | None = None,
    ) -> str:
        """The answer's body; raises HTTPError or OSError."""
        req = self._request(method, path, body, ctype, if_revision=if_revision)
        with _opener.open(req, timeout=120) as r:
            return r.read().decode()

    def call(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        ctype: str = "",
        *,
        if_revision: str | None = None,
    ) -> str:
        """The answer's body; an HTTP error prints it and exits with 1."""
        try:
            return self.send(method, path, body, ctype, if_revision=if_revision)
        except urllib.error.HTTPError as e:
            _fail(e)
        except OSError as e:
            sys.exit(f"artifacts_cli: cannot reach {self.url}: {e}")

    def download(self, artifact_id: str, path: Path) -> str:
        if path.exists() or path.is_symlink():
            raise Usage(f"output already exists: {path}")
        request = self._request("GET", f"/api/v1/artifacts/{artifact_id}/content")
        try:
            with _opener.open(request, timeout=120) as response:
                revision = response.headers.get("X-Artifact-Revision", "")
                length = response.headers.get("Content-Length", "")
                if not REVISION_RE.fullmatch(revision) or not re.fullmatch(r"[0-9]+", length):
                    sys.exit("artifacts_cli: invalid download metadata")
                with tempfile.TemporaryDirectory(prefix=".artifact-", dir=path.parent) as tmp:
                    staged = Path(tmp) / "download"
                    with staged.open("wb") as stream:
                        shutil.copyfileobj(response, stream)
                    if staged.stat().st_size != int(length):
                        sys.exit("artifacts_cli: incomplete download")
                    # An exclusive final link preserves any file created during transfer.
                    os.link(staged, path)
        except urllib.error.HTTPError as e:
            _fail(e)
        except FileExistsError as e:
            raise Usage(f"output already exists: {path}") from e
        except (OSError, http.client.HTTPException) as e:
            sys.exit(f"artifacts_cli: cannot download to {path}: {e}")
        return json.dumps({"id": artifact_id, "path": str(path), "revision": revision, "size": int(length)})

    def json(self, method: str, path: str, data: object) -> str:
        return self.call(method, path, json.dumps(data).encode(), "application/json")

    def upload(
        self,
        method: str,
        path: str,
        file: str,
        fields: dict[str, str | None],
        *,
        if_revision: str | None = None,
    ) -> str:
        p = Path(file)
        if not p.is_file():
            raise Usage(f"no such file: {file}")
        boundary = secrets.token_hex(16)
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{_quote(p.name)}"\r\nContent-Type: {ctype}\r\n\r\n'.encode(),
            p.read_bytes(),
            b"\r\n",
        ]
        for field, value in fields.items():
            if value is not None:
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n'.encode()
                )
        parts.append(f"--{boundary}--\r\n".encode())
        return self.call(
            method, path, b"".join(parts), f"multipart/form-data; boundary={boundary}", if_revision=if_revision
        )


def _fail(e: urllib.error.HTTPError) -> NoReturn:
    body = e.read().decode(errors="replace") if e.fp else ""
    # JSON errors name their code; anything else (a proxy's 429 or 502
    # page) gets the HTTP status instead.
    print(body if body.startswith("{") else f"HTTP {e.code}: {e.reason}", file=sys.stderr)
    sys.exit(1)


LOGIN_CLIENT = "artifacts-cli"
# The service keeps the browser's request for 10 minutes.
LOGIN_TIMEOUT = 600


class _Callback(http.server.BaseHTTPRequestHandler):
    """The browser coming back to this computer with a code or an error."""

    server: _CallbackServer
    # One request at a time: a connection that sends nothing, such as a
    # browser's preconnect, must not hold up the real one.
    timeout = 5

    def do_GET(self) -> None:  # noqa: N802 (the http.server name)
        parts = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(parts.query))
        # Another page or an old sign-in: not ours, keep waiting.
        if parts.path != "/callback" or query.get("state") != self.server.state:
            self._answer(404, "This address is not waiting for a sign-in.")
            return
        if self.server.result is None:
            self.server.result = (
                ("code", query["code"]) if "code" in query else ("error", query.get("error", "unknown"))
            )
        if self.server.result[0] == "code":
            self._answer(200, "Done. You can close this tab and return to your agent.")
        else:
            self._answer(200, "The agent was not connected. You can close this tab.")

    def _answer(self, status: int, text: str) -> None:
        page = '<!doctype html><meta charset="utf-8"><title>Agent Artifacts</title>'
        body = f"{page}<p>{text}</p>\n".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (the http.server name)
        pass  # the address has the code in it


class _CallbackServer(http.server.HTTPServer):
    def __init__(self, state: str) -> None:
        super().__init__(("127.0.0.1", 0), _Callback)
        self.state = state
        self.result: tuple[str, str] | None = None
        self.timeout = 1  # handle_request returns at least every second


def login(url: str, *, open_browser: bool = True, timeout: float = LOGIN_TIMEOUT) -> tuple[str, str]:
    """A new agent of the person who signs in to ``url`` in the browser on
    this computer: its key and name. OAuth 2.0 for native apps: the code
    comes back to a loopback address and only this process, holding the
    PKCE verifier, can exchange it."""
    Client(url, "")  # the same https rule as every call
    base = url.rstrip("/")
    try:
        _opener.open(urllib.request.Request(base + "/oauth/authorize"), timeout=30).close()  # noqa: S310
    except urllib.error.HTTPError as e:
        e.close()
        if e.code == 404:
            raise Usage(
                f"{base} has no browser sign-in for agents; use setup with the two lines"
                " from the person's account page or invite"
            ) from None
        # 400: it is there and wants a real request.
    except OSError as e:
        sys.exit(f"artifacts_cli: cannot reach {base}: {e}")
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    with _CallbackServer(secrets.token_urlsafe(24)) as server:
        redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/callback"
        address = (
            base
            + "/oauth/authorize?"
            + urllib.parse.urlencode(
                {
                    "response_type": "code",
                    "client_id": LOGIN_CLIENT,
                    "redirect_uri": redirect_uri,
                    "state": server.state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
        )
        how = "Open this address in a browser on this computer"
        if open_browser and webbrowser.open(address):
            how = "Opened the browser; if it shows nothing, open this address on this computer"
        print(
            f"{how}, sign in and press Connect agent:\n{address}\nWaiting up to {round(timeout / 60)} minutes...",
            file=sys.stderr,
            flush=True,
        )
        end = time.monotonic() + timeout
        while server.result is None and time.monotonic() < end:
            server.handle_request()
        result = server.result
    if result is None:
        sys.exit("artifacts_cli: no answer from the browser in time; run login again")
    kind, value = result
    if kind == "error":
        why = "cancelled in the browser" if value == "access_denied" else value
        sys.exit(f"artifacts_cli: the agent was not connected ({why})")
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": value,
            "redirect_uri": redirect_uri,
            "client_id": LOGIN_CLIENT,
            "code_verifier": verifier,
        }
    ).encode()
    request = urllib.request.Request(base + "/oauth/token", data=form, method="POST")  # noqa: S310
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with _opener.open(request, timeout=120) as r:
            tokens = json.loads(r.read())
    except urllib.error.HTTPError as e:
        _fail(e)
    except (OSError, ValueError) as e:
        sys.exit(f"artifacts_cli: no key from {base}: {e}")
    key, name = tokens.get("access_token"), tokens.get("agent")
    if not isinstance(key, str) or not key:
        sys.exit(f"artifacts_cli: no key from {base}")
    return key, str(name or "")


def _watch(c: Client, path, every: float, timeout: float, check) -> dict:  # noqa: ANN001
    """Poll ``path()`` until ``check`` finds news in an answer and return
    it; {"event": "gone"} on a 404, {"event": "timeout"} when the time is
    up. ``check`` raises ValueError on an odd answer: polled again. Silent
    meanwhile, so it can run in the background."""
    end = time.monotonic() + timeout if timeout else None
    while True:
        try:
            if event := check(json.loads(c.send("GET", path()))):
                return event
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {"event": "gone"}
            if e.code != 429 and e.code < 500:
                _fail(e)  # a wrong or revoked key will not get better
        except (OSError, ValueError, http.client.HTTPException):
            pass  # the network, a restart, a proxy page, an odd answer: poll again
        left = end - time.monotonic() if end is not None else every
        if left <= 0:
            return {"event": "timeout"}
        time.sleep(min(every, left))


def _review_closure(value: object) -> str | None:
    if value is not None and (not isinstance(value, str) or not ID_RE.fullmatch(value)):
        raise ValueError("invalid review closure ID")
    return value


def _read_watch_comments(value: object) -> tuple[list[dict], str | None, str | None]:
    closure = notes = None
    if isinstance(value, dict):
        closure = _review_closure(value.get("review_closure"))
        notes = _review_closure(value.get("review_notes"))
        value = value.get("comments")
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise ValueError("not a list of comments")
    return value, closure, notes


def _is_archived(answer: object) -> bool:
    """In the archive nothing can be taken or answered: its waiting threads are no work."""
    return isinstance(answer, dict) and answer.get("archived") is True


class _PutAway:
    """The archive for a single wait: news only when it happens during it. Said at once about what is there
    already, it would end every restarted wait at once; such a wait goes on until the return."""

    def __init__(self) -> None:
        self.before: bool | None = None

    def event(self, answer: object) -> dict | None:
        before, self.before = self.before, _is_archived(answer)
        if before is None and self.before:
            _hint("It is in the archive. The wait goes on and reports what waits there after the return.")
        return {"event": "archived"} if before is False and self.before else None


def _closing_event(artifact: str, closure: str, *, project: str | None = None) -> dict:
    event = {"event": "review_closed", "artifact": artifact, "closure": closure}
    if project is not None:
        event["project"] = project
    return event


def _notes_event(artifact: str, submission: str, *, project: str | None = None) -> dict:
    event = {"event": "review_notes", "artifact": artifact, "submission": submission}
    if project is not None:
        event["project"] = project
    return event


def wait(c: Client, artifact_id: str, every: float, timeout: float) -> dict:
    """News on one file: comments waiting for the agent, comments resolved
    since the first poll, the file put away or gone, or the time up."""
    before = None  # the comments resolved at the first poll do not count
    put_away = _PutAway()

    def check(data: object) -> dict | None:
        nonlocal before
        comments, closure, notes = _read_watch_comments(data)
        if notes is not None:
            return _notes_event(artifact_id, notes)
        if closure is not None:
            return _closing_event(artifact_id, closure)
        waiting = [x for x in comments if x.get("agent") == "waiting" and not x.get("resolved")]
        if waiting and not _is_archived(data):
            return {"event": "waiting", "comments": waiting}
        if before is None:
            before = {x.get("n") for x in comments if x.get("resolved")}
        accepted = [x for x in comments if x.get("resolved") and x.get("n") not in before]
        if accepted:
            return {"event": "accepted", "comments": accepted}
        return put_away.event(data)

    path = f"/api/v1/artifacts/{artifact_id}/comments?watch=1"
    return _watch(c, lambda: path, every, timeout, check)


def wait_project(c: Client, project_id: str, every: float, timeout: float, *, maybe_file: bool) -> dict | None:
    """The same for every file of a project, files added later too, in one
    request per poll: the files with comments waiting for the agent, or
    with comments resolved since the first poll (by the server's clock), the
    project put away or gone, or the time up. None if ``maybe_file`` and the first
    answer is a 404: no such project, so the id may be a file's."""
    since = None
    seen = False
    put_away = _PutAway()

    def check(summary: object) -> dict | None:
        nonlocal since, seen
        files = summary.get("files") if isinstance(summary, dict) else None
        if not isinstance(files, list) or not all(isinstance(f, dict) for f in files):
            raise ValueError("not a project summary")
        seen = True
        if since is None:
            now = summary.get("now")
            if not isinstance(now, (int, float)) or isinstance(now, bool):
                raise ValueError("no time in the summary")
            since = float(now)
        for field, build in (("review_notes", _notes_event), ("review_closure", _closing_event)):
            for row in files:
                if (record := _review_closure(row.get(field))) is not None:
                    fid = row.get("id")
                    if not isinstance(fid, str) or not ID_RE.fullmatch(fid):
                        raise ValueError("invalid artifact ID")
                    return build(fid, record, project=project_id)
        for event in ("waiting", "accepted"):
            news = [
                {"id": f.get("id"), "title": f.get("title"), event: f[event]}
                for f in files
                if isinstance(f.get(event), int) and f[event] > 0
            ]
            if news:
                return {"event": event, "project": project_id, "files": news}
        return put_away.event(summary)

    def path() -> str:
        query = "" if since is None else f"?since={since!r}"
        return f"/api/v1/projects/{project_id}/summary{query}"

    event = _watch(c, path, every, timeout, check)
    return None if maybe_file and not seen and event["event"] == "gone" else event


def _watch_file(c: Client, artifact_id: str) -> tuple[dict[int, int], set[int], str | None, str | None, bool]:
    """Waiting/resolved comments, the pending close and notes IDs, and whether it is in the archive."""
    data = json.loads(c.send("GET", f"/api/v1/artifacts/{artifact_id}/comments?watch=1"))
    rows, closure, notes = _read_watch_comments(data)
    archived = _is_archived(data)
    waiting, resolved = {}, set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("n")) is not int:
            raise ValueError("no comment number")
        n = row["n"]
        if row.get("resolved") is True:
            resolved.add(n)
        elif row.get("agent") == "waiting" and not archived:
            replies = row.get("replies")
            if not isinstance(replies, list):
                raise ValueError("no reply list")
            waiting[n] = len(replies)
    return waiting, resolved, closure, notes, archived


def _new_waiting(before: dict[int, int], now: dict[int, int]) -> list[int]:
    return [n for n, reply_count in now.items() if before.get(n) != reply_count]


# The shipped proxy allows 2 API requests/s per IP, with a burst of 10.
# Keep each detail batch below the burst and space requests within it.
_PROJECT_DETAIL_COUNT = 6
_PROJECT_DETAIL_DELAY = 0.6


class _Subscription:
    def __init__(self, client: Client, target: str, kind: str | None) -> None:
        self.client, self.target, self.kind = client, target, kind
        self.detail_failure: str | None = None
        self.waiting: dict[str, dict[int, int]] = {}
        self.resolved: set[int] | None = None
        self.since: float | None = None
        self.accepted: dict[str, int] = {}
        self.next_detail: str | None = None
        self.review_closures: dict[str, str] = {}
        self.review_notes: dict[str, str] = {}
        self.archived = False

    def poll(self, deadline: float | None = None) -> list[dict]:
        self.detail_failure = None
        if self.kind != "a":
            # Only a bare ID may fall back to a file; not an explicit or
            # previously identified project that just disappeared.
            try:
                data = self.project_updates(deadline)
            except urllib.error.HTTPError as e:
                if e.code != 404 or self.kind is not None:
                    raise
                if deadline is not None and time.monotonic() >= deadline:
                    return []
            else:
                self.kind = "p"
                return data
        self.kind = "a"
        waiting, resolved, closure, notes, archived = _watch_file(self.client, self.target)
        news = _new_waiting(self.waiting.get(self.target, {}), waiting)
        closed = sorted(resolved - self.resolved) if self.resolved is not None else []
        self.waiting, self.resolved = {self.target: waiting}, resolved
        pending = {self.target: closure} if closure is not None else {}
        notes_pending = {self.target: notes} if notes is not None else {}
        events = self.review_updates(pending, notes_pending) + [
            {"event": event, "comments": [{"n": n} for n in numbers]}
            for event, numbers in (("waiting", news), ("accepted", closed))
            if numbers
        ]
        return events + self.put_away(archived)

    def put_away(self, archived: bool) -> list[dict]:
        """Said once. The watch goes on: what waits there is reported as new after the return."""
        before, self.archived = self.archived, archived
        return [{"event": "archived"}] if archived and not before else []

    def review_updates(self, pending: dict[str, str], notes: dict[str, str]) -> list[dict]:
        project = self.target if self.kind == "p" else None
        events = [
            _notes_event(fid, submission, project=project)
            for fid, submission in notes.items()
            if self.review_notes.get(fid) != submission
        ]
        events.extend(
            _closing_event(fid, closure, project=project)
            for fid, closure in pending.items()
            if self.review_closures.get(fid) != closure
        )
        self.review_closures, self.review_notes = pending, notes
        return events

    def project_updates(self, deadline: float | None) -> list[dict]:
        # Keep the first server timestamp as the baseline. Advancing to the
        # response's `now` can report the same concurrent approval twice.
        suffix = "" if self.since is None else f"?since={self.since!r}"
        path = f"/api/v1/projects/{self.target}/summary{suffix}"
        summary = json.loads(self.client.send("GET", path))
        if not isinstance(summary, dict) or not isinstance(summary.get("files"), list):
            raise ValueError("not a project summary")
        now = summary.get("now")
        if type(now) not in (int, float) or not math.isfinite(now):
            raise ValueError("no server clock")
        pending, accepted = [], self.accepted.copy()
        closures, notes = {}, {}
        news = {"waiting": [], "accepted": []}
        for row in summary["files"]:
            if not isinstance(row, dict) or not isinstance(fid := row.get("id"), str):
                raise ValueError("no file ID")
            if not ID_RE.fullmatch(fid) or any(type(row.get(k)) is not int or row[k] < 0 for k in news):
                raise ValueError("bad project file summary")
            if row["waiting"]:
                pending.append(fid)
            if (closure := _review_closure(row.get("review_closure"))) is not None:
                closures[fid] = closure
            if (submission := _review_closure(row.get("review_notes"))) is not None:
                notes[fid] = submission
            if self.since is not None:
                additional = row["accepted"] - accepted.get(fid, 0)
                if additional > 0:
                    news["accepted"].append({"id": fid, "accepted": additional})
                # Keep positive counts for files that leave and rejoin.
                if row["accepted"]:
                    accepted[fid] = row["accepted"]
                else:
                    accepted.pop(fid, None)
        if self.since is None:
            self.since = float(now)
        self.accepted = accepted
        news["waiting"] = self.project_waiting(pending, deadline)
        events = self.review_updates(closures, notes) + [
            {"event": event, "project": self.target, "files": files} for event, files in news.items() if files
        ]
        return events + self.put_away(_is_archived(summary))

    def project_waiting(self, pending: list[str], deadline: float | None) -> list[dict]:
        # A count alone misses different threads at the same queue size.
        # Keep snapshots we cannot refresh in this poll and rotate the batch.
        waiting = {fid: self.waiting[fid] for fid in pending if fid in self.waiting}
        if self.next_detail in pending:
            start = pending.index(self.next_detail)
            pending = pending[start:] + pending[:start]
        self.next_detail = None
        news = []
        for index, fid in enumerate(pending):
            if index == _PROJECT_DETAIL_COUNT or (
                deadline is not None and time.monotonic() + _PROJECT_DETAIL_DELAY >= deadline
            ):
                self.next_detail = fid
                break
            time.sleep(_PROJECT_DETAIL_DELAY)
            try:
                snapshot, *_ = _watch_file(self.client, fid)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    waiting.pop(fid, None)
                elif e.code == 429:
                    # Return partial updates and retry from here next poll.
                    self.detail_failure = "detail_rate_limited"
                    self.next_detail = fid
                    break
                elif e.code < 500:
                    raise
                else:
                    self.detail_failure = "detail_unavailable"
                continue
            except (OSError, ValueError, http.client.HTTPException):
                self.detail_failure = "detail_unavailable"
                continue
            if fresh := _new_waiting(waiting.get(fid, {}), snapshot):
                news.append({"id": fid, "waiting": len(fresh)})
            waiting[fid] = snapshot
        self.waiting = waiting
        return news


def subscribe(c: Client, target: str, kind: str | None, every: float, timeout: float) -> Iterator[dict]:
    state = _Subscription(c, target, kind)
    end = time.monotonic() + timeout if timeout else None
    while end is None or time.monotonic() < end:
        try:
            events = state.poll(end)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                yield {"event": "gone"}
                return
            if e.code != 429 and e.code < 500:
                # Don't inject an untrusted server error body into a monitor.
                sys.exit(f"artifacts wait: HTTP {e.code}")
        except (OSError, ValueError, http.client.HTTPException):
            pass
        else:
            yield from events
        left = end - time.monotonic() if end is not None else every
        if left <= 0:
            break
        time.sleep(min(every, left))
    yield {"event": "timeout"}


def _taken(c: Client, artifact_id: str) -> list[int] | None:
    """Take the waiting threads of a file: their numbers, None on failure."""
    try:
        rows = json.loads(c.send("POST", f"/api/v1/artifacts/{artifact_id}/take"))
    except urllib.error.HTTPError as e:
        e.close()
        return None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    if not isinstance(rows, list):
        return None
    return sorted(r["n"] for r in rows if isinstance(r, dict) and type(r.get("n")) is int)


def _claim(c: Client, target: str, event: dict) -> dict:
    """wait --take: the person sees the work started as soon as the agent
    is told, without a separate take the agent could forget."""
    if event.get("event") == "waiting":
        if "files" in event:
            for row in event["files"]:
                fid = row.get("id")
                valid = isinstance(fid, str) and ID_RE.fullmatch(fid)
                row["taken"] = _taken(c, fid) if valid else None
        else:
            event["taken"] = _taken(c, target)
    return event


def _state_dir() -> Path:
    if os.name == "nt":
        default = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        default = Path.home() / ".local" / "state"
    return Path(os.environ.get("XDG_STATE_HOME") or default) / "agent-artifacts"


def _origin_of(url: str) -> str:
    """scheme://host[:port], as the reliable watch keys its collectors. A
    service under a path prefix has no collector; its wait markers are
    keyed by the host alone."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{ipaddress.IPv6Address(host).compressed}]"
    port, default = parts.port, {"http": 80, "https": 443}.get(parts.scheme)
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")


def _marker(origin: str, target: str) -> Path:
    name = hashlib.sha256(json.dumps([origin, target]).encode()).hexdigest()
    return _state_dir() / "wait" / f"{name}.lock"


@contextlib.contextmanager
def _watching(c: Client, target: str) -> Iterator[None]:
    """While a wait runs, a shared lock on its target's marker tells upload
    and replace on this computer that the target is watched."""
    fd = None
    try:
        from watch_lock import acquire

        path = _marker(_origin_of(c.url), target)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        acquire(fd, shared=True, wait=True)
    except (ImportError, OSError, ValueError, RuntimeError):  # RuntimeError: no home directory
        pass  # watch anyway; only the hints suffer
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)


def _held(path: Path, *, probe_shared: bool) -> bool:
    """Whether a process holds a lock on ``path``. A wait holds a shared
    lock, so probe exclusively; a collector holds an exclusive one, so
    probe shared, as its own status check does."""
    from watch_lock import acquire, release

    try:
        fd = os.open(path, os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        if acquire(fd, shared=probe_shared):
            release(fd)
            return False
        return True
    finally:
        os.close(fd)


def _watched(c: Client, targets: list[tuple[str, str]]) -> bool | None:
    """Whether a wait or a reliable watch collector on this computer covers
    one of these (kind, ID) targets; None when this copy cannot tell."""
    try:
        origin = _origin_of(c.url)
        for kind, target in targets:
            key = hashlib.sha256(json.dumps([origin, kind, target]).encode()).hexdigest()
            collector = _state_dir() / "reliable-watch" / f"{key}.lock"
            if _held(_marker(origin, target), probe_shared=False) or _held(collector, probe_shared=True):
                return True
    except (ImportError, OSError, ValueError, RuntimeError):  # RuntimeError: no home directory
        return None
    return False


def _hint(text: str) -> None:
    print(f"artifacts_cli: {text}", file=sys.stderr, flush=True)


def _watch_hint(c: Client, answer: str) -> str:
    """After upload or replace: say so when nothing here watches the file
    or its project, so the agent starts a watcher before it forgets."""
    try:
        art = json.loads(answer)
        fid, link, project = art["id"], art["url"], art.get("project")
        peer = "agent" in art  # another agent's: its comments are not ours to take
    except (ValueError, KeyError, TypeError):
        return answer
    if not isinstance(fid, str) or not isinstance(link, str):
        return answer
    targets = [("a", fid)] + ([("p", project)] if isinstance(project, str) else [])
    if _watched(c, targets) is False:
        if isinstance(project, str) and not peer:
            link = link.rsplit("/a/", 1)[0] + f"/p/{project}"
        command = f"wait {link}" if peer else f"wait {link} --take"
        _hint(f"nothing on this computer watches {link} for review comments; start `{command}` in the background now")
    return answer


SPOT_RE = re.compile(r"data:image/(webp|jpeg|png);base64,([A-Za-z0-9+/]+=*)")
PIC_RE = re.compile(r"(\d{1,5})x(\d{1,5}):[0-9a-f]{16}")


def _spot_point(anchor: dict) -> dict | None:
    """Where the pin's point is in its spot picture, as fractions: the spot is
    the square ``anchor.box`` (left, top, side in the picture's pixels). A spot
    of 0.15.0 has none: its square is around the point, a quarter of the
    picture's shorter side (48 to 400 of its pixels), moved inside the picture
    at its edges (static/spots.js)."""
    m = PIC_RE.fullmatch(str(anchor.get("pic", "")))
    try:
        x, y = float(anchor["x"]), float(anchor["y"])
    except (KeyError, TypeError, ValueError):
        return None
    if not m:
        return None
    w, h = int(m[1]), int(m[2])
    box = anchor.get("box")
    if isinstance(box, list) and len(box) == 3 and all(type(n) is int for n in box) and box[2] > 0:
        left, top, side = box
    else:
        side = min(round(min(400, max(48, min(w, h) / 4))), w, h)
        if side <= 0:
            return None
        left = round(min(w - side, max(0, x * w - side / 2)))
        top = round(min(h - side, max(0, y * h - side / 2)))
    return {"x": round((x * w - left) / side, 3), "y": round((y * h - top) / side, 3)}


def _spots(answer: str, artifact_id: str, folder: Path | None) -> str:
    """The comments with each pin's spot picture saved in ``folder`` as
    ID-N.webp (or .jpg, .png) and its path in ``anchor.spot``, with
    ``anchor.spot_point`` where the point is in it; without a folder, a note
    in place of the picture's bytes."""
    try:
        data = json.loads(answer)
    except ValueError:
        return answer
    rows = data.get("comments") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return answer
    changed = False
    for row in rows:
        anchor = row.get("anchor") if isinstance(row, dict) else None
        if not isinstance(anchor, dict) or not isinstance(anchor.get("spot"), str):
            continue
        changed = True
        m = SPOT_RE.fullmatch(anchor["spot"])
        if folder is None or m is None:
            anchor["spot"] = "a picture of the spot: comments ID --spots DIR saves it"
            continue
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{artifact_id}-{int(row.get('n', 0))}.{'jpg' if m[1] == 'jpeg' else m[1]}"
        path.write_bytes(base64.b64decode(m[2]))
        anchor["spot"] = str(path)
        point = _spot_point(anchor)
        if point:
            anchor["spot_point"] = point
    return json.dumps(data, ensure_ascii=False) if changed else answer


def _take_hint(answer: str, ref: str) -> None:
    """After comments: name the threads waiting for the agent."""
    try:
        data = json.loads(answer)
        rows = data.get("comments") if isinstance(data, dict) else data
        waiting = [r["n"] for r in rows if r.get("agent") == "waiting" and not r.get("resolved")]
    except (ValueError, TypeError, KeyError, AttributeError):
        return
    if waiting:
        numbers = ", ".join(str(n) for n in waiting)
        _hint(
            f"threads {numbers} wait for the agent; before working on them run"
            f" `take {ref}`, so the person sees the work started"
        )


def event_line(event: dict) -> None:
    print(json.dumps(event), flush=True)


def _is_local(host: str | None) -> bool:
    """The same rule the server uses for a plain-HTTP public URL."""
    if not host:
        return False
    if host == "localhost" or host.endswith((".local", ".lan", ".localhost")):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private


def _number(n: str) -> str:
    if not n.isdecimal() or not n.isascii():
        raise Usage(f"not a comment number: {n}")
    return n


def _option(args: list[str], option: str) -> tuple[str | None, list[str]]:
    """The value after ``option`` and the arguments without the two."""
    if option not in args:
        return None, args
    i = args.index(option)
    if i + 1 == len(args):
        raise Usage(f"{option} needs a value")
    return args[i + 1], args[:i] + args[i + 2 :]


def _quote(name: str) -> str:
    return name.replace("\\", "\\\\").replace('"', "%22").replace("\r", "").replace("\n", "")


def run(argv: list[str], *, emit: Callable[[dict], None] = event_line) -> str | None:
    if not argv:
        raise Usage(USAGE)
    if argv[0] in ("help", "-h", "--help"):
        return USAGE.rstrip()
    cmd, args = argv[0], argv[1:]
    if cmd == "watch":
        import watch

        code = watch.main(args)
        if code:
            raise SystemExit(code)
        return None
    path = env_file()

    if cmd == "version":
        return VERSION
    if cmd == "setup":
        found = parse_settings(sys.stdin.read())
        if set(found) != {URL_VAR, KEY_VAR} or not all(found.values()):
            raise Usage(f"expected {URL_VAR}=... and {KEY_VAR}=... on stdin")
        # A wrong key or URL stops here, before anything is saved.
        Client(found[URL_VAR], found[KEY_VAR]).call("GET", "/api/v1/me")
        return save_settings(path, found[URL_VAR], found[KEY_VAR])
    if cmd == "login":
        no_browser = "--no-browser" in args
        args = [a for a in args if a != "--no-browser"]
        if len(args) > 1:
            raise Usage("usage: artifacts_cli.py login [URL] [--no-browser]")
        saved = parse_settings(path.read_text()) if path.is_file() else {}
        url = args[0] if args else os.environ.get(URL_VAR) or saved.get(URL_VAR)
        if not url:
            raise Usage("login needs the service's address: artifacts_cli.py login https://...")
        url = url.rstrip("/")
        key, name = login(url, open_browser=not no_browser)
        try:
            Client(url, key).send("GET", "/api/v1/me")
        except OSError as e:  # HTTPError too
            sys.exit(
                f"artifacts_cli: the agent {name!r} was connected, but its first call"
                f" failed ({e}); nothing was saved. Revoke it under Agent keys on the"
                " account page, then run login again"
            )
        return f"connected as {name or 'a new agent'}; " + save_settings(path, url, key)

    # URL and key from one place: a URL alone from a project's environment
    # with the saved key would send that key to another host.
    in_env = {v: os.environ.get(v) for v in (URL_VAR, KEY_VAR) if os.environ.get(v)}
    if len(in_env) == 1:
        (has,) = in_env
        missing = KEY_VAR if has == URL_VAR else URL_VAR
        raise Usage(f"{has} is set but {missing} is not: set both, or unset it to use the saved ones")
    from_env = bool(in_env)
    source = in_env or (parse_settings(path.read_text()) if path.is_file() else {})
    url, key = source.get(URL_VAR), source.get(KEY_VAR)
    if not url or not key:
        raise Usage(f"no key: run 'artifacts_cli.py setup' or set {URL_VAR} and {KEY_VAR}")
    c = Client(url, key)
    api, admin = "/api/v1/artifacts", "/api/v1/admin"

    def need(n: int, how: str, at_most: int | None = None) -> None:
        if len(args) < n or len(args) > (at_most if at_most is not None else n):
            raise Usage(f"usage: artifacts_cli.py {cmd} {how}")

    details: dict[str, str | int | None] = {}
    if cmd in ("upload", "replace", "set"):
        for field in ("title", "project", "section"):
            value, args = _option(args, f"--{field}")
            if value is not None:
                # "none" clears a field, which only `set` can do.
                if value == "none" and (cmd != "set" or field == "title"):
                    raise Usage(f"{cmd}: --{field} none only clears a project or section, with set")
                if field == "project" and value != "none":
                    value = _id(value, "p")
                details[field] = value
    if cmd == "set":
        order_value, args = _option(args, "--order")
        if order_value is not None:
            try:
                details["order"] = None if order_value == "none" else int(order_value)
            except ValueError:
                raise Usage("set: --order must be an integer or none") from None
    if cmd in ("upload", "project-new"):
        place, args = _option(args, "--place")
        if place is not None:
            if place not in PLACES:
                raise Usage(f"{cmd}: --place is shared or own")
            # An older service would not know the field and save the file where everyone can open it.
            if "places" not in json.loads(c.call("GET", "/api/v1/me")):
                raise Usage(f"{cmd}: this service has no second place for files, leave --place out")
            details["place"] = place
    opts = "[--title TEXT] [--project ID] [--section TEXT]"
    projects = "/api/v1/projects"

    def listed(path: str) -> str:
        if args not in ([], ["--archived"]):
            raise Usage(f"usage: artifacts_cli.py {cmd} [--archived]")
        if not args:
            return c.call("GET", path)
        answer = c.call("GET", f"{path}?archived=true")
        # An older service ignores the question and lists what is not put away.
        if any("archived_at" not in row for row in json.loads(answer)):
            raise Usage(f"{cmd}: this service has no archive")
        return answer

    match cmd:
        case "upload":
            need(1, f"FILE [NAME] {opts} [--place shared|own]", 2)
            name = args[1] if len(args) > 1 else None
            return _watch_hint(c, c.upload("POST", api, args[0], {"name": name, **details}))
        case "download":
            output, args = _option(args, "--output")
            need(1, "ID --output PATH")
            if not output:
                raise Usage("download requires --output PATH")
            return c.download(_id(args[0]), Path(output))
        case "replace":
            revision, args = _option(args, "--if-revision")
            need(2, f"ID FILE [NAME] [--if-revision REVISION] {opts}", 3)
            if revision is not None and not REVISION_RE.fullmatch(revision):
                raise Usage("--if-revision requires the revision returned by download")
            artifact = f"{api}/{_id(args[0])}"
            if revision is not None:
                artifact += "/content"
            name = args[2] if len(args) > 2 else None
            fields = {"name": name, **details}
            return _watch_hint(c, c.upload("PUT", artifact, args[1], fields, if_revision=revision))
        case "set":
            how = "ID [--title TEXT] [--project ID|none] [--section TEXT|none] [--order INTEGER|none]"
            need(1, how)
            if not details:
                raise Usage(f"usage: artifacts_cli.py set {how}")
            # Only here can a project or a section be cleared.
            for field in ("project", "section"):
                if details.get(field) == "none":
                    details[field] = None
            return c.json("PATCH", f"{api}/{_id(args[0])}", details)
        case "move" | "project-move":
            need(2, "ID shared|own")
            if args[1] not in PLACES:
                raise Usage(f"usage: artifacts_cli.py {cmd} ID shared|own")
            item = f"{projects}/{_id(args[0], 'p')}" if cmd == "project-move" else f"{api}/{_id(args[0])}"
            return c.json("PATCH", item, {"place": args[1]})
        case "default-place":
            need(1, "shared|own|ask")
            if args[0] not in (*PLACES, "ask"):
                raise Usage("usage: artifacts_cli.py default-place shared|own|ask")
            return c.json("PATCH", "/api/v1/me", {"default_place": args[0]})
        case "project-new":
            need(1, "TITLE [--place shared|own]")
            return c.json("POST", projects, {"title": args[0], **details})
        case "projects":
            return listed(projects)
        case "project":
            need(1, "ID")
            return c.call("GET", f"{projects}/{_id(args[0], 'p')}")
        case "project-rename":
            need(2, "ID TITLE")
            return c.json("PATCH", f"{projects}/{_id(args[0], 'p')}", {"title": args[1]})
        case "project-section-order":
            need(3, "ID SECTION INTEGER|none")
            try:
                order = None if args[2] == "none" else int(args[2])
            except ValueError:
                raise Usage("project-section-order: order must be an integer or none") from None
            return c.json("PUT", f"{projects}/{_id(args[0], 'p')}/sections/order", {"section": args[1], "order": order})
        case "project-delete":
            need(1, "ID")
            c.call("DELETE", f"{projects}/{_id(args[0], 'p')}")
            return "deleted"
        case "list":
            return listed(api)
        case "archive" | "restore" | "project-archive" | "project-restore":
            need(1, "ID")
            item = f"{projects}/{_id(args[0], 'p')}" if cmd.startswith("project-") else f"{api}/{_id(args[0])}"
            return c.json("PATCH", item, {"archived": cmd.endswith("archive")})
        case "delete":
            need(1, "ID")
            c.call("DELETE", f"{api}/{_id(args[0])}")
            return "deleted"
        case "comments":
            folder, args = _option(args, "--spots")
            need(1, "ID [--spots DIR]")
            answer = c.call("GET", f"{api}/{_id(args[0])}/comments")
            _take_hint(answer, args[0])
            return _spots(answer, _id(args[0]), Path(folder) if folder else None)
        case "review-source" | "review-notes-source":
            need(1, "ID")
            base = "notes/" if cmd == "review-notes-source" else ""
            return c.call("GET", f"{api}/{_id(args[0])}/review-report/{base}source")
        case "review-evidence" | "review-notes-evidence":
            notes = cmd == "review-notes-evidence"
            need(3, "ID SUBMISSION N" if notes else "ID CLOSURE N")
            artifact, record, thread = _id(args[0]), args[1], _number(args[2])
            if not ID_RE.fullmatch(record):
                raise Usage(
                    "expected the submission ID from review-notes-source"
                    if notes
                    else "expected the closure ID from review-source"
                )
            base, key = ("notes/", "submission_id") if notes else ("", "closure_id")
            return c.call("GET", f"{api}/{artifact}/review-report/{base}evidence/{thread}?{key}={record}")
        case "review-finalize" | "review-notes-update":
            need(2, "ID JSON_FILE")
            artifact = _id(args[0])
            path = Path(args[1])
            if not path.is_file():
                raise Usage("choose a local review JSON file")
            limit = 16 * 1024  # report routes use a bounded JSON body
            try:
                with path.open("rb") as f:
                    body = f.read(limit + 1)
            except OSError:
                raise Usage("could not read the review JSON file") from None
            if not 0 < len(body) <= limit:
                raise Usage("review JSON must be between 1 and 16384 bytes")
            # Send the original bytes: server rejects ambiguous JSON, and an
            # unresolved operation must be retried with its original inputs.
            operation = "notes" if cmd == "review-notes-update" else "finalize"
            return c.call("POST", f"{api}/{artifact}/review-report/{operation}", body, "application/json")
        case "comment":
            anchor, tail = _option(args[2:], "--anchor")
            args = args[:2] + tail
            need(2, "ID TEXT [--anchor JSON]")
            body = {"text": args[1]}
            if anchor is not None:
                try:
                    body["anchor"] = json.loads(anchor)
                except ValueError:
                    raise Usage("comment: --anchor must be JSON") from None
            return c.json("POST", f"{api}/{_id(args[0])}/comments", body)
        case "take":
            need(1, "ID")
            return c.call("POST", f"{api}/{_id(args[0])}/take")
        case "reply":
            # The option only before ID or after TEXT, so any TEXT can be sent.
            flags = ("--wrote", "--asked")
            state = "done"
            if args and args[0] in flags:
                state, args = args[0], args[1:]
            elif len(args) == 4 and args[3] in flags:
                state, args = args[3], args[:3]
            need(3, "[--wrote|--asked] ID N TEXT  or  ID N TEXT [--wrote|--asked]")
            state = state.removeprefix("--")
            return c.json(
                "POST",
                f"{api}/{_id(args[0])}/comments/{_number(args[1])}/reply",
                {"text": args[2], "state": state},
            )
        case "wait":
            every_arg, args = _option(args, "--every")
            limit_arg, args = _option(args, "--timeout")
            once, take = "--once" in args, "--take" in args
            args = [a for a in args if a not in ("--once", "--take")]
            need(1, "ID [--once] [--take] [--every SECONDS] [--timeout SECONDS]")
            every = float(every_arg or WATCH_EVERY)
            limit = float(limit_arg if limit_arg is not None else 6 * HOUR if once else 0)
            if not (math.isfinite(every) and math.isfinite(limit) and every >= 5 and limit >= 0):
                raise Usage("wait: --every 5 or more seconds, --timeout 0 (no limit) or more")
            # A link says which; a bare id is a project's if the server
            # knows such a project of ours, else a file's.
            target, kind = _wait_target(args[0])
            again = f"the watch of {args[0]} ended; start it again while review work goes on"
            with _watching(c, target):
                if not once:
                    for event in subscribe(c, target, kind, every, limit):
                        if event["event"] == "timeout":
                            _hint(again)
                        emit(_claim(c, target, event) if take else event)
                    return None
                event = None
                if kind != "a":
                    event = wait_project(c, target, every, limit, maybe_file=kind is None)
                event = event or wait(c, target, every, limit)
            if event["event"] == "timeout":
                _hint(again)
            return json.dumps(_claim(c, target, event) if take else event)
        case "resolve" | "reopen":
            need(2, "ID N")
            return c.json(
                "PATCH",
                f"{api}/{_id(args[0])}/comments/{_number(args[1])}",
                {"resolved": cmd == "resolve"},
            )
        case "delete-comment":
            need(2, "ID N")
            c.call("DELETE", f"{api}/{_id(args[0])}/comments/{_number(args[1])}")
            return "deleted"
        case "drop-drafts":
            need(1, "ID")
            c.call("DELETE", f"{api}/{_id(args[0])}/drafts")
            return "drafts deleted"
        case "me":
            return c.call("GET", "/api/v1/me")
        case "account-claim":
            need(0, "")
            return c.call("POST", "/api/v1/me/account-claim")
        case "new-key":
            if not from_env:
                _check_writable(path)  # before the old key stops working
            new = json.loads(c.call("POST", "/api/v1/me/key"))["key"]
            if from_env:
                return f"the old key no longer works; put the new one into {KEY_VAR}:\n{new}"
            try:
                write_settings(path, url, new)
            except OSError as e:
                # The old key is gone already: the new one must not be.
                print(
                    f"the old key no longer works, and the new one could not be saved to"
                    f" {path} ({e}); put this line into that file, or set {URL_VAR} and"
                    f" {KEY_VAR} in the environment:\n{KEY_VAR}={new}"
                )
                sys.exit(1)
            return f"the old key no longer works; the new one is saved to {path}"
        case "users":
            return c.call("GET", f"{admin}/users")
        case "stats":
            return c.call("GET", f"{admin}/stats")
        case "invite":
            need(1, "NAME [DAYS]", 2)
            body = {"name": args[0]}
            if len(args) > 1:
                body["ttl_seconds"] = round(float(args[1]) * DAY)
            return c.json("POST", f"{admin}/invites", body)
        case "invites":
            return c.call("GET", f"{admin}/invites")
        case "cancel-invite":
            need(1, "ID")
            c.call("DELETE", f"{admin}/invites/{args[0]}")
            return "cancelled"
        case "quota":
            need(2, "NAME MB|null")
            quota = None if args[1] == "null" else round(float(args[1]) * MB)
            return c.json("PATCH", f"{admin}/users/{args[0]}", {"quota_bytes": quota})
        case "remove":
            need(1, "NAME")
            c.call("DELETE", f"{admin}/users/{args[0]}")
            return "removed"
        case "settings":
            if not args:
                return c.call("GET", f"{admin}/settings")
            need(2, "|".join(SETTINGS) + " N")
            if args[0] not in SETTINGS:
                raise Usage(f"settings: one of {', '.join(SETTINGS)}")
            field, unit = SETTINGS[args[0]]
            return c.json("PATCH", f"{admin}/settings", {field: round(float(args[1]) * unit)})
    raise Usage(USAGE)


def main() -> None:
    # A comment in Cyrillic or with an emoji must not crash a cp1252 or
    # cp866 console after `take` has already moved it to "working".
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        out = run(sys.argv[1:])
    except KeyboardInterrupt:
        sys.exit(130)
    except Usage as e:
        print(str(e).rstrip(), file=sys.stderr)
        sys.exit(2)
    except (ValueError, OverflowError) as e:  # a number argument that does not parse
        print(f"artifacts_cli: {e}", file=sys.stderr)
        sys.exit(2)
    if out:
        print(out)


if __name__ == "__main__":
    main()
