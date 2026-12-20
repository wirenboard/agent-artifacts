"""A disposable viewer on the loopback interface: local files, no accounts.

From the repo root: uv run --locked python tests/browser/viewer-fixture.py OUT.json [--port 8767]
OUT.json holds `base`, the `key` of the agent that owns the files, and their ids:

- `page` and `image` have three comments each, the first one answered by the agent;
- `empty`, `blank`, `pdf` and `zip` (a page, an image, a PDF, an archive) have none;
- `review`, for the scripts desktop-fullscreen-*, has one long thread and a draft;
- `id` is `page`, for the scripts that take one.

A script that takes BASE_URL and ARTIFACT_ID gets `base` and one of these ids.
"""

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from starlette.testclient import TestClient

from agent_artifacts.config import Config
from agent_artifacts.store import Store
from agent_artifacts.web import create_app

PAGE = b"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Checkout</title><style>
body{font:16px system-ui;margin:0;padding:16px 16px 60px}button{height:40px;min-width:40px}
p{margin:24px 0;display:flex;justify-content:space-between}</style>
<div id="surface" tabindex="0"><h1>Your order</h1>
<p>Flat white <button id="plus">+</button></p>
<p>In the cart <b id="count">1</b> <button id="more">One more</button></p>
<p>Leave at the door <input id="door" type="checkbox"></p>
<button id="go">Go to payment</button></div>
<p><input id="entry" aria-label="Note"></p><div id="editable" contenteditable="true">Edit me</div>
<button id="claimed-key">Keeps C</button>
<script>const n=document.getElementById("count");for(const id of ["plus","more"])
document.getElementById(id).onclick=()=>{n.textContent=+n.textContent+1};
document.getElementById("claimed-key").onkeydown=e=>{if(e.key==="c")e.preventDefault()};</script></html>"""

REVIEW = b"""<!doctype html><meta charset="utf-8"><title>Report</title><body style="margin:0">
<div id="preview" style="height:420px;background:#eef">
<h1 style="margin:0;padding:80px 20px">Share the result</h1></div>"""


def png(width=480, height=700):
    def chunk(kind, payload):
        value = kind + payload
        return struct.pack(">I", len(payload)) + value + struct.pack(">I", zlib.crc32(value))

    rows = (b"\0" + bytes((214, 222, 235)) * width) * height
    head = chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0))
    return b"\x89PNG\r\n\x1a\n" + head + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    with TemporaryDirectory() as d:
        store = Store(Path(d), max_total_bytes=10**8)
        app = create_app(Config(data_dir=Path(d), public_url=base), store)
        key = store.add_agent("fixture")
        client = TestClient(app, headers={"Authorization": f"Bearer {key}"})

        def upload(name, content):
            r = client.post("/api/v1/artifacts", files={"file": (name, content)}, data={"title": "Checkout"})
            assert r.status_code == 201, r.text
            return r.json()["id"]

        def comment(aid, *anchors):
            texts = ("Too small for a thumb", "Should this be on by default?", "Say the total here")
            for text, anchor in zip(texts, anchors, strict=True):
                store.add_draft(aid, "fixture-peer", author="Maria", text=text, anchor=json.dumps(anchor))
            first, *_ = store.publish(aid, "fixture-peer", author="Maria", text=None)
            store.agent_reply(aid, first.n, "Made it bigger", "done", owner="fixture")

        page, image = upload("page.html", PAGE), upload("image.png", png())
        spot = {"type": "element", "x": 0.5, "y": 0.5, "width": 1280}
        comment(page, *({**spot, "selector": s, "text": t} for s, t in (("#plus", "+"), ("#door", ""), ("#go", "Go"))))
        comment(image, *({"type": "point", "x": 0.5, "y": y} for y in (0.2, 0.45, 0.7)))
        review = upload("review.html", REVIEW)
        anchor = {**spot, "selector": "#preview", "text": "Share the result", "x": 0.75, "y": 0.3}
        store.add_draft(
            review, "fixture-peer", author="Maria", text="Can we show the timezone?", anchor=json.dumps(anchor)
        )
        (thread,) = store.publish(review, "fixture-peer", author="Maria", text=None)
        for i in range(6):
            store.agent_reply(
                review, thread.n, f"Answer {i + 1}: it is in the header of the table", "wrote", owner="fixture"
            )
        author = hashlib.sha256(b"a" * 22).hexdigest()  # the key desktop-fullscreen-review.cjs sends
        store.add_draft(review, author, author="Alex", text="Keep the full timestamp in CSV.", anchor=None)
        args.output.write_text(
            json.dumps({
                "base": base, "key": key, "id": page, "page": page, "image": image, "review": review,
                "empty": upload("empty.html", PAGE), "blank": upload("blank.png", png()),
                "pdf": upload("empty.pdf", b"%PDF-1.4\n%%EOF\n"),
                "zip": upload("empty.zip", b"PK\5\6" + bytes(18)),
            })
        )  # fmt: skip
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    sys.exit(main())
