"""Artifacts on disk, metadata and agent key hashes in SQLite.

Every call opens its own connection, so the store is safe to use from the
thread pool without a lock; SQLite serialises the writes.

For async callers: short indexed reads (a key, an artifact, an invite) may run
on the event loop; writes, aggregates and anything touching files go to the
thread pool, since a write may wait for another one's lock.
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import BinaryIO

from . import accounts, kinds, trash
from .archive import Archive
from .credentials import NAME_RE as NAME_RE
from .credentials import hash_key as hash_key
from .credentials import new_key as _new_key
from .drive_erase import EraseBlocked, in_drive
from .drive_layout import ROOTS_SCHEMA as DRIVE_ROOTS_SCHEMA
from .drive_layout import SCHEMA as DRIVE_LAYOUT_SCHEMA
from .drive_layout import DriveLayout, display_name, project_scope, require_own_root, require_settled
from .drive_storage import DriveAccessError, DriveCapacityError, DriveError, DriveRevision, DriveStorage
from .review_finish_queue import SCHEMA as REVIEW_FINISH_SCHEMA
from .review_finish_queue import UNDO_SECONDS, draft_digest
from .review_submissions import (
    SCHEMA as REVIEW_SUBMISSIONS_SCHEMA,
)
from .review_submissions import (
    ReviewSubmission,
    SubmissionConflict,
    SubmissionUnavailable,
    browser_state,
    review_close_for_owner,
)
from .storage import DiskStorage

log = logging.getLogger(__name__)

ID_RE = r"[A-Za-z0-9_-]{22}"
TOKEN_RE = r"[A-Za-z0-9_-]{43}"  # noqa: S105 (a pattern, not a secret)

# The schema at version 1, the first numbered one. Frozen: databases stamped 1
# have exactly this, so a later change is a new migration, never an edit here.
_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS agents (
    name TEXT PRIMARY KEY,
    key_hash TEXT NOT NULL UNIQUE,
    admin INTEGER NOT NULL DEFAULT 0,
    quota_bytes INTEGER,  -- NULL: the common quota
    last_upload_at REAL
);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL REFERENCES agents(name) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    comment_seq INTEGER NOT NULL DEFAULT 0,  -- the last comment number handed out
    replaced_at REAL
);
CREATE INDEX IF NOT EXISTS artifacts_owner ON artifacts(owner);
CREATE INDEX IF NOT EXISTS artifacts_expires ON artifacts(expires_at);
CREATE TABLE IF NOT EXISTS invites (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    created_by TEXT NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS comments (
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    n INTEGER NOT NULL,
    author TEXT NOT NULL,
    text TEXT NOT NULL,
    anchor TEXT,  -- JSON; NULL: about the whole file
    author_key_hash TEXT NOT NULL,  -- SHA-256 of the viewer's author key
    created_at REAL NOT NULL,  -- published
    written_at REAL,  -- its draft made; NULL: as created_at
    read_at REAL,
    resolved_at REAL,
    for_agent INTEGER NOT NULL DEFAULT 0,  -- the review was sent to the agent
    approved_by TEXT,  -- the name of the person who approved it last
    rejected_by TEXT,  -- the name of the person who rejected it last
    agent TEXT,  -- NULL or one of AGENT_STATES
    PRIMARY KEY (artifact_id, n)
);
CREATE TABLE IF NOT EXISTS replies (
    artifact_id TEXT NOT NULL,
    n INTEGER NOT NULL,
    author TEXT NOT NULL,
    text TEXT NOT NULL,
    author_key_hash TEXT,  -- NULL: written by the owner agent
    created_at REAL NOT NULL,
    by_agent INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (artifact_id, n) REFERENCES comments(artifact_id, n) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS replies_comment ON replies(artifact_id, n);
CREATE TABLE IF NOT EXISTS drafts (
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    author_key_hash TEXT NOT NULL,
    author TEXT NOT NULL,
    text TEXT NOT NULL,
    anchor TEXT,  -- JSON; NULL: about the whole file
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'comment',  -- one of DRAFT_KINDS
    of_n INTEGER,  -- the comment a reply or a decision is about
    PRIMARY KEY (artifact_id, id)
);
CREATE INDEX IF NOT EXISTS drafts_updated ON drafts(updated_at);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
"""

# Columns renamed before version 1, old name to new.
_RENAMED_BEFORE_V1 = {
    "comments": {"edit_token_hash": "author_key_hash"},
}


def _statements(script: str) -> list[str]:
    """The statements of ``script``, to run one by one inside a transaction
    (executescript would commit it first)."""
    statements, part = [], ""
    for line in script.splitlines(keepends=True):
        part += line
        if sqlite3.complete_statement(part):
            statements.append(part)
            part = ""
    return statements


def _shape(db: sqlite3.Connection) -> tuple[dict[str, dict[str, tuple]], set[str]]:
    """Each table's columns, name to (type, not null, default, primary key);
    and the names of the indexes."""
    master = db.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")
    tables, indexes = {}, set()
    for kind, name in master.fetchall():
        if kind == "table":
            tables[name] = {r[1]: r[2:] for r in db.execute(f"PRAGMA table_info({name})")}
        elif kind == "index":
            indexes.add(name)
    return tables, indexes


def _v1_shape() -> tuple[dict[str, dict[str, tuple]], set[str]]:
    mem = sqlite3.connect(":memory:")
    try:
        mem.executescript(_SCHEMA_V1)
        return _shape(mem)
    finally:
        mem.close()


def _is_v1(db: sqlite3.Connection) -> bool:
    """Whether a database without a version was made by the code before
    numbered versions, after its last change: it has every table, column and
    index of version 1, so _migrate_to_v1 would add nothing. Columns no longer
    used may remain."""
    want_tables, want_indexes = _v1_shape()
    have_tables, have_indexes = _shape(db)
    return want_indexes <= have_indexes and all(
        set(columns) <= set(have_tables.get(table, ())) for table, columns in want_tables.items()
    )


def _migrate_to_v1(db: sqlite3.Connection) -> None:
    """Any shape made before numbered versions, empty included, to version 1:
    what every start did until then."""
    for table, renamed in _RENAMED_BEFORE_V1.items():
        have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        for old, new in renamed.items():
            if old in have and new not in have:
                db.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
    for statement in _statements(_SCHEMA_V1):
        db.execute(statement)
    # Tables made before some of their columns get the missing ones.
    added = set()
    for table, columns in _v1_shape()[0].items():
        have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        for column, (type_, not_null, default, _) in columns.items():
            if column not in have:
                decl = type_ + " NOT NULL" * not_null
                decl += f" DEFAULT {default}" if default is not None else ""
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
                added.add((table, column))
    if ("comments", "agent") in added:
        # Sent to the agent before its state was kept: still its work.
        db.execute("UPDATE comments SET agent = 'waiting' WHERE for_agent = 1 AND resolved_at IS NULL")
    _repair_comment_seq(db)


def _migrate_to_v2(db: sqlite3.Connection) -> None:
    """Comments lose for_agent and read_at: ``agent`` already says which are
    the agent's work, and nothing used when the owner had read a comment.
    DROP COLUMN needs SQLite 3.35; python:3.13-slim (Debian 13) has 3.46."""
    for column in ("for_agent", "read_at"):
        db.execute(f"ALTER TABLE comments DROP COLUMN {column}")


def _migrate_to_v3(db: sqlite3.Connection) -> None:
    """Artifacts get a title, what pages show; until now that was the name."""
    db.execute("ALTER TABLE artifacts ADD COLUMN title TEXT")
    db.execute("UPDATE artifacts SET title = name")


def _migrate_to_v4(db: sqlite3.Connection) -> None:
    """Projects. A file in one never expires, so expires_at becomes nullable;
    SQLite cannot alter a column's NOT NULL, so the artifacts table is built
    anew and the rows copied. Foreign keys are off while migrating (see
    Store.__init__): dropping the old table must not take its comments along."""
    db.execute(
        "CREATE TABLE projects (id TEXT PRIMARY KEY, "
        "owner TEXT NOT NULL REFERENCES agents(name) ON DELETE CASCADE, "
        "title TEXT NOT NULL, created_at REAL NOT NULL)"
    )
    db.execute("CREATE INDEX projects_owner ON projects(owner)")
    db.execute("""
        CREATE TABLE artifacts_new (
            id TEXT PRIMARY KEY,
            owner TEXT NOT NULL REFERENCES agents(name) ON DELETE CASCADE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            size INTEGER NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL,  -- NULL: in a project, kept until deleted
            comment_seq INTEGER NOT NULL DEFAULT 0,  -- the last comment number handed out
            replaced_at REAL,
            title TEXT,
            project TEXT REFERENCES projects(id) ON DELETE CASCADE,
            section TEXT,
            added_at REAL  -- when it joined its project, for the project's order
        )""")
    columns = "id, owner, name, kind, size, created_at, expires_at, comment_seq, replaced_at, title"
    db.execute(f"INSERT INTO artifacts_new ({columns}) SELECT {columns} FROM artifacts")  # noqa: S608
    db.execute("DROP TABLE artifacts")
    db.execute("ALTER TABLE artifacts_new RENAME TO artifacts")
    db.execute("CREATE INDEX artifacts_owner ON artifacts(owner)")
    db.execute("CREATE INDEX artifacts_expires ON artifacts(expires_at)")
    db.execute("CREATE INDEX artifacts_project ON artifacts(project)")


def _migrate_to_v5(db: sqlite3.Connection) -> None:
    """A key's drafts about one comment, found by an index: the project
    page's counters look them up for every open comment of every file."""
    db.execute("CREATE INDEX drafts_key ON drafts(artifact_id, author_key_hash, of_n)")


def _migrate_to_v6(db: sqlite3.Connection) -> None:
    db.execute("ALTER TABLE comments ADD COLUMN by_agent INTEGER NOT NULL DEFAULT 0")


def _migrate_to_v7(db: sqlite3.Connection) -> None:
    # Add ownership and browser credentials alongside the existing agent rows.
    # Do not assign any of the existing agents to an account here.
    for statement in _statements(accounts.SCHEMA):
        db.execute(statement)
    db.execute("INSERT INTO account_pair_salt VALUES (1, ?)", (secrets.token_bytes(16),))


def _migrate_to_v8(db: sqlite3.Connection) -> None:
    for statement in _statements(trash.SCHEMA):
        db.execute(statement)


def _migrate_to_v9(db: sqlite3.Connection) -> None:
    """A committed Drive revision belongs to exactly one artifact."""
    db.execute(
        "CREATE TABLE drive_refs (artifact_id TEXT PRIMARY KEY "
        "REFERENCES artifacts(id) ON DELETE RESTRICT, "
        "file_id TEXT NOT NULL, revision_id TEXT NOT NULL)"
    )


def _migrate_to_v10(db: sqlite3.Connection) -> None:
    """Keep unresolved remote writes independently of artifact lifetime."""
    db.execute(
        "CREATE TABLE drive_attempts (operation_id TEXT PRIMARY KEY, "
        "artifact_id TEXT NOT NULL, file_id TEXT NOT NULL UNIQUE, "
        "previous_revision TEXT, returned_revision TEXT, created_at REAL NOT NULL)"
    )


def _migrate_to_v11(db: sqlite3.Connection) -> None:
    """Snapshot every published Drive revision; backfill the current ones."""
    db.execute(
        "CREATE TABLE drive_versions (version_id TEXT PRIMARY KEY, "
        "artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE, "
        "file_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
        "name TEXT NOT NULL, kind TEXT NOT NULL, size INTEGER NOT NULL)"
    )
    db.execute("CREATE INDEX drive_versions_artifact ON drive_versions(artifact_id)")
    rows = db.execute(
        "SELECT a.id, d.file_id, d.revision_id, a.name, a.kind, a.size "
        "FROM artifacts a JOIN drive_refs d ON d.artifact_id = a.id"
    ).fetchall()
    db.executemany(
        "INSERT INTO drive_versions VALUES (?, ?, ?, ?, ?, ?, ?)", [(secrets.token_urlsafe(16), *row) for row in rows]
    )


def _migrate_to_v12(db: sqlite3.Connection) -> None:
    for statement in DRIVE_LAYOUT_SCHEMA:
        db.execute(statement)


def _migrate_to_v13(db: sqlite3.Connection) -> None:
    from .review_reports import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v14(db: sqlite3.Connection) -> None:
    from .drive_destination import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v15(db: sqlite3.Connection) -> None:
    from .drive_rename import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v16(db: sqlite3.Connection) -> None:
    from .drive_project_rename import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v17(db: sqlite3.Connection) -> None:
    for statement in _statements(REVIEW_SUBMISSIONS_SCHEMA):
        db.execute(statement)


def _migrate_to_v18(db: sqlite3.Connection) -> None:
    db.execute("ALTER TABLE review_submissions ADD COLUMN evidence TEXT")


