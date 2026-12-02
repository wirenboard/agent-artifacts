"""Exercise the Workspace routes with synthetic Google and Drive data only.

From the repo root: uv run --locked python tests/browser/version-history-fixture.py OUT.json
Add --port 8768 to keep the same disposable app on the loopback interface.
"""

import argparse
import base64
import hashlib
import json
import re
import struct
import sys
import zlib
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import pytest
import uvicorn
from starlette.responses import RedirectResponse, Response

sys.path.insert(0, "tests")
from test_workspace_drive import env, login, upload
from test_workspace_web import MAIN, page_marker

from agent_artifacts.review_submissions import ReviewSubmission
from agent_artifacts.workspace_auth import SESSION_COOKIE


def fixture_png(rgb):
    def chunk(kind, payload):
        value = kind + payload
        return struct.pack(">I", len(payload)) + value + struct.pack(">I", zlib.crc32(value))

    rows = (b"\0" + bytes(rgb) * 480) * 260
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", 480, 260, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


@contextmanager
def seeded_workspace():
    with TemporaryDirectory() as d, pytest.MonkeyPatch.context() as mp:
        mock = env.__wrapped__(Path(d), mp)
        client, store, _, keys, *_ = next(mock)
        try:
            login(client, "author")
            project = store.add_project("agent-author", "History fixture")
            original = (
                b'<!doctype html><html><body><h1 id="spot">Old version</h1>'
                b'<button id="local">Try this</button><p>Exact old bytes</p></body></html>'
            )
            first = upload(client, keys["author"], "fixture.html", original, project=project.id).json()
            aid = first["id"]
            old = urlsplit(first["version_url"]).path
            for note, selector, word in (
                ("An old pin", "#spot", "Old version"),
                ("A missing spot", "#removed", "Not in the file"),
            ):
                anchor = {"type": "element", "selector": selector, "text": word, "x": 0.9, "y": 0.5, "width": 960}
                store.add_draft(
                    aid,
                    "fixture-browser",
                    author="Reviewer",
                    text=note,
                    anchor=json.dumps(anchor),
                    pin_version=old.rsplit("/", 1)[-1] if selector == "#spot" else None,
                )
            posted = store.publish(
                aid,
                "fixture-browser",
                author="Reviewer",
                text=None,
                submission=ReviewSubmission("author", "r" * 22, old.rsplit("/", 1)[-1], False),
            )
            store.add_draft(
                aid,
                "fixture-peer",
                author="Colleague",
                text="A captured reply",
                anchor=None,
                kind="reply",
                of_n=posted[0].n,
            )
            store.publish(
                aid,
                "fixture-peer",
                author="Colleague",
                text=None,
                submission=ReviewSubmission("author", "s" * 22, old.rsplit("/", 1)[-1], False),
            )
            versions = [old]
            for i in range(2, 8):
                content = (
                    f'<h1 id="spot" style="width:max-content;margin:54px 0 0 auto">New version</h1>'
                    f"<p>Exact bytes of version {i}</p>"
                ).encode()
                item = upload(client, keys["author"], "fixture.html", content, aid).json()
                dest = urlsplit(item["version_url"]).path
                versions.append(dest)
                store.add_draft(
                    aid,
                    "fixture-peer",
                    author="Colleague",
                    text=f"Reply captured on version {i}",
                    anchor=None,
                    kind="reply",
                    of_n=posted[0].n,
                )
                store.publish(
                    aid,
                    "fixture-peer",
                    author="Colleague",
                    text=None,
                    submission=ReviewSubmission("author", str(i) * 22, dest.rsplit("/", 1)[-1], False),
                )
            with store._conn(write=True) as db:
                db.executemany(
                    "UPDATE drive_versions SET saved_at=? WHERE version_id=?",
                    [
                        (store.clock() - (len(versions) - i - 1) * 14400, version.rsplit("/", 1)[-1])
                        for i, version in enumerate(versions)
                    ],
                )
            store.agent_reply(aid, posted[0].n, "Later answer not in history", "wrote", owner="agent-author")
            image_paths = []
            image = upload(
                client, keys["author"], "picture.png", fixture_png((100, 125, 180)), project=project.id
            ).json()
            image_paths.append(urlsplit(image["version_url"]).path)
            image_origin = image_paths[0].rsplit("/", 1)[-1]
            store.add_draft(
                image["id"],
                "fixture-browser",
                author="Reviewer",
                text="The image point",
                anchor=json.dumps({"type": "point", "x": 0.9, "y": 0.5}),
                pin_version=image_origin,
            )
            (point,) = store.publish(
                image["id"],
                "fixture-browser",
                author="Reviewer",
                text=None,
                submission=ReviewSubmission("author", "t" * 22, image_origin, False),
            )
            following = upload(client, keys["author"], "picture.png", fixture_png((180, 125, 100)), image["id"]).json()
            image_paths.append(urlsplit(following["version_url"]).path)
            store.add_draft(
                image["id"],
                "fixture-peer",
                author="Colleague",
                text="Same point in the replacement",
                anchor=None,
                kind="reply",
                of_n=point.n,
            )
            store.publish(
                image["id"],
                "fixture-peer",
                author="Colleague",
                text=None,
                submission=ReviewSubmission("author", "u" * 22, image_paths[-1].rsplit("/", 1)[-1], False),
            )
            mobile = upload(client, keys["author"], "mobile-editor.html", original, project=project.id).json()
            mid = mobile["id"]
            store.add_draft(mid, "fixture-peer", author="Colleague", text="A thread for a long reply", anchor=None)
            (thread,) = store.publish(mid, "fixture-peer", author="Colleague", text=None)
            browser_key = hashlib.sha256(b"workspace-google-sub\0author").hexdigest()
            store.add_draft(
                mid, browser_key, author="Author", text="A saved reply", anchor=None, kind="reply", of_n=thread.n
            )
            store.add_draft(mid, browser_key, author="Author", text="A saved comment", anchor=None)
            yield (
                client,
                {
                    "old": old,
                    "second": versions[1],
                    "latest": versions[-1],
                    "versions": versions,
                    "images": image_paths,
                    "stable": f"/a/{aid}",
                    "mobile_editor": f"/a/{mid}",
                    "mobile_raw": urlsplit(mobile["version_url"]).path + "/raw",
                },
            )
        finally:
            mock.close()


