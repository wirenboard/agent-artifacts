import base64
import importlib.util
import json
import re
import zipfile
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("extension_build", Path(__file__).parent.parent / "extension/build.py")
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)


def manifests(dist):
    return [json.loads((dist / browser / "manifest.json").read_text()) for browser in ("chrome", "firefox")]


def test_the_default_build_keeps_the_pinned_ids_and_no_server(tmp_path):
    build.build(dist=tmp_path)
    chrome, firefox = manifests(tmp_path)
    assert build.chrome_id(chrome["key"]) == "ndianfncllmhgafjpfoigihmghbjdoaj"
    assert firefox["browser_specific_settings"]["gecko"]["id"] == "screenshots@agent-artifacts"
    for browser in ("chrome", "firefox"):
        assert build.PRESET in (tmp_path / browser / "popup.js").read_text()


def test_the_build_holds_the_series(tmp_path):
    """Every page's scripts are in the package; Firefox's event page loads the series store first
    (Chrome's worker imports it), and the series asks only for the page's context menu."""
    zips = build.build(dist=tmp_path)
    chrome, firefox = manifests(tmp_path)
    assert firefox["background"] == {"scripts": ["series.js", "background.js"]}
    assert chrome["background"] == {"service_worker": "background.js"}
    assert 'importScripts("series.js")' in (tmp_path / "chrome/background.js").read_text()
    for manifest in (chrome, firefox):
        assert manifest["permissions"] == ["activeTab", "storage", "identity", "scripting", "contextMenus"]
        assert manifest["commands"]["add-frame"]["suggested_key"] == {"default": "Alt+Shift+S"}
    for browser, archive in zip(("chrome", "firefox", "chrome"), zips, strict=True):
        folder = tmp_path / browser
        for page in ("popup.html", "series.html"):
            for script in re.findall(r'(?:src|href)="([^"]+)"', (folder / page).read_text()):
                assert (folder / script).is_file(), f"{browser}/{page} needs {script}"
        with zipfile.ZipFile(archive) as z:
            assert {"series.html", "series.js", "series-tab.js", "series.css", "server.js"} <= set(z.namelist())


def test_the_web_store_package_is_the_chrome_one_without_the_key(tmp_path):
    chrome, _, store = build.build(dist=tmp_path)
    with zipfile.ZipFile(chrome) as a, zipfile.ZipFile(store) as b:
        assert a.namelist() == b.namelist()
        mine, theirs = (json.loads(z.read("manifest.json")) for z in (a, b))
        assert mine.pop("key") and mine == theirs
        assert all(a.read(name) == b.read(name) for name in a.namelist() if name != "manifest.json")


def test_firefox_is_told_what_leaves_the_browser(tmp_path):
    build.build(dist=tmp_path)
    declared = manifests(tmp_path)[1]["browser_specific_settings"]["gecko"]["data_collection_permissions"]
    assert declared == {"required": ["authenticationInfo", "browsingActivity", "websiteContent"]}


def test_a_build_of_your_own_has_its_ids_and_server(tmp_path):
    key = base64.b64encode(b"\x30\x82 not a real key but any bytes fix an ID").decode()
    build.build("https://Art.Example.org:8443/", "@screenshots.own_example", key, dist=tmp_path)
    chrome, firefox = manifests(tmp_path)
    assert chrome["key"] == key and build.chrome_id(key) != "ndianfncllmhgafjpfoigihmghbjdoaj"
    assert len(build.chrome_id(key)) == 32 and set(build.chrome_id(key)) <= set("abcdefghijklmnop")
    assert firefox["browser_specific_settings"]["gecko"]["id"] == "@screenshots.own_example"
    for browser in ("chrome", "firefox"):
        popup = (tmp_path / browser / "popup.js").read_text()
        assert 'const PRESET_SERVER = "https://art.example.org:8443";' in popup and build.PRESET not in popup


@pytest.mark.parametrize(
    "server",
    [
        "https://exa mple.org",
        "https://a*b.example.org",
        "https://:pw@art.example.org",
        "https://art.example.org\\@evil.example",
        "https://art.example.org:0",
        "http://art.example.org",
        "art.example.org",
        "https://art.example.org/path",
        "https://u@art.example.org",
        "https://art.example.org?x=1",
        "https://art.example.org:abc",
        "https://",
    ],
)
def test_a_server_that_is_not_an_https_origin_is_refused(tmp_path, server):
    with pytest.raises(ValueError, match="--server"):
        build.build(server, dist=tmp_path)


@pytest.mark.parametrize(
    ("server", "origin"),
    [
        ("https://art.example.org:443/", "https://art.example.org"),
        ("https://пример.example", "https://xn--e1afmkfd.example"),
        ("HTTPS://ART.example.org", "https://art.example.org"),
    ],
)
def test_the_server_is_the_origin_the_popup_saves(server, origin):
    assert build.server_origin(server) == origin


def test_a_local_server_is_allowed_for_testing(tmp_path):
    build.build("http://127.0.0.1:8080", dist=tmp_path)
    assert 'const PRESET_SERVER = "http://127.0.0.1:8080";' in (tmp_path / "chrome/popup.js").read_text()


@pytest.mark.parametrize("firefox_id", ["no-at-sign", "a@b c", "{not-a-guid}", "", "a+b@c", "a@" + "b" * 79])
def test_a_bad_firefox_id_is_refused(tmp_path, firefox_id):
    with pytest.raises(ValueError, match="--firefox-id"):
        build.build(firefox_id=firefox_id, dist=tmp_path)


def test_a_bad_chrome_key_is_refused(tmp_path):
    with pytest.raises(ValueError, match="--chrome-key"):
        build.build(chrome_key="not base64!", dist=tmp_path)


def test_the_command_reads_the_environment_and_prints_the_ids(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(build, "DIST", tmp_path)
    monkeypatch.setattr(build, "build", lambda *a, _real=build.build: _real(*a, dist=tmp_path))
    monkeypatch.setenv("EXTENSION_SERVER", "https://art.example.org")
    monkeypatch.setenv("EXTENSION_FIREFOX_ID", "screenshots@own.example")
    key = base64.b64encode(b"another public key").decode()
    monkeypatch.setenv("EXTENSION_CHROME_KEY", key)
    assert build.main([]) == 0
    out, err = capsys.readouterr()
    assert out.count(".zip") == 3 and json.loads((tmp_path / "chrome/manifest.json").read_text())["key"] == key
    assert f"AA_EXTENSION_IDS: {build.chrome_id(key)} screenshots@own.example" in err
    assert '"https://art.example.org"' in (tmp_path / "firefox/popup.js").read_text()
    assert build.main(["--server", "http://art.example.org"]) == 2


def test_the_build_and_the_server_take_the_same_ids(tmp_path):
    from agent_artifacts.config import CHROME_ID, FIREFOX_ID, check_extension_id

    assert build.FIREFOX_ID_RE.pattern == FIREFOX_ID.pattern
    key = base64.b64encode(b"any public key").decode()
    assert CHROME_ID.fullmatch(build.chrome_id(key))
    assert check_extension_id(build.FIREFOX_ID) == build.FIREFOX_ID
