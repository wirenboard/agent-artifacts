"""Version history from the real local schema, with an in-memory Drive fake."""
import json
from contextlib import contextmanager

import pytest
from test_drive_store import FakeDrive, put

from agent_artifacts.pin_history import PinHistory
from agent_artifacts.review_submissions import ReviewSubmission
from agent_artifacts.store import Store, hash_key
from agent_artifacts.version_history import CapturedReply, read_version_history


@pytest.fixture
def history_store(tmp_path):
    now = [100.0]
    store = Store(tmp_path, max_total_bytes=1000, ttl_seconds=10, clock=lambda: now[0])
    key = store.add_agent("alice")
    store.accounts.google_account("reviewer")
    account = store.accounts.claim_agent(store.accounts.issue_claim(hash_key(key)),
                                         google_subject="reviewer")
    project = store.add_project("alice", "Reviews")
    return store, FakeDrive(), project.id, account.account_id, now


def publish(store, item, ident, *, text=None, key="browser", closing=False):
    submission = ReviewSubmission("reviewer", ident * 22, item.version_id, closing)
    return store.publish(item.id, key, author="Reviewer", text=text, submission=submission)


def history(store, item, file_id):
    return read_version_history(store, item.id, authorized_file_id=file_id,
                                selected_version_id=item.version_id)


def test_selected_version_reads_only_its_captured_rounds_and_reply_prefixes(history_store):
    store, drive, project, _, _ = history_store
    first = put(store, drive, b"old", project=project)
    file_id = store.get_drive(first.id)[1].file_id
    store.publish(first.id, "browser", author="Reviewer", text="Unbound publication")
    anchor = {"type": "element", "selector": "#old", "text": "Old", "x": .5, "y": .5, "width": 900}
    store.add_draft(first.id, "browser", author="Reviewer", text="Old layout",
                    anchor=json.dumps(anchor))
    (old,) = publish(store, first, "a")
    assert old.anchor is not None
    store.agent_reply(first.id, old.n, "Unbound agent reply", "done", owner="alice")

    second = put(store, drive, b"longer replacement", first.id)
    store.add_draft(first.id, "browser", author="Reviewer", text="Check the replacement",
                    kind="reply", of_n=old.n, anchor=None)
    _, newer = publish(store, second, "b", text="Feedback on second version")
    store.add_draft(first.id, "peer", author="Peer", text="", kind="approve",
                    of_n=newer.n, anchor=None)
    publish(store, second, "c", key="peer")
    store.add_draft(first.id, "peer", author="Peer", text="", kind="reject",
                    of_n=newer.n, anchor=None)
    store.publish(first.id, "peer", author="Peer", text=None)  # not captured
    assert store.comments(first.id)[1][-1].rejected_by == "Peer"

    third = put(store, drive, b"third", first.id)
    (closed,) = publish(store, third, "d", text="Closing comment", closing=True)
    # The closure's aggregate includes threads from previous versions.
    with store._conn() as db:
        (evidence,) = db.execute("SELECT evidence FROM review_submissions WHERE closing=1").fetchone()
    assert set(json.loads(evidence)) == {str(n) for n in (old.n, newer.n, closed.n)}

    # Neither an uncaptured reply at the same time nor a post-close
    # submission with no capture can enter a version's captured discussion.
    store.agent_reply(first.id, old.n, "Later agent reply", "done", owner="alice")
    publish(store, third, "e", text="Uncaptured post-close publication")
    store.add_draft(first.id, "browser", author="Reviewer", text="Private draft", anchor=None)
    store.add_draft(first.id, "browser", author="Reviewer", text="Private reply draft",
                    kind="reply", of_n=closed.n, anchor=None)
    fourth = put(store, drive, b"no discussion", first.id)

    first_history = history(store, first, file_id)
    assert first_history.selected_version_id == first.version_id
    assert first_history.latest_version_id == fourth.version_id
    assert [(v.version_id, v.name, v.kind, v.size) for v in first_history.versions] == [
        (v.version_id, v.name, v.kind, v.size) for v in (fourth, third, second, first)
    ]
    (first_round,) = first_history.captured_rounds
    (original,) = first_round.threads
    assert (original.n, original.author, original.text) == (old.n, "Reviewer", "Old layout")
    assert original.replies == () and original.anchor == anchor

    second_history = history(store, second, file_id)
    reply_round, decision_round = second_history.captured_rounds
    assert not reply_round.closing and reply_round.published_at == first_round.published_at
    carried, new = reply_round.threads
    assert (carried.n, new.n) == (old.n, newer.n)
    assert carried.replies == (
        CapturedReply("agent", "Unbound agent reply", True),
        CapturedReply("Reviewer", "Check the replacement", False),
    )
    assert carried.anchor == anchor  # the same candidate for the locator; no new anchor or origin
    assert (new.text, new.decision, new.resolved, new.replies) == (
        "Feedback on second version", None, False, (),
    )
    (decided,) = decision_round.threads
    assert (decided.n, decided.decision) == (newer.n, "approved")

    (closing_round,) = history(store, third, file_id).captured_rounds
    assert closing_round.closing
    assert [thread.text for thread in closing_round.threads] == ["Closing comment"]
    assert closing_round.threads[0].replies == ()
    assert history(store, fourth, file_id).captured_rounds == ()


