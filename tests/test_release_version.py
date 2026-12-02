import re
from importlib.metadata import version
from pathlib import Path


def test_changelog_matches_installed_service_release():
    release = version("agent-artifacts")
    assert re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", release)

    changelog = (Path(__file__).resolve().parents[1] / "CHANGELOG.md").read_text()
    releases = re.findall(r"^## \[(\S+)\] - [0-9]{4}-[0-9]{2}-[0-9]{2}$", changelog, re.M)
    assert releases and releases[0] == release
