"""Fixtures of the asynchronous Drive core; the fakes live in drive_core_fakes.py."""

import pytest


@pytest.fixture
def async_google(monkeypatch):
    from drive_core_fakes import FakeGoogle

    from agent_artifacts import drive_calls

    fake = FakeGoogle()
    monkeypatch.setattr(drive_calls, "clock", lambda: fake.now)
    return fake


@pytest.fixture
def async_grants(tmp_path):
    from drive_core_fakes import PEOPLE, POLICY, refresh_of

    from agent_artifacts.drive_grants import WorkspaceDriveGrants

    kept = WorkspaceDriveGrants(tmp_path, POLICY)
    for who in PEOPLE:
        kept.put(who, refresh_of(who))
    return kept