def _migrate_to_v19(db: sqlite3.Connection) -> None:
    from .drive_moves import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v20(db: sqlite3.Connection) -> None:
    from .pin_history import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v21(db: sqlite3.Connection) -> None:
    db.execute("ALTER TABLE artifacts ADD COLUMN revision TEXT")
    db.execute("UPDATE artifacts SET revision = lower(hex(randomblob(16)))")
    # Keep issuing revisions if an older server writes after a rollback.
    for event, operation in (("insert", "INSERT"), ("replace", "UPDATE OF replaced_at")):
        db.execute(
            f"CREATE TRIGGER artifact_revision_{event} AFTER {operation} ON artifacts "  # noqa: S608 (constant SQL; values are parameters)
            "BEGIN UPDATE artifacts SET revision = lower(hex(randomblob(16))) WHERE id = NEW.id; END"
        )


def _migrate_to_v22(db: sqlite3.Connection) -> None:
    for statement in _statements(REVIEW_FINISH_SCHEMA):
        db.execute(statement)
    db.execute("ALTER TABLE review_submissions ADD COLUMN reopened_after INTEGER")
    db.execute("DROP INDEX review_submissions_one_close")
    db.execute(
        "CREATE UNIQUE INDEX review_submissions_one_close ON review_submissions(artifact_id) "
        "WHERE closing=1 AND reopened_after IS NULL"
    )
    db.execute("DROP INDEX one_review_closure")
    db.execute(
        "CREATE UNIQUE INDEX one_review_closure ON review_operations(artifact_id) "
        "WHERE kind='close' AND substr(operation_key,1,8)<>'browser-'"
    )


def _migrate_to_v23(db: sqlite3.Connection) -> None:
    db.execute("ALTER TABLE drafts ADD COLUMN accept_replies INTEGER")


def _migrate_to_v24(db: sqlite3.Connection) -> None:
    db.execute("ALTER TABLE drive_versions ADD COLUMN saved_at REAL")