def test_pin_history_uses_placement_distinct_captures_and_selected_boundary(history_store):
    store, drive, project, _, _ = history_store
    first = put(store, drive, b"origin", project=project)
    file_id = store.get_drive(first.id)[1].file_id
    anchor = json.dumps({"type": "element", "selector": "#spot", "text": "Spot", "x": .3, "y": .4})
    known = store.add_draft(first.id, "browser", author="Reviewer", text="Draft on first version",
                            anchor=anchor, pin_version=first.version_id)
    store.add_draft(first.id, "browser", author="Reviewer", text="Unattributed draft", anchor=anchor)
    store.edit_draft(first.id, "browser", known.id, "Edited on first version")
    second = put(store, drive, b"published on v2", first.id)
    named, legacy = publish(store, second, "a")
    for n in (named.n, legacy.n):
        store.add_draft(first.id, "browser", author="Reviewer", text="Another reply on v2", anchor=None,
                        kind="reply", of_n=n)
    publish(store, second, "b")  # same revision: count it once
    skipped = put(store, drive, b"unreviewed third", first.id)
    fourth = put(store, drive, b"reviewed fourth", first.id)
    store.add_draft(first.id, "browser", author="Reviewer", text="Reply on v4", anchor=None,
                    kind="reply", of_n=named.n)
    publish(store, fourth, "c")
    fifth = put(store, drive, b"closing fifth", first.id)
    publish(store, fifth, "d", closing=True)  # aggregation is not a touch
    assert history(store, first, file_id).marks == {}
    assert history(store, second, file_id).marks == {named.n: PinHistory(1, 1)}
    assert history(store, skipped, file_id).marks == {named.n: PinHistory(1, 1)}
    assert history(store, fourth, file_id).marks == {named.n: PinHistory(1, 2)}
    assert history(store, fifth, file_id).marks == {named.n: PinHistory(1, 2)}
    with store._conn() as db:
        assert db.execute("SELECT version_id FROM comment_pin_origins").fetchall() == [(first.version_id,)]
        assert db.execute("SELECT COUNT(*) FROM draft_pin_origins").fetchone() == (0,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_history_excludes_unknown_boundaries_deleted_and_currently_resolved_threads(history_store):
    store, drive, project, _, _ = history_store
    item = put(store, drive, b"version", project=project)
    file_id = store.get_drive(item.id)[1].file_id
    for text in ("Keep me", "Deleted", "Resolved", "Missing boundary", "Truncated replies"):
        store.add_draft(item.id, "browser", author="Reviewer", text=text, anchor=None)
    kept, deleted, resolved, missing, truncated = publish(store, item, "a")
    store.agent_reply(item.id, truncated.n, "Will be missing after restore", "done", owner="alice")
    store.add_draft(item.id, "peer", author="Peer", text="", kind="approve",
                    of_n=truncated.n, anchor=None)
    publish(store, item, "b", key="peer", text="Another retained thread")
    publish(store, item, "c", text="Pre-capture legacy")
    store.delete_comment(item.id, deleted.n, owner="alice")
    store.resolve_comment(item.id, resolved.n, True, owner="alice")
    with store._conn(write=True) as db:
        (raw,) = db.execute("SELECT evidence FROM review_submissions WHERE request_id=?",
                            ("a" * 22,)).fetchone()
        evidence = json.loads(raw)
        del evidence[str(missing.n)]
        # Fail closed rather than interpreting a malformed count as LIMIT -1.
        evidence[str(truncated.n)][0] = -1
        db.execute("UPDATE review_submissions SET evidence=? WHERE request_id=?",
                   (json.dumps(evidence), "a" * 22))
        db.execute("UPDATE review_submissions SET evidence=NULL WHERE request_id=?", ("c" * 22,))
        db.execute("DELETE FROM replies WHERE artifact_id=? AND n=?", (item.id, truncated.n))
    first_round, second_round = history(store, item, file_id).captured_rounds
    assert [t.n for t in first_round.threads] == [kept.n]
    assert [t.text for t in second_round.threads] == ["Another retained thread"]


def test_history_rechecks_both_artifact_and_authorized_current_file(history_store):
    store, drive, project, _, _ = history_store
    first = put(store, drive, b"first", project=project)
    file_id = store.get_drive(first.id)[1].file_id
    second = put(store, drive, b"second", first.id)
    other = put(store, drive, b"other", project=project)
    other_file = store.get_drive(other.id)[1].file_id
    publish(store, first, "a", text="Visible capture")
    publish(store, other, "b", text="Other artifact")
    foreign_version = "x" * 22
    with store._conn(write=True) as db:
        db.execute("INSERT INTO drive_versions (version_id,artifact_id,file_id,revision_id,name,kind,size) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (foreign_version, first.id, other_file, "1", first.name, first.kind, first.size))
    found = history(store, first, file_id)
    assert [v.version_id for v in found.versions] == [second.version_id, first.version_id]
    assert history(store, first, other_file) is None
    for invalid in (other.version_id, foreign_version, "unknown"):
        assert read_version_history(store, first.id, authorized_file_id=file_id,
                                    selected_version_id=invalid) is None
    # The file checked by the caller no longer matches the live reference.
    with store._conn(write=True) as db:
        db.execute("UPDATE drive_refs SET file_id=?, revision_id='1' WHERE artifact_id=?",
                   (other_file, first.id))
    assert history(store, first, file_id) is None
    found = read_version_history(store, first.id, authorized_file_id=other_file,
                                 selected_version_id=foreign_version)
    assert [v.version_id for v in found.versions] == [foreign_version]
    assert found.captured_rounds == ()


@pytest.mark.parametrize("hidden_scope", ["file", "project", "deleted", "expired"])
def test_history_requires_a_visible_live_artifact(history_store, hidden_scope):
    store, drive, project, account, now = history_store
    item = put(store, drive, b"version", project=None if hidden_scope == "expired" else project)
    file_id = store.get_drive(item.id)[1].file_id
    if hidden_scope != "expired":
        publish(store, item, "a", text="Must disappear from history")
    assert history(store, item, file_id) is not None
    if hidden_scope == "expired":
        now[0] = item.expires_at
    elif hidden_scope == "deleted":
        with store._conn(write=True) as db:
            db.execute("DELETE FROM drive_refs WHERE artifact_id=?", (item.id,))
            db.execute("DELETE FROM artifacts WHERE id=?", (item.id,))
    else:
        # Drive retention prevents the disk-only trash API from creating
        # these rows. Use local rows to exercise both visibility predicates.
        fields = (item.id, None) if hidden_scope == "file" else (None, project)
        with store._conn(write=True) as db:
            db.execute("INSERT INTO account_deletions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("hidden", account, *fields, "Reviews", 1, now[0], now[0] + 60))
    assert history(store, item, file_id) is None


def test_history_is_read_only_and_does_not_guess_latest_when_head_has_no_snapshot(
    history_store, monkeypatch,
):
    store, drive, project, _, _ = history_store
    item = put(store, drive, b"recorded", project=project)
    file_id = store.get_drive(item.id)[1].file_id
    publish(store, item, "a", text="Captured comment")
    with store._conn(write=True) as db:
        db.execute("UPDATE drive_refs SET revision_id='unrecorded' WHERE artifact_id=?", (item.id,))
    connect = store._conn

    @contextmanager
    def query_only():
        with connect() as db:
            db.execute("PRAGMA query_only=ON")
            yield db

    monkeypatch.setattr(store, "_conn", query_only)
    found = history(store, item, file_id)
    assert found.selected_version_id == item.version_id and found.latest_version_id is None
    assert found.captured_rounds[0].threads[0].text == "Captured comment"
