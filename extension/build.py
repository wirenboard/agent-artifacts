"""Build the browser extension: dist/chrome and dist/firefox, and a zip of each.

    python3 extension/build.py

The version is project.version of pyproject.toml. The product's site.css is copied in, so the
popup looks like the service. The Firefox folder is what `web-ext sign` signs into an .xpi.
"""

import json
import shutil
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = Path(__file__).resolve().parent
DIST = SRC / "dist"
FIREFOX_ID = "screenshots@agent-artifacts"


def manifest(browser: str, version: str) -> dict:
    data = json.loads((SRC / "manifest.json").read_text())
    data["version"] = version
    if browser == "chrome":
        data["key"] = (SRC / "chrome-key.txt").read_text().strip()
    else:
        # Firefox runs the background as an event page and needs scripting to measure a page.
        data["background"] = {"scripts": ["background.js"]}
        data["permissions"] = [*data["permissions"], "scripting"]
        # tabs.captureTab needs access to all sites in Firefox; asked on the first Full page.
        data["optional_host_permissions"] = [*data["optional_host_permissions"], "<all_urls>"]
        data["browser_specific_settings"] = {
            "gecko": {
                "id": FIREFOX_ID,
                "strict_min_version": "140.0",
                "data_collection_permissions": {"required": ["none"]},
            },
        }
    return data


def build() -> list[Path]:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    shutil.rmtree(DIST, ignore_errors=True)
    zips = []
    for browser in ("chrome", "firefox"):
        out = DIST / browser
        out.mkdir(parents=True)
        for name in ("background.js", "popup.html", "popup.js", "popup.css"):
            shutil.copy(SRC / name, out / name)
        shutil.copy(ROOT / "src/agent_artifacts/static/site.css", out / "site.css")
        shutil.copytree(SRC / "icons", out / "icons", ignore=shutil.ignore_patterns("*.svg"))
        (out / "manifest.json").write_text(json.dumps(manifest(browser, version), indent=2) + "\n")
        archive = DIST / f"agent-artifacts-{browser}-{version}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for file in sorted(f for f in out.rglob("*") if f.is_file()):
                z.write(file, file.relative_to(out))
        zips.append(archive)
    return zips


if __name__ == "__main__":
    for archive in build():
        print(archive)