def _migrate_to_v25(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE upload_keys (agent TEXT NOT NULL, key_hash TEXT NOT NULL, fingerprint TEXT NOT NULL, "
        "artifact_id TEXT, created_at REAL NOT NULL, PRIMARY KEY (agent, key_hash))"
    )


def _migrate_to_v26(db: sqlite3.Connection) -> None:
    for statement in _statements(accounts.ACCOUNT_KEYS_SCHEMA):
        db.execute(statement)


def _migrate_to_v27(db: sqlite3.Connection) -> None:
    db.execute("ALTER TABLE artifacts ADD COLUMN sort_order INTEGER")
    db.execute(
        "CREATE TABLE project_section_order (project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE, "
        "section TEXT NOT NULL, position INTEGER NOT NULL, PRIMARY KEY (project, section))"
    )


def _repair_comment_seq(db: sqlite3.Connection) -> None:
    """A counter behind its comments (added to a database that had comments,
    or comments written by an older version after a rollback) would hand out
    their numbers again. Cheap, and a no-op when nothing is behind."""
    last = "(SELECT MAX(n) FROM comments WHERE artifact_id = artifacts.id)"
    db.execute(
        f"UPDATE artifacts SET comment_seq = {last} "  # noqa: S608 (a constant)
        f"WHERE comment_seq < COALESCE({last}, 0)"
    )


def _drop_drive_lifetimes(db: sqlite3.Connection) -> None:
    """Files in Google Drive have no lifetime; 0.12.2 and older gave them one,
    also after a rollback. Those whose lifetime has ended stay gone."""
    db.execute(
        "UPDATE artifacts SET expires_at = NULL WHERE expires_at > ? AND id IN (SELECT artifact_id FROM drive_refs)",
        (time.time(),),
    )


def _migrate_to_v28(db: sqlite3.Connection) -> None:
    from .drive_erase import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v29(db: sqlite3.Connection) -> None:
    """More than one root in Drive. Foreign keys are off while migrating, so the
    files' names keep pointing at the folders by ID."""
    for statement in _statements(DRIVE_ROOTS_SCHEMA):
        db.execute(statement)


def _migrate_to_v30(db: sqlite3.Connection) -> None:
    from .own_folder import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v31(db: sqlite3.Connection) -> None:
    from .drive_project_moves import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


def _migrate_to_v32(db: sqlite3.Connection) -> None:
    from .archive import SCHEMA

    for statement in _statements(SCHEMA):
        db.execute(statement)


# _MIGRATIONS[i] takes a database from version i (PRAGMA user_version) to
# i + 1. Append only: each runs once, in one transaction with its version bump,
# so a start cut short leaves a version the next start goes on from.
_MIGRATIONS: tuple[Callable[[sqlite3.Connection], None], ...] = (
    _migrate_to_v1,
    _migrate_to_v2,
    _migrate_to_v3,
    _migrate_to_v4,
    _migrate_to_v5,
    _migrate_to_v6,
    _migrate_to_v7,
    _migrate_to_v8,
    _migrate_to_v9,
    _migrate_to_v10,
    _migrate_to_v11,
    _migrate_to_v12,
    _migrate_to_v13,
    _migrate_to_v14,
    _migrate_to_v15,
    _migrate_to_v16,
    _migrate_to_v17,
    _migrate_to_v18,
    _migrate_to_v19,
    _migrate_to_v20,
    _migrate_to_v21,
    _migrate_to_v22,
    _migrate_to_v23,
    _migrate_to_v24,
    _migrate_to_v25,
    _migrate_to_v26,
    _migrate_to_v27,
    _migrate_to_v28,
    _migrate_to_v29,
    _migrate_to_v30,
    _migrate_to_v31,
    _migrate_to_v32,
)


def _migrate(db: sqlite3.Connection) -> None:
    """Run the migrations ``db`` has not had; it is in autocommit mode."""
    while True:
        db.execute("BEGIN IMMEDIATE")  # one start at a time decides
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version >= len(_MIGRATIONS):
                # Up to date, or made by a newer version: left as it is, said
                # in the log, since older code may not understand it.
                if version > len(_MIGRATIONS):
                    log.warning(
                        "the database is at version %d, newer than this code (%d)",
                        version,
                        len(_MIGRATIONS),
                    )
                else:
                    _repair_comment_seq(db)
                    if version >= 9:  # the version that brought drive_refs
                        _drop_drive_lifetimes(db)
                db.execute("COMMIT")
                return
            # Already at version 1 without the number: only stamped, so its
            # fixes do not run on today's data again.
            if not (version == 0 and _is_v1(db)):
                _MIGRATIONS[version](db)
            db.execute(f"PRAGMA user_version = {version + 1}")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


SETTINGS = ("user_quota_bytes", "max_total_bytes", "ttl_seconds")


@dataclass(frozen=True)
class Artifact:
    id: str
    owner: str
    name: str
    kind: str
    size: int
    created_at: float
    expires_at: float | None  # None: in a project or in Google Drive, kept until deleted
    comments: int = 0
    open_comments: int = 0
    updated_at: float = 0.0  # the last upload: replaced, else created
    title: str = ""
    project: str | None = None
    section: str | None = None
    revision: str = field(default="", compare=False)
    order: int | None = None
    archived_at: float | None = None  # its own, or its project's
    version_id: str | None = field(default=None, compare=False)


# An artifact row with its comment counts, for Artifact(*row).
_ARTIFACT_SQL = (
    "SELECT a.id, a.owner, a.name, a.kind, a.size, a.created_at, a.expires_at, "
    "(SELECT COUNT(*) FROM comments c WHERE c.artifact_id = a.id), "
    "(SELECT COUNT(*) FROM comments c WHERE c.artifact_id = a.id AND c.resolved_at IS NULL), "
    "COALESCE(a.replaced_at, a.created_at), "
    # Rows written by older code after a rollback have no title.
    "COALESCE(a.title, a.name), a.project, a.section, a.revision, a.sort_order, "
    "COALESCE(a.archived_at, (SELECT p.archived_at FROM projects p WHERE p.id = a.project)) "
    "FROM visible_artifacts a"
)

MAX_COMMENTS = 200
MAX_DRAFTS_PER_KEY = 50  # one author key's drafts on one file
MAX_DRAFTS = 200  # all drafts on one file
UPLOAD_KEY_SECONDS = 24 * 3600  # an Idempotency-Key is remembered this long
DRAFT_TTL_SECONDS = 7 * 24 * 3600  # a draft not changed for this long is deleted
# More files missing at one purge than this is taken for a missing folder.
LOST_AT_ONCE = 5
MAX_REPLIES = 100  # replies in one comment's chat
MAX_FILE_REPLIES = 1000  # replies in all the chats of one file

# What the owner agent is doing about a comment; NULL: nothing asked of it.
# waiting: sent to it; working: taken; done, wrote, asked: answered.
AGENT_STATES = ("waiting", "working", "done", "wrote", "asked")
ANSWERED = ("done", "wrote", "asked")  # the states a person can accept
# A comment or a reply carries text; a decision (approve, reject, accept)
# carries only the comment it is about.
DRAFT_KINDS = ("comment", "reply", "approve", "reject", "accept")
DECISIONS = ("approve", "reject", "accept")


@dataclass(frozen=True)
class Reply:
    author: str
    text: str
    created_at: float
    mine: bool
    by_agent: bool


@dataclass(frozen=True)
class Comment:
    n: int
    author: str
    text: str
    anchor: str | None  # JSON
    created_at: float
    resolved_at: float | None
    before_replace: bool
    mine: bool
    approved_by: str | None = None
    rejected_by: str | None = None
    agent: str | None = None  # one of AGENT_STATES
    replies: tuple[Reply, ...] = ()
    by_agent: bool = False


# :key is the author key hash asking, or NULL: then no comment is its own.
_COMMENT_SQL = (
    "SELECT c.n, c.author, c.text, c.anchor, c.created_at, c.resolved_at, "
    "a.replaced_at IS NOT NULL AND COALESCE(c.written_at, c.created_at) < a.replaced_at, "
    "COALESCE(c.author_key_hash = :key, 0), "
    "c.approved_by, c.rejected_by, c.agent, c.by_agent "
    "FROM comments c JOIN visible_artifacts a ON a.id = c.artifact_id "
    "WHERE c.artifact_id = :id AND (a.expires_at IS NULL OR a.expires_at > :now)"
)

# The replies on the artifact :id, oldest first, each marked as :key's or not.
_REPLY_SQL = (
    "SELECT n, author, text, created_at, COALESCE(author_key_hash = :key, 0), by_agent "
    "FROM replies WHERE artifact_id = :id ORDER BY created_at, rowid"
)


@dataclass(frozen=True)
class Draft:
    id: str
    author: str
    text: str
    anchor: str | None  # JSON
    created_at: float
    updated_at: float
    kind: str = "comment"  # one of DRAFT_KINDS
    of_n: int | None = None  # the comment a reply or a decision is about
    pin_version: str | None = None
    accept_replies: int | None = None


# Replies are append-only for a living thread. A count identifies the reply
# prefix that the person saw. Older drafts retain their creation-time boundary.
_ACCEPT_REPLIES = (
    "CASE WHEN d.kind='accept' THEN COALESCE(d.accept_replies,(SELECT COUNT(*) FROM replies r "
    "WHERE r.artifact_id=d.artifact_id AND r.n=d.of_n AND r.by_agent=1 "
    "AND r.created_at<=d.created_at)) END"
)

# One author key's live drafts on a live artifact.
_DRAFT_SQL = (
    "SELECT d.id, d.author, d.text, d.anchor, d.created_at, d.updated_at, d.kind, d.of_n, "  # noqa: S608 (constant SQL; values are parameters)
    f"p.version_id, {_ACCEPT_REPLIES} "
    "FROM drafts d JOIN visible_artifacts a ON a.id = d.artifact_id "
    "LEFT JOIN draft_pin_origins p ON p.artifact_id=d.artifact_id AND p.draft_id=d.id "
    "WHERE d.artifact_id = :id AND d.author_key_hash = :key "
    "AND (a.expires_at IS NULL OR a.expires_at > :now) AND d.updated_at > :stale"
)


# The draft :draft of the author key :key, live on a live artifact.
_OWN_DRAFT = (
    "artifact_id = :id AND id = :draft AND author_key_hash = :key AND updated_at > :stale "
    "AND EXISTS (SELECT 1 FROM visible_artifacts WHERE id = :id "
    "AND (expires_at IS NULL OR expires_at > :now))"
)


class TooManyComments(Exception):
    pass


class TooManyDrafts(Exception):
    pass


class NothingToPublish(Exception):
    pass


class TooManyReplies(Exception):
    pass


class NoSuchComment(Exception):
    """A reply or a decision about a comment that is not open on the file."""


class DraftReviewChanged(Exception):
    """The agent answered again before the draft acceptance was published."""


class DraftRefused(Exception):
    """A decision the author key may not make on that comment now."""


class StorageFull(Exception):
    pass


class RevisionConflict(Exception):
    """The caller is editing an older published revision."""


class DriveConflict(Exception):
    """The published revision changed while a Drive write was in flight."""


@dataclass(frozen=True)
class DriveAttempt:
    operation_id: str
    artifact_id: str
    file_id: str
    previous_revision: str | None
    returned_revision: str | None
    created_at: float


@dataclass(frozen=True)
class DriveAttemptObservation:
    attempt: DriveAttempt
    status: str  # observed, unconfirmed, or unavailable
    current_head: str | None = None  # not necessarily the attempted revision


class DriveRetentionBlocked(sqlite3.IntegrityError):
    """Nobody whose Google account could delete the file in Drive was named."""


class DriveArtifactError(Exception):
    """A Drive artifact cannot be replaced through the disk path."""


class _DrivePreflightMissing(Exception):
    """A previously live Drive artifact is no longer owned or live."""


class NoSuchItem(Exception):
    """A file or project that is missing or another account's."""


class NoSuchProject(Exception):
    """A project field naming no project of the owner's."""


class SectionWithoutProject(Exception):
    pass


class TooMany(Exception):
    """Over one of the fixed limits on projects, their files or sections."""


MAX_PROJECTS = 100  # per agent
MAX_PROJECT_FILES = 500
MAX_SECTIONS = 50  # per project


@dataclass(frozen=True)
class Project:
    id: str
    owner: str
    title: str
    created_at: float
    files: int  # without those archived one by one
    used_bytes: int
    archived_files: int = 0
    archived_at: float | None = None


_PROJECT_SQL = (
    "SELECT p.id, p.owner, p.title, p.created_at, COUNT(a.id) FILTER (WHERE a.archived_at IS NULL), "
    "COALESCE(SUM(a.size) FILTER (WHERE a.archived_at IS NULL), 0), "
    "COUNT(a.id) FILTER (WHERE a.archived_at IS NOT NULL), p.archived_at "
    "FROM visible_projects p LEFT JOIN visible_artifacts a ON a.project = p.id"
)


class NameTaken(Exception):
    pass


@dataclass(frozen=True)
class Invite:
    id: str
    name: str
    created_by: str
    expires_at: float


class QuotaExceeded(Exception):
    """The owner's own files plus the new one would pass their quota."""

    def __init__(self, used: int, quota: int) -> None:
        super().__init__(f"{used} of {quota} bytes used")
        self.used = used
        self.quota = quota


@dataclass(frozen=True)
class AgentInfo:
    name: str
    admin: bool
    quota_bytes: int | None  # its own quota, None for the common one
    last_upload_at: float | None
    used_bytes: int
    files: int


class Store:
    def __init__(
        self,
        data_dir: Path,
        *,
        max_total_bytes: int,
        user_quota_bytes: int | None = None,
        ttl_seconds: int = 48 * 3600,
        clock: Callable[[], float] = time.time,
        storage: DiskStorage | None = None,
    ) -> None:
        self.clock = clock  # the time now, in seconds; tests move it
        self.storage = storage if storage is not None else DiskStorage(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        # Starting values; an admin can override them, see set_settings().
        self.defaults = {
            "user_quota_bytes": user_quota_bytes,
            "max_total_bytes": max_total_bytes,
            "ttl_seconds": ttl_seconds,
        }
        self._db = data_dir / "meta.sqlite"
        db = sqlite3.connect(self._db, timeout=10, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode = WAL")
            # Off while migrating, as SQLite says for rebuilding a table: a
            # table dropped and made anew (version 4) must not cascade to the
            # rows that point at it. Every other connection turns them on.
            db.execute("PRAGMA foreign_keys = OFF")
            _migrate(db)
        finally:
            db.close()
        self.accounts = accounts.Accounts(self._conn, self.clock)
        self.trash = trash.Trash(self._conn, self.clock, self.accounts.bound_account, self.storage.delete)
        self.drive_layout = DriveLayout(self._conn)
        self.archive = Archive(
            self._conn,
            lambda: self.clock(),
            lambda db: self.settings(db)["ttl_seconds"],
            DRAFT_TTL_SECONDS,
            MAX_PROJECTS,
        )

    @contextmanager
    def _conn(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        """A connection; with ``write``, inside one transaction that holds the
        write lock from its first statement, so whatever a method checks
        before it writes still holds when it commits."""
        db = sqlite3.connect(self._db, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    # Limits

    def settings(self, db: sqlite3.Connection | None = None) -> dict[str, int | None]:
        if db is None:
            with self._conn() as db:
                return self.settings(db)
        return self.defaults | dict(db.execute("SELECT key, value FROM settings").fetchall())

    def set_settings(self, **values: int) -> None:
        assert set(values) <= set(SETTINGS), values
        with self._conn(write=True) as db:
            db.executemany(
                "INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                values.items(),
            )

    def _quota_for(self, name: str, db: sqlite3.Connection) -> int | None:
        row = db.execute("SELECT quota_bytes FROM agents WHERE name = ?", (name,)).fetchone()
        own = row[0] if row else None
        return own if own is not None else self.settings(db)["user_quota_bytes"]

    # Agents

    def add_agent(self, name: str, *, admin: bool = False) -> str:
        """Create an agent and return its key; only the hash is kept."""
        key = _new_key()
        with self._conn(write=True) as db:
            db.execute(
                "INSERT INTO agents (name, key_hash, admin) VALUES (?, ?, ?)",
                (name, hash_key(key), int(admin)),
            )
        return key

    def set_admin(self, name: str, admin: bool) -> bool:
        with self._conn(write=True) as db:
            sql = "UPDATE agents SET admin = ? WHERE name = ?"
            return db.execute(sql, (int(admin), name)).rowcount > 0

    def set_quota(self, name: str, quota_bytes: int | None) -> bool:
        """Give ``name`` its own quota, or None for the common one."""
        with self._conn(write=True) as db:
            sql = "UPDATE agents SET quota_bytes = ? WHERE name = ?"
            return db.execute(sql, (quota_bytes, name)).rowcount > 0

    def is_admin(self, name: str) -> bool:
        with self._conn() as db:
            row = db.execute("SELECT admin FROM agents WHERE name = ?", (name,)).fetchone()
        return bool(row and row[0])

    def agent_infos(self, name: str | None = None) -> list[AgentInfo]:
        """Every agent with its space in use, or only ``name``. Files in Google
        Drive are counted as files, but take no space here."""
        with self._conn() as db:
            rows = db.execute(
                "SELECT a.name, a.admin, a.quota_bytes, a.last_upload_at, "
                "COALESCE(SUM(f.size) FILTER (WHERE d.artifact_id IS NULL), 0), COUNT(f.id) FROM agents a "
                "LEFT JOIN artifacts f ON f.owner = a.name "
                "AND (f.expires_at IS NULL OR f.expires_at > :now OR EXISTS "
                "(SELECT 1 FROM account_deletions x WHERE x.artifact_id = f.id)) "
                "LEFT JOIN drive_refs d ON d.artifact_id = f.id "
                "WHERE :name IS NULL OR a.name = :name GROUP BY a.name ORDER BY a.name",
                {"now": self.clock(), "name": name},
            ).fetchall()
        return [AgentInfo(r[0], bool(r[1]), *r[2:]) for r in rows]

    def agent_info(self, name: str) -> AgentInfo | None:
        found = self.agent_infos(name)
        return found[0] if found else None

    def new_key(self, name: str) -> str:
        """Give ``name`` a new key; the old one stops working at once."""
        key = _new_key()
        with self._conn(write=True) as db:
            db.execute("UPDATE agents SET key_hash = ? WHERE name = ?", (hash_key(key), name))
        return key

    def remove_agent(self, name: str) -> bool:
        with self._conn(write=True) as db:
            if db.execute(
                "SELECT 1 FROM drive_refs d JOIN artifacts a ON a.id = d.artifact_id WHERE a.owner = ? LIMIT 1", (name,)
            ).fetchone():
                raise DriveRetentionBlocked
            ids = [r[0] for r in db.execute("SELECT id FROM artifacts WHERE owner = ?", (name,))]
            gone = db.execute("DELETE FROM agents WHERE name = ?", (name,)).rowcount > 0
        for artifact_id in ids:
            self.storage.delete(artifact_id)
        return gone

    def agent_for_key(self, key: str) -> str | None:
        # Looked up by hash, so the key itself is never compared byte by byte.
        with self._conn() as db:
            row = db.execute("SELECT name FROM agents WHERE key_hash = ?", (hash_key(key),)).fetchone()
        return row[0] if row else None

    def agent_key_hash(self, name: str) -> str | None:
        with self._conn() as db:
            row = db.execute("SELECT key_hash FROM agents WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    # Invites

    def add_invite(self, name: str, *, by: str, ttl: int) -> tuple[Invite, str]:
        """A one-time invite for a new agent ``name``, and its token; only the
        token's hash is kept. Raises NameTaken if the name is in use."""
        token = secrets.token_urlsafe(32)
        invite = Invite(secrets.token_urlsafe(6), name, by, self.clock() + ttl)
        with self._conn(write=True) as db:
            db.execute("DELETE FROM invites WHERE expires_at <= ?", (self.clock(),))
            if db.execute("SELECT 1 FROM agents WHERE name = ?", (name,)).fetchone():
                raise NameTaken
            try:
                db.execute(
                    "INSERT INTO invites VALUES (?, ?, ?, ?, ?)",
                    (invite.id, hash_key(token), name, by, invite.expires_at),
                )
            except sqlite3.IntegrityError:
                raise NameTaken from None
        return invite, token

    def invites(self) -> list[Invite]:
        with self._conn() as db:
            rows = db.execute(
                "SELECT id, name, created_by, expires_at FROM invites WHERE expires_at > ? ORDER BY expires_at",
                (self.clock(),),
            ).fetchall()
        return [Invite(*r) for r in rows]

    def invite_for_token(self, token: str) -> Invite | None:
        with self._conn() as db:
            row = db.execute(
                "SELECT id, name, created_by, expires_at FROM invites WHERE token_hash = ? AND expires_at > ?",
                (hash_key(token), self.clock()),
            ).fetchone()
        return Invite(*row) if row else None

    def cancel_invite(self, invite_id: str) -> bool:
        with self._conn(write=True) as db:
            return db.execute("DELETE FROM invites WHERE id = ?", (invite_id,)).rowcount > 0

    def claim_invite(self, token: str) -> tuple[str, str] | None:
        """Use up the invite: create its agent and return (name, key). None if
        the token is unknown, used or expired; NameTaken if the name is in use."""
        key = _new_key()
        with self._conn(write=True) as db:
            row = db.execute(
                "DELETE FROM invites WHERE token_hash = ? AND expires_at > ? RETURNING name",
                (hash_key(token), self.clock()),
            ).fetchone()
            if row is None:
                return None
            try:
                db.execute("INSERT INTO agents (name, key_hash) VALUES (?, ?)", (row[0], hash_key(key)))
            except sqlite3.IntegrityError:  # made by hand since; the invite stays
                raise NameTaken from None
        return row[0], key

    # Upload retry keys

    def claim_upload_key(self, agent: str, key_hash: str, fingerprint: str) -> tuple[str, str | None] | None:
        """Take a key for a new upload: None. Otherwise the (fingerprint, artifact id) of the
        earlier claim; the id is None while that upload runs. Rows expire after a day, and
        a claim that never got its artifact (a crash) after five minutes."""
        now = self.clock()
        with self._conn(write=True) as db:
            db.execute(
                "DELETE FROM upload_keys WHERE created_at < ? OR (artifact_id IS NULL AND created_at < ?)",
                (now - UPLOAD_KEY_SECONDS, now - 300),
            )
            row = db.execute(
                "SELECT fingerprint, artifact_id FROM upload_keys WHERE agent = ? AND key_hash = ?", (agent, key_hash)
            ).fetchone()
            if row is None:
                db.execute("INSERT INTO upload_keys VALUES (?, ?, ?, NULL, ?)", (agent, key_hash, fingerprint, now))
            return row

    def finish_upload_key(self, agent: str, key_hash: str, artifact_id: str | None) -> None:
        """Record the artifact the key made; without one, free the key for a retry."""
        with self._conn(write=True) as db:
            if artifact_id is None:
                db.execute("DELETE FROM upload_keys WHERE agent = ? AND key_hash = ?", (agent, key_hash))
            else:
                db.execute(
                    "UPDATE upload_keys SET artifact_id = ? WHERE agent = ? AND key_hash = ?",
                    (artifact_id, agent, key_hash),
                )

    # Artifacts

    def get(self, artifact_id: str, *, owner: str | None = None) -> Artifact | None:
        """A live artifact, optionally only if ``owner`` owns it."""
        with self._conn() as db:
            return self._artifact(db, artifact_id, owner)

    def _artifact(
        self,
        db: sqlite3.Connection,
        artifact_id: str,
        owner: str | None = None,
        *,
        now: float | None = None,
    ) -> Artifact | None:
        row = db.execute(
            f"{_ARTIFACT_SQL} WHERE a.id = :id AND (a.expires_at IS NULL OR a.expires_at > :now) "
            "AND (:owner IS NULL OR a.owner = :owner)",
            {"id": artifact_id, "now": self.clock() if now is None else now, "owner": owner},
        ).fetchone()
        return Artifact(*row) if row else None

    def account_peers(self, agent: str) -> list[str]:
        """``agent`` and every other agent linked to the same account, itself
        first. Only an explicit account link counts, never a name or a
        resemblance; an unlinked agent has no peers."""
        with self._conn() as db:
            rows = db.execute(
                "SELECT agent FROM account_agents WHERE account_id = "
                "(SELECT account_id FROM account_agents WHERE agent = ?) AND agent != ? "
                "ORDER BY agent",
                (agent, agent),
            ).fetchall()
        return [agent] + [r[0] for r in rows]

    def account_owner(self, agent: str, kind: str, item_id: str) -> str:
        """Whose item ``item_id`` is, for ``agent`` acting on it: ``agent``
        itself, or the peer of the same account that owns it (``kind`` is
        "artifact" or "project"). Raises NoSuchItem for an unknown id and for
        another account's, never None: the calls below read ``owner=None`` as
        "no owner check". Routes get it through ``api.item_owner``.
        Agent-API routes pass the result as ``owner`` to every owner-checked
        call on that item; ``agent`` stays the caller (the Drive subject,
        idempotency keys, review requests, which are the caller's own)."""
        sql = {
            "artifact": "SELECT owner FROM visible_artifacts WHERE id = ?",
            "project": "SELECT owner FROM visible_projects WHERE id = ?",
        }[kind]
        with self._conn() as db:
            row = db.execute(sql, (item_id,)).fetchone()
        if row is None or (row[0] != agent and row[0] not in self.account_peers(agent)):
            raise NoSuchItem
        return row[0]

    def list_for_account(self, agent: str, *, archived: bool = False) -> list[Artifact]:
        """The live files of ``agent`` and of its peers, oldest first; with
        ``archived`` those put in the archive one by one instead."""
        found = [a for name in self.account_peers(agent) for a in self.list(name, archived=archived)]
        return sorted(found, key=lambda a: (a.created_at, a.id))

    def list(self, owner: str, *, archived: bool = False) -> list[Artifact]:
        """The files of an archived project are in neither list: it has them."""
        chosen = "a.archived_at IS NOT NULL" if archived else "a.id IN (SELECT id FROM active_artifacts)"
        with self._conn() as db:
            rows = db.execute(
                f"{_ARTIFACT_SQL} WHERE a.owner = ? AND (a.expires_at IS NULL OR a.expires_at > ?) "
                f"AND {chosen} ORDER BY a.created_at",
                (owner, self.clock()),
            ).fetchall()
        return [Artifact(*r) for r in rows]

    def put(
        self,
        src: BinaryIO,
        *,
        owner: str,
        uploaded_by: str | None = None,
        name: str,
        kind: str,
        size: int,
        artifact_id: str | None = None,
        title: str | None = None,
        project: str | None = None,
        section: str | None = None,
        if_revision: str | None = None,
    ) -> Artifact | None:
        """Store a new artifact, or replace ``artifact_id`` if ``owner`` owns
        it. Returns None when there is no such artifact of ``owner``'s.
        Without a ``title`` a new artifact takes its name, a replaced one keeps
        its title; the same for ``project`` and ``section``, which cannot be
        cleared here. ``uploaded_by`` is the agent that sent it, when that is
        not the owner. Raises what _placed raises, storing nothing."""
        new_id = artifact_id or secrets.token_urlsafe(16)
        with self.storage.stage(new_id, src) as staged:
            now = self.clock()
            with self._conn(write=True) as db:
                if (
                    artifact_id is not None
                    and db.execute(
                        "SELECT 1 FROM drive_refs d JOIN visible_artifacts a ON a.id = d.artifact_id "
                        "WHERE a.id = ? AND a.owner = ? "
                        "AND (a.expires_at IS NULL OR a.expires_at > ?)",
                        (new_id, owner, now),
                    ).fetchone()
                ):
                    raise DriveArtifactError("Drive artifact requires Drive replacement")
                if if_revision is not None:
                    current = self._artifact(db, new_id, owner, now=now)
                    if current is None:
                        return None
                    if current.revision != if_revision:
                        raise RevisionConflict
                artifact = self._put_metadata(
                    db,
                    new_id,
                    owner,
                    name,
                    kind,
                    size,
                    title,
                    project,
                    section,
                    replacing=artifact_id is not None,
                    uploaded_by=uploaded_by,
                    now=now,
                    allow_expired=True,
                )
                if artifact is None:
                    return None
                self.storage.publish(staged, new_id)
        return artifact

    def has_pending_drive_move(self, artifact_id: str, *, owner: str) -> bool:
        with self._conn() as db:
            return (
                db.execute(
                    "SELECT 1 FROM drive_moves m JOIN visible_artifacts a ON a.id=m.artifact_id "
                    "WHERE a.id=? AND a.owner=?",
                    (artifact_id, owner),
                ).fetchone()
                is not None
            )

    def has_drive_artifacts(self) -> bool:
        """Drive-backed rows, including expired rows retained by policy."""
        with self._conn() as db:
            return db.execute("SELECT 1 FROM drive_refs LIMIT 1").fetchone() is not None

    def get_with_drive(
        self,
        artifact_id: str,
        *,
        owner: str | None = None,
    ) -> tuple[Artifact, DriveRevision | None] | None:
        """Read artifact metadata and optional committed revision in one statement."""
        with self._conn() as db:
            return self._get_with_drive(db, artifact_id, owner)

    def _get_with_drive(
        self,
        db: sqlite3.Connection,
        artifact_id: str,
        owner: str | None,
    ) -> tuple[Artifact, DriveRevision | None] | None:
        sql = _ARTIFACT_SQL.replace(
            " FROM visible_artifacts a",
            " , d.file_id, d.revision_id FROM visible_artifacts a LEFT JOIN drive_refs d ON d.artifact_id = a.id",
        )
        row = db.execute(
            sql + " WHERE a.id = ? AND (a.expires_at IS NULL OR a.expires_at > ?) AND (? IS NULL OR a.owner = ?)",
            (artifact_id, self.clock(), owner, owner),
        ).fetchone()
        if row is None:
            return None
        return Artifact(*row[:-2]), DriveRevision(*row[-2:]) if row[-2] is not None else None

    def open_owned_content(
        self,
        artifact_id: str,
        *,
        owner: str,
    ) -> tuple[Artifact, DriveRevision | BinaryIO] | None:
        """Pin the disk file descriptor under the same lock as replacement."""
        with self._conn(write=True) as db:
            snapshot = self._get_with_drive(db, artifact_id, owner)
            if snapshot is None:
                return None
            artifact, revision = snapshot
            return artifact, revision if revision is not None else self.storage.open(artifact_id)

    def get_drive(
        self,
        artifact_id: str,
        *,
        owner: str | None = None,
    ) -> tuple[Artifact, DriveRevision] | None:
        """Read the live artifact and its published Drive reference in one snapshot."""
        sql = _ARTIFACT_SQL.replace(
            " FROM visible_artifacts a",
            " , d.file_id, d.revision_id FROM visible_artifacts a JOIN drive_refs d ON d.artifact_id = a.id",
        )
        with self._conn() as db:
            row = db.execute(
                sql + " WHERE a.id = ? AND (a.expires_at IS NULL OR a.expires_at > ?) AND (? IS NULL OR a.owner = ?)",
                (artifact_id, self.clock(), owner, owner),
            ).fetchone()
        return (Artifact(*row[:-2]), DriveRevision(*row[-2:])) if row else None

    def drive_version_position(self, artifact: Artifact, revision: DriveRevision) -> tuple[str, int] | None:
        """Resolve the snapshot already selected by the viewer and its display number."""
        with self._conn() as db:
            row = db.execute(
                "SELECT version_id, number FROM ("
                "SELECT version_id, revision_id, name, kind, size, rowid, "
                "ROW_NUMBER() OVER (ORDER BY rowid) AS number FROM drive_versions "
                "WHERE artifact_id=? AND file_id=?"
                ") WHERE revision_id=? AND name=? AND kind=? AND size=? ORDER BY rowid DESC LIMIT 1",
                (artifact.id, revision.file_id, revision.revision_id, artifact.name, artifact.kind, artifact.size),
            ).fetchone()
        return (row[0], row[1]) if row else None

    def browser_review_state(self, artifact_id: str, subject: str, *, read_only: bool) -> str | None:
        with self._conn() as db:
            return browser_state(db, artifact_id, subject, read_only=read_only)

    def current_drive_version_id(self, artifact_id: str) -> str | None:
        """Version advertised by the discussion poll, without rewriting an open viewer."""
        with self._conn() as db:
            row = db.execute(
                "SELECT v.version_id FROM visible_artifacts a JOIN drive_refs r ON r.artifact_id=a.id "
                "JOIN drive_versions v ON v.artifact_id=a.id AND v.file_id=r.file_id "
                "AND v.revision_id=r.revision_id AND v.name=a.name AND v.kind=a.kind AND v.size=a.size "
                "WHERE a.id=? AND (a.expires_at IS NULL OR a.expires_at>?) ORDER BY v.rowid DESC LIMIT 1",
                (artifact_id, self.clock()),
            ).fetchone()
        return row[0] if row else None

    def get_drive_version(
        self,
        artifact_id: str,
        version_id: str,
    ) -> tuple[Artifact, DriveRevision] | None:
        """Read a published snapshot only while its owning artifact is live."""
        sql = _ARTIFACT_SQL.replace(
            " FROM visible_artifacts a",
            " , v.file_id, v.revision_id, v.name, v.kind, v.size "
            "FROM visible_artifacts a JOIN drive_versions v ON v.artifact_id = a.id",
        )
        with self._conn() as db:
            row = db.execute(
                sql + " WHERE a.id = ? AND v.version_id = ? AND (a.expires_at IS NULL OR a.expires_at > ?)",
                (artifact_id, version_id, self.clock()),
            ).fetchone()
        if row is None:
            return None
        artifact = replace(Artifact(*row[:-5]), name=row[-3], kind=row[-2], size=row[-1])
        return artifact, DriveRevision(row[-5], row[-4])

    def drive_attempts(self) -> list[DriveAttempt]:
        """List unresolved attempts, including those with a known returned revision."""
        with self._conn() as db:
            rows = db.execute(
                "SELECT operation_id, artifact_id, file_id, previous_revision, "
                "returned_revision, created_at FROM drive_attempts "
                "ORDER BY created_at, operation_id"
            ).fetchall()
        return [DriveAttempt(*row) for row in rows]

    def inspect_drive_attempt(
        self,
        drive: DriveStorage,
        attempt: DriveAttempt,
    ) -> DriveAttemptObservation:
        """Observe a marker without publishing, clearing, retrying or deleting anything.

        A marker confirms that the operation's metadata was observed; another
        writer may subsequently change HEAD while leaving the marker in place.
        """
        try:
            matched, head = drive.inspect_operation(attempt.file_id, attempt.operation_id)
        except DriveError:
            return DriveAttemptObservation(attempt, "unavailable")
        return DriveAttemptObservation(attempt, "observed" if matched else "unconfirmed", head)

    def put_drive(
        self,
        drive: DriveStorage,
        src: BinaryIO,
        *,
        owner: str,
        uploaded_by: str | None = None,
        name: str,
        kind: str,
        size: int,
        artifact_id: str | None = None,
        title: str | None = None,
        project: str | None = None,
        section: str | None = None,
        if_revision: str | None = None,
    ) -> Artifact | None:
        """Publish the exact Drive revision after an unlocked remote write.

        Attempts survive ambiguous responses and failed publication. Inspection
        is read-only; it cannot safely publish or clean up an unresolved write.
        """
        new_id = artifact_id or secrets.token_urlsafe(16)
        expected = None
        old_artifact = None
        if artifact_id is not None:
            snapshot = self.get_drive(new_id, owner=owner)
            if snapshot is None:
                return None
            old_artifact, expected = snapshot
            if if_revision is not None and old_artifact.revision != if_revision:
                raise RevisionConflict

        def preflight(db: sqlite3.Connection) -> tuple[str | None, str | None, float | None]:
            now = self.clock()
            if expected is not None:
                row = db.execute(
                    "SELECT d.file_id, d.revision_id, a.revision FROM drive_refs d "
                    "JOIN visible_artifacts a ON a.id = d.artifact_id "
                    "WHERE a.id = ? AND a.owner = ? "
                    "AND (a.expires_at IS NULL OR a.expires_at > ?)",
                    (new_id, owner, now),
                ).fetchone()
                if row is None:
                    raise _DrivePreflightMissing
                if if_revision is not None and row[2] != if_revision:
                    raise RevisionConflict
                if row[:2] != (expected.file_id, expected.revision_id):
                    raise DriveConflict("published Drive revision changed")
                if db.execute(
                    "SELECT 1 FROM drive_renames WHERE artifact_id=? UNION ALL "
                    "SELECT 1 FROM drive_moves WHERE artifact_id=?",
                    (new_id, new_id),
                ).fetchone():
                    raise DriveConflict("Drive rename or move is unresolved")
            elif db.execute("SELECT 1 FROM agents WHERE name = ?", (owner,)).fetchone() is None:
                raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")
            placed = self._validate_put(
                db, new_id, owner, size, project, section, replacing=expected is not None, now=now, in_drive=True
            )
            if placed is None:
                raise _DrivePreflightMissing
            require_settled(db, placed[0])
            if expected is None and placed[0] is not None and drive.project_layout:
                [root] = db.execute("SELECT drive_root FROM projects WHERE id = ?", (placed[0],)).fetchone()
                if root != (drive.folder_id if drive.personal else None):
                    raise DriveConflict("the project has moved to another Drive folder")
            if old_artifact is not None:
                managed = db.execute(
                    "SELECT n.preferred, f.root_id FROM drive_names n "
                    "JOIN drive_folders f ON f.folder_id = n.folder_id WHERE n.artifact_id = ?",
                    (new_id,),
                ).fetchone()
                if managed and managed[1] != drive.folder_id:
                    raise DriveConflict("the file has moved to another Drive folder")
                if managed and (
                    placed[0] != old_artifact.project or display_name(title or old_artifact.title, name) != managed[0]
                ):
                    raise DriveConflict("Drive rename and move are not ready")
            return placed

        def check() -> tuple[str | None, str | None, float | None]:
            with self._conn() as db:
                db.execute("BEGIN")
                return preflight(db)

        reserved = False
        try:
            placement = check()
            kwargs = {}
            provider_name = name
            if expected is None and drive.project_layout:
                scope = project_scope(placement[0])
                folder = self.drive_layout.folder(drive, scope, preflight)
                provider_name = self.drive_layout.reserve_name(new_id, folder, display_name(title or name, name))
                reserved = True
                kwargs["parent"] = (folder, scope)
            file_id = expected.file_id if expected else drive.generate_file_id()
            operation_id = secrets.token_urlsafe(24)

            def claim() -> None:
                with self._conn(write=True) as db:
                    preflight(db)
                    if (
                        reserved
                        and not db.execute("SELECT 1 FROM drive_names WHERE artifact_id = ?", (new_id,)).fetchone()
                    ):
                        raise DriveConflict("the folder was given up while the file was on its way")
                    try:
                        db.execute(
                            "INSERT INTO drive_attempts VALUES (?, ?, ?, ?, NULL, ?)",
                            (operation_id, new_id, file_id, expected.revision_id if expected else None, self.clock()),
                        )
                    except sqlite3.IntegrityError:
                        raise DriveConflict("Drive file has an unresolved write") from None

            try:
                if expected is not None:
                    revision = drive.replace(file_id, src, operation_id=operation_id, before_write=claim)
                else:
                    revision = drive.create(
                        provider_name, src, file_id=file_id, operation_id=operation_id, before_write=claim, **kwargs
                    )
            except (DriveAccessError, DriveCapacityError):
                with self._conn(write=True) as db:  # Google refused, so nothing was written
                    db.execute("DELETE FROM drive_attempts WHERE operation_id = ?", (operation_id,))
                raise
            if revision.file_id != file_id:
                raise DriveArtifactError("Drive write returned a different file ID")
        except _DrivePreflightMissing:
            return None
        finally:
            if reserved:
                self.drive_layout.release_unused_name(new_id)
        # Preserve a known response even when later validation or publication fails.
        with self._conn(write=True) as db:
            updated = db.execute(
                "UPDATE drive_attempts SET returned_revision = ? WHERE operation_id = ?",
                (revision.revision_id, operation_id),
            ).rowcount
            if updated != 1:
                if not db.execute("SELECT 1 FROM artifacts WHERE id = ?", (new_id,)).fetchone() and expected:
                    return None  # deleted while its new version was on the way
                raise RuntimeError("Drive write attempt missing")
        with self._conn(write=True) as db:
            now = self.clock()
            if expected is not None:
                row = db.execute(
                    "SELECT d.file_id, d.revision_id, a.revision FROM drive_refs d "
                    "JOIN visible_artifacts a ON a.id = d.artifact_id "
                    "WHERE a.id = ? AND a.owner = ? "
                    "AND (a.expires_at IS NULL OR a.expires_at > ?)",
                    (new_id, owner, now),
                ).fetchone()
                if row is None:
                    return None
                if if_revision is not None and row[2] != if_revision:
                    raise RevisionConflict
                if row[:2] != (expected.file_id, expected.revision_id):
                    raise DriveConflict("published Drive revision changed")
            artifact = self._put_metadata(
                db,
                new_id,
                owner,
                name,
                kind,
                size,
                title,
                project,
                section,
                replacing=expected is not None,
                uploaded_by=uploaded_by,
                now=now,
                in_drive=True,
            )
            if artifact is None:
                return None
            if expected is None:
                db.execute("INSERT INTO drive_refs VALUES (?, ?, ?)", (new_id, revision.file_id, revision.revision_id))
            else:
                db.execute(
                    "UPDATE drive_refs SET file_id = ?, revision_id = ? WHERE artifact_id = ?",
                    (revision.file_id, revision.revision_id, new_id),
                )
            version_id = secrets.token_urlsafe(16)
            db.execute(
                "INSERT INTO drive_versions "
                "(version_id, artifact_id, file_id, revision_id, name, kind, size, saved_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (version_id, new_id, revision.file_id, revision.revision_id, name, kind, size, now),
            )
            db.execute("DELETE FROM drive_attempts WHERE operation_id = ?", (operation_id,))
        return replace(artifact, version_id=version_id)

    def _put_metadata(
        self,
        db: sqlite3.Connection,
        new_id: str,
        owner: str,
        name: str,
        kind: str,
        size: int,
        title: str | None,
        project: str | None,
        section: str | None,
        *,
        replacing: bool,
        uploaded_by: str | None,
        now: float,
        in_drive: bool = False,
        allow_expired: bool = False,
    ) -> Artifact | None:
        placed = self._validate_put(
            db,
            new_id,
            owner,
            size,
            project,
            section,
            replacing=replacing,
            now=now,
            in_drive=in_drive,
        )
        if placed is None:
            return None
        expires = None if placed[0] is not None or in_drive else now + self.settings(db)["ttl_seconds"]
        if not replacing:
            db.execute(
                "INSERT INTO artifacts (id, owner, name, title, kind, size, created_at, "
                "expires_at, project, section, added_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id, owner, name, title or name, kind, size, now, expires, *placed),
            )
        else:
            # Read under the lock, so a comment posted before this
            # replace always has an earlier created_at.
            db.execute(
                "UPDATE artifacts SET name = ?, title = COALESCE(?, title), kind = ?, "
                # One that went to the archive during its upload has no lifetime there.
                "size = ?, expires_at = CASE WHEN archived_at IS NULL THEN ? END, replaced_at = ?, "
                "project = ?, section = ?, "
                "added_at = ? WHERE id = ?",
                (name, title, kind, size, expires, self.clock(), *placed, new_id),
            )
        db.execute("UPDATE agents SET last_upload_at = ? WHERE name = ?", (now, uploaded_by or owner))
        artifact = self._artifact(db, new_id, now=now)
        if artifact is None and allow_expired and expires is not None and expires <= now:
            row = db.execute(f"{_ARTIFACT_SQL} WHERE a.id = ?", (new_id,)).fetchone()
            artifact = Artifact(*row) if row else None
        if artifact is None:
            raise RuntimeError("written artifact missing from transaction")
        return artifact

    def _validate_put(
        self,
        db: sqlite3.Connection,
        new_id: str,
        owner: str,
        size: int,
        project: str | None,
        section: str | None,
        *,
        replacing: bool,
        now: float,
        in_drive: bool,
    ) -> tuple[str | None, str | None, float | None] | None:
        """Apply the common quota, liveness and placement rules without writing."""
        live = "(expires_at IS NULL OR expires_at > ?)"
        if not in_drive:  # the quota and the total limit bound this server's disk only
            # Pending disk bytes still occupy quota, even after their old TTL.
            retained = (
                f"({live} OR id IN (SELECT artifact_id FROM account_deletions)) "  # noqa: S608 (constant SQL; values are parameters)
                "AND id NOT IN (SELECT artifact_id FROM drive_refs)"
            )
            quota = self._quota_for(owner, db)
            if quota is not None:
                own = db.execute(
                    f"SELECT COALESCE(SUM(size), 0) FROM artifacts "  # noqa: S608
                    f"WHERE owner = ? AND id != ? AND {retained}",
                    (owner, new_id, now),
                ).fetchone()[0]
                if own + size > quota:
                    raise QuotaExceeded(own, quota)
            used = db.execute(
                f"SELECT COALESCE(SUM(size), 0) FROM artifacts WHERE id != ? AND {retained}",  # noqa: S608
                (new_id, now),
            ).fetchone()[0]
            if used + size > self.settings(db)["max_total_bytes"]:
                raise StorageFull
        old = (None, None, None)
        if replacing:
            old = db.execute(
                f"SELECT project, section, added_at FROM visible_artifacts "  # noqa: S608
                f"WHERE id = ? AND owner = ? AND {live}",
                (new_id, owner, now),
            ).fetchone()
            if old is None:
                return None
        given = {"project": project} if project is not None else {}
        if section is not None:
            given["section"] = section
        placed = self._placed(db, owner, new_id, old, given, now)
        return placed

    def edit(self, artifact_id: str, *, owner: str, changes: dict) -> Artifact | None:
        """Change a live artifact's ``title``, ``project``, ``section`` or
        ``order`` (the keys of ``changes``; None clears the last three) without
        uploading it again; None when ``owner`` has no such artifact. Raises what
        _placed raises."""
        now = self.clock()
        with self._conn(write=True) as db:
            row = db.execute(
                "SELECT project, section, added_at, expires_at, name FROM visible_artifacts "
                "WHERE id = ? AND owner = ? AND (expires_at IS NULL OR expires_at > ?)",
                (artifact_id, owner, now),
            ).fetchone()
            if row is None:
                return None
            if db.execute("SELECT 1 FROM drive_moves WHERE artifact_id=?", (artifact_id,)).fetchone():
                raise DriveConflict("Drive move is unresolved")
            placed = self._placed(db, owner, artifact_id, row[:3], changes, now)
            managed = db.execute("SELECT preferred FROM drive_names WHERE artifact_id = ?", (artifact_id,)).fetchone()
            new_title = changes.get("title")
            if (
                new_title is not None
                and db.execute("SELECT 1 FROM drive_renames WHERE artifact_id=?", (artifact_id,)).fetchone()
            ):
                raise DriveConflict("Drive rename is unresolved")
            if managed and (
                placed[0] != row[0] or (new_title is not None and display_name(new_title, row[4]) != managed[0])
            ):
                raise DriveConflict("Drive rename and move are not ready")
            expires = row[3]
            if placed[0] is not None:
                expires = None
            elif row[0] is not None:  # taken out: a new lifetime from now, none in Google Drive
                in_drive = db.execute("SELECT 1 FROM drive_refs WHERE artifact_id = ?", (artifact_id,)).fetchone()
                expires = None if in_drive else now + self.settings(db)["ttl_seconds"]
            db.execute(
                "UPDATE artifacts SET title = COALESCE(?, title), expires_at = ?, project = ?, "
                "section = ?, added_at = ? WHERE id = ?",
                (changes.get("title"), expires, *placed, artifact_id),
            )
            if "order" in changes:
                db.execute("UPDATE artifacts SET sort_order = ? WHERE id = ?", (changes["order"], artifact_id))
            edited = self._artifact(db, artifact_id)
            if managed:
                from .drive_rename import DriveRenames

                return DriveRenames._with_version(db, edited)
            return edited

    def _placed(
        self,
        db: sqlite3.Connection,
        owner: str,
        artifact_id: str,
        old: tuple,
        given: dict,
        now: float,
    ) -> tuple[str | None, str | None, float | None]:
        """The (project, section, added_at) a file has after ``given``
        changes to its ``old`` ones. Moving keeps the section unless one is
        given; out of a project there is none. Raises SectionWithoutProject,
        NoSuchProject (not ``owner``'s), TooMany."""
        project, section, added_at = old
        if "project" in given and given["project"] != project:
            project = given["project"]
            added_at = None if project is None else now
            section = section if project is not None else None
        if "section" in given:
            section = given["section"]
        if project is None:
            if section is not None:
                raise SectionWithoutProject
            return None, None, None
        sql = "SELECT 1 FROM visible_projects WHERE id = ? AND owner = ?"
        if db.execute(sql, (project, owner)).fetchone() is None:
            raise NoSuchProject
        files, same, sections = db.execute(
            "WITH occupied AS (SELECT section FROM artifacts WHERE project=:project AND id!=:id "
            "UNION ALL SELECT section FROM drive_moves WHERE new_project=:project AND artifact_id!=:id) "
            "SELECT COUNT(*), COALESCE(SUM(section=:section), 0), COUNT(DISTINCT section) FROM occupied",
            {"project": project, "section": section, "id": artifact_id},
        ).fetchone()
        if files >= MAX_PROJECT_FILES:
            raise TooMany(f"a project holds at most {MAX_PROJECT_FILES} files, those in the archive included")
        if section is not None and not same and sections >= MAX_SECTIONS:
            raise TooMany(f"a project holds at most {MAX_SECTIONS} sections")
        return project, section, added_at

    # Projects; their files go with them (ON DELETE CASCADE).

    def add_project(self, owner: str, title: str, *, drive_root: str | None = None) -> Project:
        """``drive_root``: a person's own folder, None for the shared one. Raises TooMany past MAX_PROJECTS,
        DriveConflict when that folder is no longer theirs."""
        project = Project(secrets.token_urlsafe(16), owner, title, self.clock(), 0, 0)
        with self._conn(write=True) as db:
            sql = "SELECT COUNT(*) FROM projects WHERE owner = ? AND archived_at IS NULL"
            if db.execute(sql, (owner,)).fetchone()[0] >= MAX_PROJECTS:
                raise TooMany(f"an agent has at most {MAX_PROJECTS} projects")
            if drive_root is not None:
                require_own_root(db, drive_root)
            db.execute(
                "INSERT INTO projects (id, owner, title, created_at, drive_root) VALUES (?, ?, ?, ?, ?)",
                (project.id, owner, title, project.created_at, drive_root),
            )
        return project

    def projects(self, owner: str, *, archived: bool = False) -> list[Project]:
        with self._conn() as db:
            rows = db.execute(
                f"{_PROJECT_SQL} WHERE p.owner = ? AND (p.archived_at IS NOT NULL) = ? "
                "GROUP BY p.id ORDER BY p.created_at, p.id",
                (owner, archived),
            ).fetchall()
        return [Project(*r) for r in rows]

    def projects_for_account(self, agent: str, *, archived: bool = False) -> list[Project]:
        """The projects of ``agent`` and of its peers, oldest first; with
        ``archived`` those in the archive instead."""
        found = [p for name in self.account_peers(agent) for p in self.projects(name, archived=archived)]
        return sorted(found, key=lambda p: (p.created_at, p.id))

    def _project(self, db: sqlite3.Connection, project_id: str, owner: str | None) -> Project | None:
        row = db.execute(
            f"{_PROJECT_SQL} WHERE p.id = :id AND (:owner IS NULL OR p.owner = :owner) GROUP BY p.id",
            {"id": project_id, "owner": owner},
        ).fetchone()
        return Project(*row) if row else None

    def project(self, project_id: str, *, owner: str) -> tuple[Project, list[Artifact]] | None:
        """``owner``'s project and its files, in the project page's order."""
        return self._project_files(project_id, owner)

    def order_project_section(self, project_id: str, section: str, order: int | None, *, owner: str) -> bool | None:
        """Set or clear the order of an existing section."""
        with self._conn(write=True) as db:
            if self._project(db, project_id, owner) is None:
                return None
            if not db.execute(
                "SELECT 1 FROM visible_artifacts WHERE project = ? AND section = ?", (project_id, section)
            ).fetchone():
                return False
            if order is None:
                db.execute("DELETE FROM project_section_order WHERE project = ? AND section = ?", (project_id, section))
            else:
                db.execute(
                    "INSERT INTO project_section_order VALUES (?, ?, ?) ON CONFLICT(project, section) "
                    "DO UPDATE SET position = excluded.position",
                    (project_id, section, order),
                )
            return True

    def project_section_orders(self, project_id: str) -> dict[str, int]:
        with self._conn() as db:
            return dict(
                db.execute("SELECT section, position FROM project_section_order WHERE project = ?", (project_id,))
            )

    def public_project(self, project_id: str) -> tuple[Project, list[Artifact]] | None:
        """Anyone's project and its files, for its page: whoever has the link
        may see it. Kept apart from ``project`` so an API call cannot drop
        the owner check by leaving it out."""
        return self._project_files(project_id, None)

    def _project_files(self, project_id: str, owner: str | None) -> tuple[Project, list[Artifact]] | None:
        """A project (``owner``'s only, unless None) and its files in the
        project page's order: those without a section first, then each
        section by order and name; within each group by order and title."""
        with self._conn() as db:
            # Visibility and the section ordering must use the same snapshot.
            db.execute("BEGIN")
            project = self._project(db, project_id, owner)
            if project is None:
                return None
            rows = db.execute(
                f"{_ARTIFACT_SQL} WHERE a.project = ? AND a.archived_at IS NULL ORDER BY a.added_at, a.id",  # noqa: S608
                (project_id,),
            ).fetchall()
            saved = dict(
                db.execute(
                    "SELECT section, position FROM project_section_order WHERE project = ?", (project_id,)
                ).fetchall()
            )
        files = [Artifact(*r) for r in rows]

        def file_key(a: Artifact) -> tuple:
            return (a.order if a.order is not None else 0, a.title.casefold(), a.title, a.id)

        loose = sorted((a for a in files if a.section is None), key=file_key)
        sections: dict[str, list[Artifact]] = {}
        for a in files:
            if a.section is not None:
                sections.setdefault(a.section, []).append(a)
        order = sorted(sections, key=lambda s: (saved.get(s, 0), s.casefold(), s))
        return project, loose + [a for s in order for a in sorted(sections[s], key=file_key)]

    def project_summary(self, project_id: str, key_hash: str | None) -> dict | None:
        """For the project page's dot: per file of the project, the open
        comments waiting for the person with ``key_hash`` (None: a stranger)
        and that key's live drafts, its unfinished review; None if there is
        no such project. Waiting: the agent answered (done, wrote, asked), or
        a colleague's comment awaits approval; less those this key already
        decided or replied to in a live draft."""
        now = self.clock()
        args = {"p": project_id, "key": key_hash, "now": now, "stale": now - DRAFT_TTL_SECONDS}
        with self._conn() as db:
            if db.execute("SELECT 1 FROM visible_projects WHERE id = :p", args).fetchone() is None:
                return None
            rows = db.execute(
                "SELECT a.id, "
                # A file without open comments joins one row of NULLs: c.n tells.
                "COALESCE(SUM(c.n IS NOT NULL AND (c.agent = 'asked' OR "
                "(c.agent IN ('done', 'wrote') AND (NOT c.by_agent OR c.approved_by IS NULL)) "
                "OR (c.agent IS NULL "
                "AND NOT COALESCE(c.author_key_hash = :key, 0) AND c.approved_by IS NULL "
                "AND c.rejected_by IS NULL)) AND (:key IS NULL OR NOT EXISTS "
                "(SELECT 1 FROM drafts d "
                "WHERE d.artifact_id = c.artifact_id AND d.author_key_hash = :key "
                "AND d.of_n = c.n AND d.kind != 'comment' "
                "AND d.updated_at > :stale))), 0), "
                # Without a key, = NULL matches no draft. A reply or decision
                # about a comment since closed is not counted: the viewer
                # hides it, so it is nothing to finish.
                "(SELECT COUNT(*) FROM drafts d WHERE d.artifact_id = a.id "
                "AND d.author_key_hash = :key AND d.updated_at > :stale "
                "AND (d.kind = 'comment' OR EXISTS (SELECT 1 FROM comments c2 "
                "WHERE c2.artifact_id = d.artifact_id AND c2.n = d.of_n "
                "AND c2.resolved_at IS NULL))) "
                "FROM visible_artifacts a LEFT JOIN comments c "
                "ON c.artifact_id = a.id AND c.resolved_at IS NULL "
                "WHERE a.project = :p AND a.archived_at IS NULL AND (a.expires_at IS NULL OR a.expires_at > :now) "
                "GROUP BY a.id",
                args,
            ).fetchall()
        return {r[0]: {"waiting_you": r[1], "drafts": r[2]} for r in rows}

    def agent_summary(
        self, project_id: str, *, owner: str, since: float | None
    ) -> tuple[float, list[tuple[str, str, int, int]]] | None:
        """For the owner agent's ``wait`` on a whole project, in one query:
        the time now and, per live file of ``owner``'s project in the order
        added, its id, title, open comments waiting for the agent and
        comments resolved after ``since`` (none without it); None if there
        is no such project of ``owner``'s."""
        now = self.clock()
        since = now if since is None else since
        args = {"p": project_id, "owner": owner, "now": now, "since": since}
        with self._conn() as db:
            sql = "SELECT 1 FROM visible_projects WHERE id = :p AND owner = :owner"
            if db.execute(sql, args).fetchone() is None:
                return None
            rows = db.execute(
                "SELECT a.id, COALESCE(a.title, a.name), "
                "COALESCE(SUM(c.agent = 'waiting' AND c.resolved_at IS NULL), 0), "
                "COALESCE(SUM(c.resolved_at > :since), 0) "
                "FROM visible_artifacts a LEFT JOIN comments c ON c.artifact_id = a.id "
                "WHERE a.project = :p AND a.archived_at IS NULL AND (a.expires_at IS NULL OR a.expires_at > :now) "
                "GROUP BY a.id ORDER BY a.added_at, a.id",
                args,
            ).fetchall()
        return now, [tuple(r) for r in rows]

    def rename_project(self, project_id: str, *, owner: str, title: str) -> Project | None:
        with self._conn(write=True) as db:
            project = self._project(db, project_id, owner)
            if project is None:
                return None
            if (
                title != project.title
                and db.execute("SELECT 1 FROM drive_folders WHERE scope = ?", (project_scope(project_id),)).fetchone()
            ):
                raise DriveConflict("Drive project rename is not ready")
            db.execute(
                "UPDATE projects SET title = ? WHERE id = ? AND owner = ?",
                (title, project_id, owner),
            )
            return self._project(db, project_id, owner)

    def delete_project(self, project_id: str, *, owner: str, erase_as: str | None = None) -> bool:
        """The project, its files and their comments: the rows in one
        transaction, then the files."""
        try:
            with self._conn(write=True) as db:
                if self._project(db, project_id, owner) is None:
                    return False
                if erase_as is None and in_drive(db, project=project_id):
                    raise DriveRetentionBlocked
                on_disk = trash.forget(db, "project", project_id, erase_as, self.clock())
        except EraseBlocked as reason:
            raise DriveConflict(str(reason)) from None
        for artifact_id in on_disk:
            self.storage.delete(artifact_id)
        return True

    # Comments and drafts; they go with their artifact (ON DELETE CASCADE).

    def comments(
        self, artifact_id: str, *, owner: str | None = None, key_hash: str | None = None
    ) -> tuple[float, list[Comment]] | None:
        """When a live artifact was last uploaded and its comments, oldest
        first; None if there is no such artifact (of ``owner``'s). The time
        comes from the same lookup, read before the comments, so a replace in
        between shows on the next poll. The owner gets them all; anyone else
        gets the open ones, each marked as ``key_hash``'s or not."""
        with self._conn() as db:
            artifact = self._artifact(db, artifact_id, owner)
            if artifact is None:
                return None
            args = {"id": artifact_id, "now": self.clock(), "key": key_hash}
            if owner is not None:
                return artifact.updated_at, _load(db, "ORDER BY c.n", args)
            return artifact.updated_at, _load(db, "AND c.resolved_at IS NULL ORDER BY c.n", args)

    def agent_comment(
        self,
        artifact_id: str,
        text: str,
        anchor: object,
        *,
        owner: str,
        validate_anchor: Callable[[object, str | None], str | None],
    ) -> Comment | None:
        """Publish an owner proposal without sending it to the agent's queue."""
        with self._conn(write=True) as db:
            # An expiry during this transaction must not turn a committed write into a 404.
            now = self.clock()
            artifact = self._artifact(db, artifact_id, owner, now=now)
            if artifact is None:
                return None
            checked = validate_anchor(anchor, kinds.get(artifact.kind).pin)
            if artifact.comments >= MAX_COMMENTS:
                raise TooManyComments
            (n,) = db.execute(
                "UPDATE artifacts SET comment_seq = comment_seq + 1 WHERE id = ? RETURNING comment_seq",
                (artifact_id,),
            ).fetchone()
            db.execute(
                "INSERT INTO comments (artifact_id, n, author, text, anchor, "
                "author_key_hash, created_at, by_agent) "
                "VALUES (?, ?, 'agent', ?, ?, '', ?, 1)",
                (artifact_id, n, text, checked, now),
            )
            return self._comment(db, artifact_id, n, now=now)

    def resolve_comment(self, artifact_id: str, n: int, resolved: bool, *, owner: str) -> Comment | None:
        """Mark a comment resolved or open."""
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id, owner) is None:
                return None
            db.execute(
                "UPDATE comments SET resolved_at = CASE WHEN :resolved "
                "THEN COALESCE(resolved_at, :now) END WHERE artifact_id = :id AND n = :n",
                {"id": artifact_id, "n": n, "resolved": resolved, "now": self.clock()},
            )
            return self._comment(db, artifact_id, n)

    def delete_comment(self, artifact_id: str, n: int, *, owner: str) -> bool:
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id, owner) is None:
                return False
            sql = "DELETE FROM comments WHERE artifact_id = ? AND n = ?"
            return db.execute(sql, (artifact_id, n)).rowcount > 0

    def _comment(self, db: sqlite3.Connection, artifact_id: str, n: int, *, now: float | None = None) -> Comment | None:
        args = {"id": artifact_id, "now": self.clock() if now is None else now, "n": n, "key": None}
        found = _load(db, "AND c.n = :n", args)
        return found[0] if found else None

    def take(self, artifact_id: str, *, owner: str) -> list[Comment] | None:
        """The owner agent takes every open comment waiting for it: they
        become working. Returns those; None if there is no such artifact."""
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id, owner) is None:
                return None
            args = {"id": artifact_id, "now": self.clock(), "key": None}
            taken = db.execute(
                "UPDATE comments SET agent = 'working' WHERE artifact_id = :id "
                "AND agent = 'waiting' AND resolved_at IS NULL RETURNING n",
                args,
            ).fetchall()
            if not taken:
                return []
            numbers = ", ".join(str(r[0]) for r in taken)
            return _load(db, f"AND c.n IN ({numbers}) ORDER BY c.n", args)

    def agent_reply(self, artifact_id: str, n: int, text: str, state: str, *, owner: str) -> Comment | None:
        """The owner agent's reply in comment ``n``'s chat, setting its
        agent state; None if there is no such comment. Raises TooManyReplies."""
        assert state in ANSWERED, state
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id, owner) is None:
                return None
            args = {"id": artifact_id, "n": n, "now": self.clock(), "state": state}
            if not db.execute("SELECT 1 FROM comments WHERE artifact_id = :id AND n = :n", args).fetchone():
                return None
            self._check_replies(db, artifact_id, [n])
            db.execute(
                "INSERT INTO replies (artifact_id, n, author, text, author_key_hash, created_at, "
                "by_agent) VALUES (:id, :n, 'agent', :text, NULL, :now, 1)",
                args | {"text": text},
            )
            db.execute("UPDATE comments SET agent = :state WHERE artifact_id = :id AND n = :n", args)
            return self._comment(db, artifact_id, n)

    def _draft_args(self, artifact_id: str, key_hash: str, **more: object) -> dict:
        now = self.clock()
        return {
            "id": artifact_id,
            "key": key_hash,
            "now": now,
            "stale": now - DRAFT_TTL_SECONDS,
            **more,
        }

    def drafts(self, artifact_id: str, key_hash: str) -> list[Draft] | None:
        """``key_hash``'s drafts on a live artifact, oldest first; None if
        there is no such artifact."""
        with self._conn() as db:
            if self._artifact(db, artifact_id) is None:
                return None
            args = self._draft_args(artifact_id, key_hash)
            rows = db.execute(f"{_DRAFT_SQL} ORDER BY d.created_at, d.rowid", args).fetchall()
        return [Draft(*r) for r in rows]

    def add_draft(
        self,
        artifact_id: str,
        key_hash: str,
        *,
        author: str,
        text: str,
        anchor: str | None,
        kind: str = "comment",
        of_n: int | None = None,
        pin_version: str | None = None,
        accept_replies: int | None = None,
    ) -> Draft | None:
        """A new draft; None if the artifact is gone. A reply or a decision
        is about the open comment ``of_n``; a decision replaces the key's
        earlier one on that comment. Raises TooManyDrafts, NoSuchComment,
        DraftRefused."""
        assert kind in DRAFT_KINDS and (of_n is None) == (kind == "comment"), (kind, of_n)
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id) is None:
                return None
            if pin_version is not None:
                from .pin_history import origin_kind

                file_kind = origin_kind(db, artifact_id, pin_version)
                if kind != "comment" or file_kind is None or not _anchor_fits(anchor, kinds.get(file_kind).pin):
                    raise DraftRefused("the displayed version cannot be used for this pin")
            draft = self._add_draft(db, artifact_id, key_hash, author, text, anchor, kind, of_n, accept_replies)
            if pin_version is not None:
                db.execute(
                    "INSERT INTO draft_pin_origins (artifact_id,draft_id,version_id) VALUES (?,?,?)",
                    (artifact_id, draft.id, pin_version),
                )
            return replace(draft, pin_version=pin_version)

    def add_decisions(
        self,
        artifact_id: str,
        key_hash: str,
        *,
        author: str,
        decisions: list[tuple[str, int]],
        accept_bounds: dict[int, int] | None = None,
    ) -> list[Draft] | None:
        """Decision drafts ``(kind, of_n)`` in one go, each as add_draft makes
        it: all of them or, if one is refused, none. None if the artifact is
        gone. Raises what add_draft raises."""
        assert all(kind in DECISIONS for kind, _ in decisions), decisions
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id) is None:
                return None
            # An exception leaves the transaction, which rolls the earlier ones back.
            return [
                self._add_draft(
                    db, artifact_id, key_hash, author, "", None, kind, of_n, (accept_bounds or {}).get(of_n)
                )
                for kind, of_n in decisions
            ]

    def _add_draft(
        self,
        db: sqlite3.Connection,
        artifact_id: str,
        key_hash: str,
        author: str,
        text: str,
        anchor: str | None,
        kind: str,
        of_n: int | None,
        accept_replies: int | None = None,
    ) -> Draft:
        args = self._draft_args(artifact_id, key_hash, of=of_n)
        if of_n is not None:
            about = db.execute(
                "SELECT author_key_hash = :key, agent, by_agent FROM comments "
                "WHERE artifact_id = :id AND n = :of AND resolved_at IS NULL",
                args,
            ).fetchone()
            if about is None:
                raise NoSuchComment
            own, agent, by_agent = about
            if by_agent and kind in ("accept", "reject"):
                raise DraftRefused("a proposal can only be approved")
            if kind in ("approve", "reject") and own:
                raise DraftRefused(f"you cannot {kind} your own comment")
            if kind == "accept" and agent not in ANSWERED:
                raise DraftRefused("the agent has not answered this comment yet")
            if kind in DECISIONS:
                db.execute(
                    "DELETE FROM drafts WHERE artifact_id = :id AND author_key_hash = :key "
                    "AND of_n = :of AND kind IN ('approve', 'reject', 'accept')",
                    args,
                )
        # Expired drafts make room before they are counted.
        db.execute("DELETE FROM drafts WHERE artifact_id = :id AND updated_at <= :stale", args)
        mine, total = db.execute(
            "SELECT COALESCE(SUM(author_key_hash = :key), 0), COUNT(*) FROM drafts WHERE artifact_id = :id",
            args,
        ).fetchone()
        if mine >= MAX_DRAFTS_PER_KEY or total >= MAX_DRAFTS:
            raise TooManyDrafts
        now = args["now"]
        reply_count = None
        if kind == "accept":
            (reply_count,) = db.execute(
                "SELECT COUNT(*) FROM replies WHERE artifact_id=:id AND n=:of AND by_agent=1",
                args,
            ).fetchone()
            if accept_replies is not None:
                if not 0 <= accept_replies <= reply_count:
                    raise DraftReviewChanged
                reply_count = accept_replies
        draft = Draft(secrets.token_urlsafe(8), author, text, anchor, now, now, kind, of_n, accept_replies=reply_count)
        db.execute(
            "INSERT INTO drafts (artifact_id, id, author_key_hash, author, text, anchor, "
            "created_at, updated_at, kind, of_n, accept_replies) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (artifact_id, draft.id, key_hash, author, text, anchor, now, now, kind, of_n, reply_count),
        )
        return draft

    def edit_draft(self, artifact_id: str, key_hash: str, draft_id: str, text: str) -> Draft | None:
        """Change the text of a comment or reply draft; None if there is no
        such draft of ``key_hash``'s, or it is a decision, which has no text."""
        with self._conn(write=True) as db:
            args = self._draft_args(artifact_id, key_hash, draft=draft_id, text=text)
            result = db.execute(
                f"UPDATE drafts SET text=:text, updated_at=:now WHERE {_OWN_DRAFT} "  # noqa: S608
                "AND kind IN ('comment', 'reply')",
                args,
            )
            if not result.rowcount:
                return None
            row = db.execute(f"{_DRAFT_SQL} AND d.id=:draft", args).fetchone()
            return Draft(*row)

    def delete_draft(self, artifact_id: str, key_hash: str, draft_id: str) -> bool:
        with self._conn(write=True) as db:
            args = self._draft_args(artifact_id, key_hash, draft=draft_id)
            sql = f"DELETE FROM drafts WHERE {_OWN_DRAFT}"  # noqa: S608 (a constant)
            return db.execute(sql, args).rowcount > 0

    def delete_drafts(self, artifact_id: str, key_hash: str, draft_ids: list[str]) -> bool:
        """Delete those of ``draft_ids`` that are ``key_hash``'s drafts, in one
        go; the others are left alone. False if there is no such artifact."""
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id) is None:
                return False
            args = self._draft_args(artifact_id, key_hash)
            db.executemany(
                "DELETE FROM drafts WHERE artifact_id = :id AND author_key_hash = :key AND id = :draft",
                [args | {"draft": d} for d in draft_ids],
            )
        return True

    def drop_drafts(self, artifact_id: str, *, owner: str) -> bool:
        """Delete every draft on the owner's file, unread; False if there is
        no such artifact of ``owner``'s."""
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id, owner) is None:
                return False
            db.execute("DELETE FROM drafts WHERE artifact_id = ?", (artifact_id,))
        return True

    def reopenable_review(self, artifact_id: str, subject: str) -> str | None:
        with self._conn() as db:
            return review_close_for_owner(db, artifact_id, subject)

    def reopen_review(self, artifact_id: str, subject: str, closure_id: str) -> None:
        with self._conn(write=True) as db:
            latest = review_close_for_owner(db, artifact_id, subject, only_active=False)
            if latest is None:
                raise SubmissionUnavailable
            if latest != closure_id:
                raise SubmissionConflict
            db.execute(
                "UPDATE review_submissions SET reopened_after=(SELECT MAX(sequence) FROM review_submissions "
                "WHERE artifact_id=?) WHERE artifact_id=? AND request_id=? AND reopened_after IS NULL",
                (artifact_id, artifact_id, closure_id),
            )

    def schedule_review_finish(
        self,
        artifact_id: str,
        key_hash: str,
        *,
        author: str,
        text: str | None,
        submission: ReviewSubmission,
    ) -> dict:
        assert submission.closing
        fingerprint = submission.fingerprint(key_hash=key_hash, text=text, for_agent=False)
        with self._conn(write=True) as db:
            args = self._draft_args(artifact_id, key_hash)
            prior = db.execute(
                "SELECT fingerprint,state,deadline FROM review_finish_requests WHERE artifact_id=? AND request_id=?",
                (artifact_id, submission.request_id),
            ).fetchone()
            if prior is not None:
                if prior[0] != fingerprint or prior[1] in ("undone", "failed"):
                    raise SubmissionConflict
                return self._review_finish_info(submission.request_id, prior[1], prior[2], args["now"])
            if db.execute(
                "SELECT 1 FROM review_finish_requests WHERE artifact_id=? AND state='pending'", (artifact_id,)
            ).fetchone():
                raise SubmissionConflict
            if self._artifact(db, artifact_id) is None:
                raise SubmissionUnavailable
            _, published = submission.check(db, artifact_id, fingerprint)
            if published is not None:
                return self._review_finish_info(submission.request_id, "published", args["now"], args["now"])
            deadline = args["now"] + UNDO_SECONDS
            db.execute(
                "INSERT INTO review_finish_requests VALUES (?,?,?,?,?,?,?,?,?,?,'pending')",
                (
                    artifact_id,
                    submission.request_id,
                    submission.subject,
                    key_hash,
                    submission.version_id,
                    author,
                    text,
                    fingerprint,
                    draft_digest(db, args),
                    deadline,
                ),
            )
            return self._review_finish_info(submission.request_id, "pending", deadline, args["now"])

    @staticmethod
    def _review_finish_info(request_id: str, state: str, deadline: float, now: float) -> dict:
        return {
            "id": request_id,
            "state": state,
            "undo_ms": round(max(0, deadline - now) * 1000) if state == "pending" else 0,
        }

    def review_finish(self, artifact_id: str, key_hash: str, request_id: str | None = None) -> dict | None:
        with self._conn() as db:
            if self._artifact(db, artifact_id) is None:
                return None
            row = db.execute(
                "SELECT request_id,state,deadline,text FROM review_finish_requests "
                "WHERE artifact_id=? AND author_key_hash=? AND (? IS NULL OR request_id=?) "
                "ORDER BY rowid DESC LIMIT 1",
                (artifact_id, key_hash, request_id, request_id),
            ).fetchone()
        if row is None:
            return None
        result = self._review_finish_info(*row[:3], self.clock())
        if request_id is not None and row[1] in ("failed", "undone"):
            result["text"] = row[3]
        return result

    def undo_review_finish(self, artifact_id: str, key_hash: str, request_id: str) -> dict:
        with self._conn(write=True) as db:
            if self._artifact(db, artifact_id) is None:
                raise SubmissionUnavailable
            row = db.execute(
                "SELECT state,deadline,text FROM review_finish_requests "
                "WHERE artifact_id=? AND author_key_hash=? AND request_id=?",
                (artifact_id, key_hash, request_id),
            ).fetchone()
            if row is None:
                raise SubmissionUnavailable
            if row[0] != "undone":
                if row[0] != "pending" or row[1] <= self.clock():
                    raise SubmissionConflict
                db.execute(
                    "UPDATE review_finish_requests SET state='undone' WHERE artifact_id=? AND request_id=?",
                    (artifact_id, request_id),
                )
            return {"id": request_id, "state": "undone", "text": row[2], "undo_ms": 0}

    def publish_due_review_finishes(self) -> None:
        with self._conn() as db:
            due = db.execute(
                "SELECT artifact_id,request_id,author_key_hash,subject,version_id,author,text "
                "FROM review_finish_requests WHERE state='pending' AND deadline<=? ORDER BY deadline LIMIT 20",
                (self.clock(),),
            ).fetchall()
        for artifact, request, key, subject, version, author, text in due:
            try:
                made = self.publish(
                    artifact,
                    key,
                    author=author,
                    text=text,
                    staged_finish=True,
                    submission=ReviewSubmission(subject, request, version, True),
                )
                if made is not None:
                    continue
            except (SubmissionUnavailable, SubmissionConflict, TooManyComments, TooManyReplies):
                pass
            with self._conn(write=True) as db:
                db.execute(
                    "UPDATE review_finish_requests SET state='failed' "
                    "WHERE artifact_id=? AND request_id=? AND state='pending'",
                    (artifact, request),
                )

    def publish(
        self,
        artifact_id: str,
        key_hash: str,
        *,
        author: str,
        text: str | None,
        for_agent: bool = False,
        submission: ReviewSubmission | None = None,
        staged_finish: bool = False,
    ) -> list[Comment] | None:
        """Finish ``key_hash``'s review, all or nothing. Its comment drafts on
        the artifact, in the order made, then ``text`` as a comment about the
        whole file, become comments with the next numbers; its replies join
        their comments' chats; its decisions take effect: approve and reject
        record the draft's author (the later one clears the other; reject
        also takes the comment off the agent's work), accept resolves the
        comment. Replies and decisions about a comment no longer open are
        dropped. When ``for_agent`` (the review is sent to the agent), the new
        comments, threads replied to and human-authored comments approved
        go to the agent: agent "waiting". Proposal approval alone is not
        work for the agent. An accept takes
        effect only on a comment the agent has answered, after the rest of the
        review, and not on one this review replies to (a reply asks for more).

        A Workspace submission records the exact displayed version in this
        transaction. Only an authorized closure can publish with no drafts
        or text. Repeating the same submission never consumes newer drafts.

        Returns the comments made or touched and still open, by number; None
        if the artifact is gone. Raises NothingToPublish, TooManyComments,
        TooManyReplies."""
        with self._conn(write=True) as db:
            artifact = self._artifact(db, artifact_id)
            if artifact is None:
                return None
            kind = artifact.kind
            args = self._draft_args(artifact_id, key_hash)
            fingerprint = ""
            if submission is not None:
                fingerprint = submission.fingerprint(key_hash=key_hash, text=text, for_agent=for_agent)
                if submission.closing:
                    pending = db.execute(
                        "SELECT request_id,drafts,deadline FROM review_finish_requests "
                        "WHERE artifact_id=? AND state='pending'",
                        (artifact_id,),
                    ).fetchone()
                    if staged_finish:
                        if pending is None or pending[0] != submission.request_id or pending[2] > args["now"]:
                            return None
                        if pending[1] != draft_digest(db, args):
                            raise SubmissionConflict
                    elif pending is not None:
                        raise SubmissionConflict
                kind, previous = submission.check(db, artifact_id, fingerprint)
                if previous is not None:
                    return self._published_threads(db, args, previous)
            # Use the displayed version's type when it is known. The disk
            # viewer still uses the live type, as it always did.
            pin = kinds.get(kind).pin
            drafts = db.execute(
                "SELECT d.rowid, d.author, d.text, d.anchor, d.created_at, d.kind, d.of_n, "  # noqa: S608 (constant SQL; values are parameters)
                f"p.version_id, {_ACCEPT_REPLIES} "
                "FROM drafts d LEFT JOIN draft_pin_origins p ON p.artifact_id=d.artifact_id AND p.draft_id=d.id "
                "WHERE d.artifact_id = :id AND d.author_key_hash = :key "
                "AND d.updated_at > :stale ORDER BY d.created_at, d.rowid",
                args,
            ).fetchall()
            open_comments = dict(
                db.execute(
                    "SELECT n, by_agent FROM comments WHERE artifact_id=:id AND resolved_at IS NULL",
                    args,
                )
            )
            replies_by_agent = (
                dict(
                    db.execute(
                        "SELECT n, COUNT(*) FROM replies WHERE artifact_id=:id AND by_agent=1 GROUP BY n",
                        args,
                    )
                )
                if any(row[5] == "accept" for row in drafts)
                else {}
            )
            ready = [
                row
                for row in drafts
                if row[5] != "accept" or row[6] not in open_comments or row[8] == replies_by_agent.get(row[6], 0)
            ]
            if not ready and text is None and not (submission and submission.closing):
                if drafts:
                    raise DraftReviewChanged
                raise NothingToPublish

            from .pin_history import origin_kind

            def anchor_on_origin(value, version):
                if version is None:
                    return value if _anchor_fits(value, pin) else None
                origin = origin_kind(db, artifact_id, version)
                return value if origin and _anchor_fits(value, kinds.get(origin).pin) else None

            items = [
                (
                    d_author or author,
                    d_text,
                    anchor_on_origin(d_anchor, version),
                    written,
                    version,
                )
                for _, d_author, d_text, d_anchor, written, kind, _, version, _ in ready
                if kind == "comment"
            ]
            if text is not None:
                items.append((author, text, None, args["now"], None))
            if artifact.comments + len(items) > MAX_COMMENTS:
                raise TooManyComments
            about = [
                (kind, of_n, d_author or author, d_text)
                for _, d_author, d_text, _, _, kind, of_n, _, _ in ready
                if kind != "comment" and of_n in open_comments
            ]
            replies = [(of_n, a, t) for kind, of_n, a, t in about if kind == "reply"]
            self._check_replies(db, artifact_id, [of_n for of_n, _, _ in replies])
            touched: set[int] = set()
            if items:
                (last,) = db.execute(
                    "UPDATE artifacts SET comment_seq = comment_seq + ? WHERE id = ? RETURNING comment_seq",
                    (len(items), artifact_id),
                ).fetchone()
                first = last - len(items) + 1
                db.executemany(
                    "INSERT INTO comments (artifact_id, n, author, text, anchor, "
                    "author_key_hash, created_at, written_at, agent) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (artifact_id, first + i, a, t, anchor, key_hash, args["now"], written)
                        + ("waiting" if for_agent else None,)
                        for i, (a, t, anchor, written, _) in enumerate(items)
                    ],
                )
                db.executemany(
                    "INSERT INTO comment_pin_origins (artifact_id,n,version_id) VALUES (?,?,?)",
                    [
                        (artifact_id, first + i, version)
                        for i, (_, _, anchor, _, version) in enumerate(items)
                        if anchor is not None and version is not None
                    ],
                )
                touched.update(range(first, last + 1))
            db.executemany(
                "INSERT INTO replies (artifact_id, n, author, text, author_key_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(artifact_id, n, a, t, key_hash, args["now"]) for n, a, t in replies],
            )
            replied = {n for n, _, _ in replies}
            to_agent = set(replied)
            accepts = []
            for kind, n, d_author, _ in about:
                if kind == "approve":
                    sql = "approved_by = :name, rejected_by = NULL"
                    if not open_comments[n]:
                        to_agent.add(n)
                elif kind == "reject":
                    sql = "approved_by = NULL, rejected_by = :name, agent = NULL"
                    to_agent.discard(n)
                else:
                    if kind == "accept" and n not in replied:
                        accepts.append(n)
                    continue
                db.execute(
                    f"UPDATE comments SET {sql} WHERE artifact_id = :id AND n = :n",  # noqa: S608
                    args | {"n": n, "name": d_author},
                )
                touched.add(n)
            touched |= to_agent
            if for_agent and to_agent:
                db.executemany(
                    "UPDATE comments SET agent = 'waiting' WHERE artifact_id = ? AND n = ? AND resolved_at IS NULL",
                    [(artifact_id, n) for n in to_agent],
                )
            # Last, on the state the rest left: someone may have sent the
            # comment back to the agent since the accept was drafted.
            for n in accepts:
                result = db.execute(
                    "UPDATE comments SET resolved_at = COALESCE(resolved_at, ?) "
                    "WHERE artifact_id = ? AND n = ? AND agent IN ('done', 'wrote', 'asked')",
                    (args["now"], artifact_id, n),
                )
                if result.rowcount:
                    touched.add(n)
            db.executemany("DELETE FROM drafts WHERE rowid = ?", [(d[0],) for d in ready])
            if submission is not None:
                submission.record(db, artifact_id, fingerprint, args["now"], touched)
                if staged_finish:
                    db.execute(
                        "UPDATE review_finish_requests SET state='published',text=NULL "
                        "WHERE artifact_id=? AND request_id=?",
                        (artifact_id, submission.request_id),
                    )
            return self._published_threads(db, args, touched)

    @staticmethod
    def _published_threads(db, args, touched) -> list[Comment]:
        if not touched:
            return []
        numbers = ", ".join(str(n) for n in sorted(touched))
        return _load(db, f"AND c.n IN ({numbers}) AND c.resolved_at IS NULL ORDER BY c.n", args)

    def _check_replies(self, db: sqlite3.Connection, artifact_id: str, numbers: list[int]) -> None:
        """Raise TooManyReplies if adding a reply to each of ``numbers`` (one
        per mention) would pass MAX_REPLIES on any comment or
        MAX_FILE_REPLIES on the file."""
        if not numbers:
            return
        (total,) = db.execute("SELECT COUNT(*) FROM replies WHERE artifact_id = ?", (artifact_id,)).fetchone()
        if total + len(numbers) > MAX_FILE_REPLIES:
            raise TooManyReplies
        for n in set(numbers):
            (have,) = db.execute(
                "SELECT COUNT(*) FROM replies WHERE artifact_id = ? AND n = ?", (artifact_id, n)
            ).fetchone()
            if have + numbers.count(n) > MAX_REPLIES:
                raise TooManyReplies

    def delete(self, artifact_id: str, *, owner: str, erase_as: str | None = None) -> bool:
        """For good. A file in Drive is queued to be erased there with the
        grant of ``erase_as``, the Google subject of the owner's account."""
        try:
            with self._conn(write=True) as db:
                sql = "SELECT 1 FROM visible_artifacts WHERE id = ? AND owner = ?"
                if db.execute(sql, (artifact_id, owner)).fetchone() is None:
                    return False
                if erase_as is None and in_drive(db, artifact=artifact_id):
                    raise DriveRetentionBlocked
                on_disk = trash.forget(db, "file", artifact_id, erase_as, self.clock())
        except EraseBlocked as reason:
            raise DriveConflict(str(reason)) from None
        for disk_id in on_disk:
            self.storage.delete(disk_id)
        return True

    def clean_up(self) -> int:
        """Finishes old deletions and removes files that are lost; returns
        how many."""
        self.archive.put_expired()  # before anything else looks at them
        with self._conn(write=True) as db:
            now = self.clock()
            ids = trash.collect_due(db, now)
            # Rows whose file is gone (a database restored without its files)
            # would be a 404 that counts toward the quota for good; they go
            # with their comments. Looked for under the write lock: an upload
            # puts its file in place before its row commits, so a committed
            # row without a file never gets it back.
            rows = db.execute(
                "SELECT id, owner, name FROM visible_artifacts a WHERE NOT EXISTS "
                "(SELECT 1 FROM drive_refs d WHERE d.artifact_id = a.id)"
            ).fetchall()
            lost = [r for r in rows if self._lost(r[0])]
            # Many at once is a files folder not (yet) there — a restore in
            # progress, an unmounted volume — not lost files: nothing goes,
            # and the log says so.
            if len(lost) > LOST_AT_ONCE:
                log.error(
                    "%d of %d files are missing; none removed: check the files folder",
                    len(lost),
                    len(rows),
                )
                lost = []
            db.executemany("DELETE FROM artifacts WHERE id = ?", [(r[0],) for r in lost])
            db.execute(
                "DELETE FROM drafts WHERE updated_at <= ? AND artifact_id IN (SELECT id FROM active_artifacts)",
                (now - DRAFT_TTL_SECONDS,),
            )
        # The owner and the name, not the id: that is the link.
        for _, owner, name in lost:
            log.warning("removed %s's %r: its file is missing", owner, name)
        for artifact_id in ids:
            self.storage.delete(artifact_id)
        # Leftovers of a crash mid-upload: temp files, and files whose row
        # never got committed.
        with self._conn() as db:
            known = {r[0] for r in db.execute("SELECT id FROM artifacts")}
        stale = time.time() - 3600  # file times are the real clock's
        self.storage.cleanup(known, stale)
        return len(ids) + len(lost)

    def _lost(self, artifact_id: str) -> bool:
        """Only a file that is not there: a permission or I/O error keeps the row."""
        try:
            return not self.storage.exists(artifact_id)
        except OSError:
            return False


def _load(db: sqlite3.Connection, where: str, args: dict) -> list[Comment]:
    """The comments ``_COMMENT_SQL`` + ``where`` selects, with their replies."""
    rows = db.execute(f"{_COMMENT_SQL} {where}", args).fetchall()
    replies: dict[int, list[Reply]] = {}
    if rows:
        for n, author, text, created_at, mine, by_agent in db.execute(_REPLY_SQL, args):
            replies.setdefault(n, []).append(Reply(author, text, created_at, bool(mine), bool(by_agent)))
    return [_comment(r, tuple(replies.get(r[0], ()))) for r in rows]


def _comment(row: tuple, replies: tuple[Reply, ...] = ()) -> Comment:
    *fields, before_replace, mine, approved_by, rejected_by, agent, by_agent = row
    return Comment(
        *fields,
        before_replace=bool(before_replace),
        mine=bool(mine),
        approved_by=approved_by,
        rejected_by=rejected_by,
        agent=agent,
        replies=replies,
        by_agent=bool(by_agent),
    )


def _anchor_fits(anchor: str | None, pin: str | None) -> bool:
    """Whether a stored anchor is of the type the file's pins take now."""
    return anchor is not None and pin is not None and json.loads(anchor).get("type") == pin