def serve(client, info, paths, port):
    """Bind only to local development. Never send the synthetic session cookie to the browser."""
    host = urlsplit(MAIN).netloc.encode()
    session = f"{SESSION_COOKIE}={client.cookies.get(SESSION_COOKIE)}".encode()
    allowed = set(paths) | {
        v + "/download" for v in info.get("versions", [info["old"], info["latest"]]) + info.get("images", [])
    }

    async def preview(scope, receive, send):
        url = scope["path"]
        if scope["method"] not in ("GET", "HEAD"):
            await Response(status_code=405)(scope, receive, send)
        elif url == "/":
            await RedirectResponse(info["stable"])(scope, receive, send)
        elif url in allowed or re.fullmatch(r"/static/[a-z0-9.-]+", url):
            headers = [(key, val) for key, val in scope["headers"] if key not in (b"host", b"cookie", b"authorization")]
            scope = dict(scope, scheme="https", headers=headers + [(b"host", host), (b"cookie", session)])
            await client.app(scope, receive, send)
        else:
            await Response(status_code=404)(scope, receive, send)

    uvicorn.run(preview, host="127.0.0.1", port=port, lifespan="off", proxy_headers=False, ws="none")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    with seeded_workspace() as (client, info):
        stable = info["stable"]
        marker = page_marker(client, stable)
        records = {}
        editor = info["mobile_editor"]
        image = info["images"][-1].split("/versions/")[0]
        paths = [
            stable,
            stable + "/comments",
            stable + "/drafts",
            editor,
            editor + "/comments",
            editor + "/drafts",
            info["mobile_raw"],
            image,
            image + "/comments",
            image + "/drafts",
        ]
        paths += [path + suffix for path in info["versions"] + info["images"] for suffix in ("", "/raw")]
        keys = {
            "content-type",
            "content-security-policy",
            "cache-control",
            "cross-origin-opener-policy",
            "x-artifact-version",
            "x-review-state",
        }
        variants = [path + "?pane=1" for path in info["versions"] + info["images"]]
        for path in paths + variants:
            params = {"version": info["latest"].rsplit("/", 1)[-1]} if path == stable + "/comments" else None
            r = client.get(path, headers={"X-Workspace-Session": marker}, params=params)
            assert r.status_code == 200, path
            records[path] = {
                "body": base64.b64encode(r.content).decode(),
                "headers": {k: v for k, v in r.headers.items() if k in keys},
            }
        args.output.write_text(json.dumps({"records": records, **info}))
        if args.port:
            serve(client, info, paths, args.port)


if __name__ == "__main__":
    main()
