"""A short, durable Undo window before a Workspace closing publication."""

from __future__ import annotations

import hashlib
import json
import sqlite3

UNDO_SECONDS = 10

SCHEMA = """
CREATE TABLE review_finish_requests (
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    author_key_hash TEXT NOT NULL,
    version_id TEXT NOT NULL,
    author TEXT NOT NULL,
    text TEXT,
    fingerprint TEXT NOT NULL,
    drafts TEXT NOT NULL,
    deadline REAL NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','undone','published','failed')),
    PRIMARY KEY (artifact_id, request_id)
);
CREATE UNIQUE INDEX review_finish_pending ON review_finish_requests(artifact_id) WHERE state='pending';
CREATE INDEX review_finish_due ON review_finish_requests(deadline) WHERE state='pending';
"""


def draft_digest(db: sqlite3.Connection, args: dict) -> str:
    fields = db.execute(
        "SELECT d.id,d.author,d.text,d.anchor,d.created_at,d.updated_at,d.kind,d.of_n,p.version_id "
        "FROM drafts d LEFT JOIN draft_pin_origins p ON p.artifact_id=d.artifact_id AND p.draft_id=d.id "
        "WHERE d.artifact_id=:id AND d.author_key_hash=:key AND d.updated_at>:stale "
        "ORDER BY d.created_at,d.rowid",
        args,
    ).fetchall()
    return hashlib.sha256(json.dumps(fields, ensure_ascii=True).encode("ascii")).hexdigest()
