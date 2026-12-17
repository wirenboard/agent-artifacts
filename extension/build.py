"""Build the browser extension: dist/chrome and dist/firefox, a zip of each, and one for the Chrome Web Store.

    python3 extension/build.py [--server URL] [--firefox-id ID] [--chrome-key KEY]

The version is project.version of pyproject.toml. The product's site.css is copied in, so the
popup looks like the service. The Firefox folder is what `web-ext sign` signs into an .xpi.

A build of your own, signed with your own addons.mozilla.org account, needs its own IDs:
--firefox-id is the add-on ID, --chrome-key the base64 public key that fixes the Chrome ID.
--server fills in the popup's server field on first run, so people only press Connect;
without it the popup fills in the server of an account page it is opened on. Each
option also comes from EXTENSION_SERVER, EXTENSION_FIREFOX_ID and EXTENSION_CHROME_KEY. The IDs
of the build are printed: the server lists them in AA_EXTENSION_IDS. The Chrome Web Store gives
its item an ID of its own, so its zip has no key.
"""

import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
SRC = Path(__file__).resolve().parent
DIST = SRC / "dist"
FIREFOX_ID = "screenshots@agent-artifacts"
# As Firefox takes it: up to 80 characters of name@domain (the name may be empty) or a {GUID}.
FIREFOX_ID_RE = re.compile(r"[A-Za-z0-9._-]*@[A-Za-z0-9._-]+|\{[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}")
HOST_RE = re.compile(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*")  # the host names the popup accepts
PRESET = 'const PRESET_SERVER = "";'
# Copied as they are; popup.js is written with the preset server, site.css and the icons from elsewhere.
FILES = (
    "background.js",
    "series.js",
    "server.js",
    "popup.html",
    "popup.css",
    "series.html",
    "series.css",
    "series-tab.js",
)


def chrome_id(key: str) -> str:
    """The extension ID Chrome derives from a manifest key: the first 128 bits of the
    SHA-256 of the public key, each hex digit written as a letter a-p."""
    digest = hashlib.sha256(base64.b64decode(key, validate=True)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def server_origin(value: str) -> str:
    """``value`` as the origin the popup saves: https, or http on localhost; a host name the
    popup accepts, no path, query or user, and no default port."""
    parts = urlsplit(value.strip())
    try:
        port = parts.port
        host = (parts.hostname or "").encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        port, host = None, ""
    local = parts.scheme == "http" and host in ("localhost", "127.0.0.1")
    if not (
        (parts.scheme == "https" or local)
        and HOST_RE.fullmatch(host)
        and port != 0
        and "@" not in parts.netloc
        and "\\" not in value
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
    ):
        raise ValueError(f"--server must be an https origin like https://art.example.org: {value!r}")
    default = {"https": 443, "http": 80}[parts.scheme]
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")


def manifest(browser: str, version: str, firefox_id: str, chrome_key: str) -> dict:
    data = json.loads((SRC / "manifest.json").read_text())
    data["version"] = version
    if browser == "chrome":
        data["key"] = chrome_key
    else:
        # Firefox runs the background as an event page.
        data["background"] = {"scripts": ["series.js", "background.js"]}
        # tabs.captureTab needs access to all sites in Firefox; asked on the first Full page.
        data["optional_host_permissions"] = [*data["optional_host_permissions"], "<all_urls>"]
        data["browser_specific_settings"] = {
            "gecko": {
                "id": firefox_id,
                "strict_min_version": "140.0",
                # What goes to the person's server: screenshots, titles and addresses of the captured
                # pages, and the key that server issued.
                "data_collection_permissions": {
                    "required": ["authenticationInfo", "browsingActivity", "websiteContent"]
                },
            },
        }
    return data


def build(server: str = "", firefox_id: str = FIREFOX_ID, chrome_key: str = "", dist: Path = DIST) -> list[Path]:
    if len(firefox_id) > 80 or not FIREFOX_ID_RE.fullmatch(firefox_id):
        raise ValueError(f"--firefox-id must be name@domain or a {{GUID}}: {firefox_id!r}")
    chrome_key = chrome_key.strip() or (SRC / "chrome-key.txt").read_text().strip()
    try:
        chrome_id(chrome_key)
    except (binascii.Error, ValueError):
        raise ValueError("--chrome-key must be the base64 public key of the extension") from None
    popup = (SRC / "popup.js").read_text()
    if server:
        if popup.count(PRESET) != 1:
            raise ValueError("popup.js has no PRESET_SERVER line to fill in")
        popup = popup.replace(PRESET, f"const PRESET_SERVER = {json.dumps(server_origin(server))};")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    shutil.rmtree(dist, ignore_errors=True)
    zips = []
    for browser in ("chrome", "firefox"):
        out = dist / browser
        out.mkdir(parents=True)
        for name in FILES:
            shutil.copy(SRC / name, out / name)
        (out / "popup.js").write_text(popup)
        shutil.copy(ROOT / "src/agent_artifacts/static/site.css", out / "site.css")
        shutil.copytree(SRC / "icons", out / "icons", ignore=shutil.ignore_patterns("*.svg"))
        data = manifest(browser, version, firefox_id, chrome_key)
        (out / "manifest.json").write_text(json.dumps(data, indent=2) + "\n")
        archive = dist / f"agent-artifacts-{browser}-{version}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for file in sorted(f for f in out.rglob("*") if f.is_file()):
                z.write(file, file.relative_to(out))
        zips.append(archive)
    store = dist / f"agent-artifacts-store-chrome-{version}.zip"
    with zipfile.ZipFile(zips[0]) as chrome, zipfile.ZipFile(store, "w", zipfile.ZIP_DEFLATED) as z:
        for name in chrome.namelist():
            data = chrome.read(name)
            if name == "manifest.json":
                data = json.dumps({k: v for k, v in json.loads(data).items() if k != "key"}, indent=2) + "\n"
            z.writestr(name, data)
    return [*zips, store]


def main(argv: list[str] | None = None) -> int:
    env = os.environ
    parser = argparse.ArgumentParser(description="Build the browser extension into extension/dist.")
    parser.add_argument("--server", default=env.get("EXTENSION_SERVER", ""), help="server the popup shows first")
    parser.add_argument("--firefox-id", default=env.get("EXTENSION_FIREFOX_ID", "") or FIREFOX_ID)
    parser.add_argument("--chrome-key", default=env.get("EXTENSION_CHROME_KEY", ""), help="base64 public key")
    args = parser.parse_args(argv)
    try:
        archives = build(args.server, args.firefox_id, args.chrome_key)
    except ValueError as error:
        print(f"build.py: {error}", file=sys.stderr)
        return 2
    for archive in archives:
        print(archive)
    key = json.loads((DIST / "chrome/manifest.json").read_text())["key"]
    print(f"IDs for AA_EXTENSION_IDS: {chrome_id(key)} {args.firefox_id}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
