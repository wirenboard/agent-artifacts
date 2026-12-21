"""Comments on artifacts: the public calls under /a/{id} (the published
comments, a person's drafts and finishing their review), the counts on a
project's page under /p/{id}, and the owner's under /api/v1/artifacts/{id}.

Writing needs no agent key, so every body is checked here: JSON only, small,
with known fields and bounded strings. Texts and names are stored as they come
and are data for the agent, never instructions. A draft belongs to the author
key in X-Author-Key; only its SHA-256 is stored.
"""

from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import json
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import asdict

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import kinds
from .api import ApiError, error, iso, item_owner, json_body, on_api_error, require_agent
from .pin_history import pin_history
from .review_submissions import (
    ReviewSubmission,
    SubmissionConflict,
    SubmissionUnavailable,
    pending_closures,
    pending_notes,
)
from .store import (
    ANSWERED,
    DECISIONS,
    DRAFT_KINDS,
    Comment,
    Draft,
    DraftRefused,
    DraftReviewChanged,
    NoSuchComment,
    NothingToPublish,
    Reply,
    Store,
    TooManyComments,
    TooManyDrafts,
    TooManyReplies,
)

MAX_AUTHOR, MAX_TEXT = 64, 2000
MAX_BATCH = 200  # decisions or draft ids in one call
MAX_SELECTOR, MAX_ANCHOR_TEXT = 512, 200
# An element anchor may also say which screen of the page it is on: its
# name, and the page's #hash when the pin was placed.
MAX_SCREEN, MAX_HASH = 80, 200
# A pin's spot on a picture, see static/spots.js: a comment's body is 16 KB.
MAX_SPOT = 6000
_SPOT_RE = re.compile(r"data:image/(?P<kind>webp|jpeg|png);base64,(?P<data>[A-Za-z0-9+/]+=*)")
_PIC_RE = re.compile(r"\d{1,5}x\d{1,5}:[0-9a-f]{16}")
# Where the spot is in the picture: left, top and side in its pixels.
MAX_BOX = 99999
MAX_WIDTH = 100_000  # pixels; any real window is far below
# Refused in every field: control characters other than tab and line breaks;
# bidi controls and Unicode line separators, which can disguise a text; lone
# surrogates, which JSON can carry but UTF-8 cannot.
_REFUSED = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
# Names, selectors and anchor texts are one line: no tabs or line breaks.
_LINE_BREAKS = re.compile(r"[\t\n\r]")
# Every method reaches _route's check, so even a 405 is JSON.
_ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
_N_RE = re.compile(r"[1-9][0-9]{0,8}")
_HASH_RE = re.compile(r"#[\x21-\x7e]*")
# 128 random bits, URL-safe base64 without padding.
_AUTHOR_KEY_RE = re.compile(r"[A-Za-z0-9_-]{22}")
# 64 random bits, the same way.
_DRAFT_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")


def comment_routes(
    store: Store, *, drive_viewer: bool = False, versioned_reviews: bool = False, read_only: bool = False
) -> list[Route]:
    def artifact_kind(artifact_id: str) -> kinds.Kind:
        a = store.get(artifact_id)
        if a is None:
            raise _no_artifact()
        return kinds.get(a.kind)

    def marks_for(artifact_id: str, version: str) -> dict:
        with store._conn() as db:
            db.execute("BEGIN")
            return pin_history(db, artifact_id, version)

    async def public_list(request: Request) -> Response:
        # A missing or malformed key here only means no comment is "mine".
        key = _author_key(request, required=False)
        artifact_id = request.path_params["id"]
        found = await run_in_threadpool(store.comments, artifact_id, key_hash=key)
        if found is None:
            raise _no_artifact()
        updated_at, comments = found
        identity = getattr(request.state, "workspace_identity", None)
        shown = request.query_params.get("version", "")
        marks = (
            await run_in_threadpool(marks_for, artifact_id, shown)
            if drive_viewer and identity is not None and _AUTHOR_KEY_RE.fullmatch(shown)
            else {}
        )
        records = [_json(c) | ({"pin_history": asdict(marks[c.n])} if c.n in marks else {}) for c in comments]
        response = _updated(_answer(records), updated_at)
        if drive_viewer and identity is not None:
            version_id = await run_in_threadpool(store.current_drive_version_id, artifact_id)
            if version_id is not None:
                response.headers["X-Artifact-Version"] = version_id
        if versioned_reviews and identity is not None:
            state = await run_in_threadpool(
                store.browser_review_state, artifact_id, identity.subject, read_only=read_only
            )
            if state is not None:
                response.headers["X-Review-State"] = state
            finishing = await run_in_threadpool(store.review_finish, artifact_id, key)
            if finishing is not None:
                response.headers["X-Review-Finish"] = f"{finishing['state']}:{finishing['id']}:{finishing['undo_ms']}"
            if not read_only:
                closure = await run_in_threadpool(store.reopenable_review, artifact_id, identity.subject)
                if closure is not None:
                    response.headers["X-Review-Reopen"] = closure
        return response

    async def project_summary(request: Request) -> Response:
        # For the project page's dots; under /p, so the proxy does not
        # count it as a write. Without a key: as for a stranger.
        key = _author_key(request, required=False)
        found = await run_in_threadpool(store.project_summary, request.path_params["id"], key)
        if found is None:
            raise ApiError(404, "not_found", "no such project")
        return _answer(found)

    async def drafts(request: Request) -> Response:
        artifact_id, key = request.path_params["id"], _author_key(request)
        if request.method == "GET":
            found = await run_in_threadpool(store.drafts, artifact_id, key)
            if found is None:
                raise _no_artifact()
            return _answer([_draft_json(d) for d in found])
        data = await json_body(request, {"author", "kind", "of", "text", "anchor", "version", "accept_replies"})
        author = _workspace_author(request) or _draft_author(data)
        kind = data.get("kind", "comment")
        if kind not in DRAFT_KINDS:
            raise ApiError(400, "bad_request", f"kind must be one of {', '.join(DRAFT_KINDS)}")
        # A comment takes text and an optional anchor; a reply, the comment
        # it is about and text; a decision, only the comment.
        fields = {
            "comment": ({"text"}, {"anchor", "version"}),
            "reply": ({"of", "text"}, set()),
            "accept": ({"of"}, {"accept_replies"}),
        }.get(kind, ({"of"}, set()))
        needed, optional = fields
        if not needed <= set(data) - {"author", "kind"} <= needed | optional:
            raise ApiError(400, "bad_request", f"a {kind} draft takes {sorted(needed | optional)}")
        text = _text(data["text"]) if "text" in data else ""
        version = data.get("version")
        if "version" in data:
            if (
                not drive_viewer
                or not _workspace_author(request)
                or data.get("anchor") is None
                or not isinstance(version, str)
                or not _AUTHOR_KEY_RE.fullmatch(version)
            ):
                raise ApiError(400, "bad_request", "version is only for a pin on a displayed Drive version")
            snapshot = await run_in_threadpool(store.get_drive_version, artifact_id, version)
            if snapshot is None:
                raise ApiError(409, "review_unavailable", "the displayed version is not available")
            kind_for_pin = kinds.get(snapshot[0].kind)
        else:
            kind_for_pin = artifact_kind(artifact_id)
        anchor = _anchor(data.get("anchor"), kind_for_pin.pin)
        of_n = _of(data["of"]) if "of" in data else None
        draft = await _adding(
            functools.partial(
                store.add_draft,
                artifact_id,
                key,
                author=author,
                text=text,
                anchor=anchor,
                kind=kind,
                of_n=of_n,
                pin_version=version,
                accept_replies=_reply_boundary(data),
            )
        )
        if draft is None:
            raise _no_artifact()
        return _answer(_draft_json(draft), 201)

    async def drafts_batch(request: Request) -> Response:
        # Accept all: many decisions in one write, so one rate-limited call
        # does it, and either all are made or none.
        artifact_id, key = request.path_params["id"], _author_key(request)
        data = await json_body(request, {"author", "decisions"}, {"decisions"})
        author = _workspace_author(request) or _draft_author(data)
        decisions = _list(data["decisions"], "decisions")
        made = []
        accept_bounds = {}
        for d in decisions:
            if (
                not isinstance(d, dict)
                or not {"kind", "of"} <= d.keys()
                or d["kind"] not in DECISIONS
                or d.keys() - {"kind", "of"} - ({"accept_replies"} if d["kind"] == "accept" else set())
            ):
                raise ApiError(
                    400,
                    "bad_request",
                    f"each decision is {{kind, of}}, kind one of {', '.join(DECISIONS)}",
                )
            n = _of(d["of"])
            boundary = _reply_boundary(d)
            if boundary is not None:
                accept_bounds[n] = boundary
            made.append((d["kind"], n))
        # Two decisions on one comment would answer with a draft the second deleted.
        if len({of for _, of in made}) < len(made):
            raise ApiError(400, "bad_request", "one decision per comment")
        found = await _adding(
            functools.partial(
                store.add_decisions, artifact_id, key, author=author, decisions=made, accept_bounds=accept_bounds
            )
        )
        if found is None:
            raise _no_artifact()
        return _answer([_draft_json(d) for d in found], 201)

    async def drafts_delete(request: Request) -> Response:
        # Undo of Accept all: one write; ids that are not the key's are ignored.
        artifact_id, key = request.path_params["id"], _author_key(request)
        data = await json_body(request, {"ids"}, {"ids"})
        ids = _list(data["ids"], "ids")
        if not all(isinstance(i, str) for i in ids):
            raise ApiError(400, "bad_request", "ids must be draft ids")
        ids = [i for i in ids if _DRAFT_ID_RE.fullmatch(i)]
        if not await run_in_threadpool(store.delete_drafts, artifact_id, key, ids):
            raise _no_artifact()
        return Response(status_code=204)

    async def draft_item(request: Request) -> Response:
        artifact_id, key = request.path_params["id"], _author_key(request)
        draft_id = request.path_params["d"]
        if not _DRAFT_ID_RE.fullmatch(draft_id):
            raise _no_draft()
        if request.method == "DELETE":
            if await run_in_threadpool(store.delete_draft, artifact_id, key, draft_id):
                return Response(status_code=204)
            raise _no_draft()
        data = await json_body(request, {"text"}, {"text"})
        draft = await run_in_threadpool(store.edit_draft, artifact_id, key, draft_id, _text(data["text"]))
        if draft is None:
            raise _no_draft()
        return _answer(_draft_json(draft))

    async def review(request: Request) -> Response:
        artifact_id, key = request.path_params["id"], _author_key(request)
        identity_author = _workspace_author(request)
        required = set() if identity_author else {"author"}
        allowed = {"author", "text", "agent"} | ({"submission", "undo"} if versioned_reviews else set())
        data = await json_body(request, allowed, required, reject_ambiguous=True)
        author = identity_author or _author(data)
        text = _text(data["text"]) if "text" in data else None
        for_agent = _bool(data.get("agent", False), "agent")
        submission = None
        if "submission" in data:
            identity = getattr(request.state, "workspace_identity", None)
            if identity is None:
                raise _no_artifact()
            try:
                submission = ReviewSubmission.parse(identity.subject, data["submission"])
            except ValueError:
                raise ApiError(400, "bad_request", "Invalid review submission.") from None
            if submission.closing:
                if for_agent:
                    raise ApiError(400, "bad_request", "Finishing a review cannot request edits.")
                if read_only:
                    raise ApiError(503, "drive_read_only", "Google Drive writes are paused.")
        staged = _bool(data.get("undo", False), "undo")
        if staged and (submission is None or not submission.closing):
            raise ApiError(400, "bad_request", "Undo is available for closing reviews.")
        try:
            if staged:
                finishing = await run_in_threadpool(
                    store.schedule_review_finish,
                    artifact_id,
                    key,
                    author=author,
                    text=text,
                    submission=submission,
                )
                return _answer(finishing, 202)
            made = await run_in_threadpool(
                store.publish,
                artifact_id,
                key,
                author=author,
                text=text,
                for_agent=for_agent,
                submission=submission,
            )
        except SubmissionUnavailable:
            raise ApiError(404, "review_unavailable", "Review or version not available.") from None
        except SubmissionConflict:
            raise ApiError(409, "review_conflict", "This review is already closed or the submission changed.") from None
        except DraftReviewChanged:
            raise ApiError(409, "draft_review_changed", "The agent has since replied.") from None
        except NothingToPublish:
            raise ApiError(400, "bad_request", "no drafts and no text to publish") from None
        except TooManyComments:
            raise ApiError(409, "too_many_comments", "this file has the most comments it can hold") from None
        except TooManyReplies:
            raise _too_many_replies() from None
        if made is None:
            raise _no_artifact()
        return _answer([_json(c) for c in made], 201)

    async def review_finish_item(request: Request) -> Response:
        if not versioned_reviews or getattr(request.state, "workspace_identity", None) is None:
            raise _no_artifact()
        artifact_id, request_id = request.path_params["id"], request.path_params["request_id"]
        key = _author_key(request)
        if request.method == "GET":
            found = await run_in_threadpool(store.review_finish, artifact_id, key, request_id)
            if found is None:
                raise _no_artifact()
            return _answer(found)
        try:
            canceled = await run_in_threadpool(store.undo_review_finish, artifact_id, key, request_id)
        except SubmissionUnavailable:
            raise _no_artifact() from None
        except SubmissionConflict:
            raise ApiError(409, "review_conflict", "This review's Undo time has ended.") from None
        return _answer(canceled)

    async def reopen_review(request: Request) -> Response:
        identity = getattr(request.state, "workspace_identity", None)
        if not versioned_reviews or identity is None:
            raise _no_artifact()
        if read_only:
            raise ApiError(503, "drive_read_only", "Google Drive writes are paused.")
        data = await json_body(request, {"closure"}, {"closure"})
        closure = data["closure"]
        if not isinstance(closure, str) or not _AUTHOR_KEY_RE.fullmatch(closure):
            raise ApiError(400, "bad_request", "Expected a review closure.")
        try:
            await run_in_threadpool(store.reopen_review, request.path_params["id"], identity.subject, closure)
        except SubmissionUnavailable:
            raise _no_artifact() from None
        except SubmissionConflict:
            raise ApiError(409, "review_conflict", "This review's closing round changed.") from None
        return _answer({"state": "reopened"})

    async def owner_list(request: Request) -> Response:
        agent = require_agent(store, request)
        artifact_id = request.path_params["id"]
        owner = await item_owner(store, agent, "artifact", artifact_id)
        if request.method == "POST":
            data = await json_body(request, {"text", "anchor"}, {"text"})
            text = _text(data["text"])
            try:
                comment = await run_in_threadpool(
                    functools.partial(
                        store.agent_comment,
                        artifact_id,
                        text,
                        data.get("anchor"),
                        owner=owner,
                        validate_anchor=_anchor,
                    )
                )
            except TooManyComments:
                raise ApiError(409, "too_many_comments", "this file has the most comments it can hold") from None
            if comment is None:
                raise _no_artifact()
            return _answer(_json(comment), 201)
        found = await run_in_threadpool(store.comments, artifact_id, owner=owner)
        if found is None:
            raise _no_artifact()
        updated_at, comments = found
        rows = [_json(c) for c in comments]
        if request.query_params.get("watch") != "1":
            return _updated(_answer(rows), updated_at)

        def pending_reviews() -> dict:
            with store._conn() as db:
                db.execute("BEGIN")
                closure = pending_closures(db, agent, artifact_id=artifact_id).get(artifact_id)
                notes = pending_notes(db, agent, artifact_id=artifact_id).get(artifact_id)
                return {"review_closure": closure} | ({"review_notes": notes} if notes is not None else {})

        review = await run_in_threadpool(pending_reviews) if versioned_reviews else {"review_closure": None}
        if await run_in_threadpool(store.archive.holds, "artifact", artifact_id):
            review["archived"] = True
        response = _updated(_answer({"comments": rows} | review), updated_at)
        response.headers["Cache-Control"] = "no-store"
        return response

    async def owner_take(request: Request) -> Response:
        agent = require_agent(store, request)
        owner = await item_owner(store, agent, "artifact", request.path_params["id"])
        taken = await run_in_threadpool(store.take, request.path_params["id"], owner=owner)
        if taken is None:
            raise _no_artifact()
        return _answer([_json(c) for c in taken])

    async def owner_reply(request: Request) -> Response:
        agent = require_agent(store, request)
        artifact_id, n = request.path_params["id"], _number(request)
        data = await json_body(request, {"text", "state"}, {"text"})
        text = _text(data["text"])
        state = data.get("state", "done")
        if state not in ANSWERED:
            raise ApiError(400, "bad_request", f"state must be one of {', '.join(ANSWERED)}")
        owner = await item_owner(store, agent, "artifact", artifact_id)
        try:
            comment = await run_in_threadpool(
                functools.partial(store.agent_reply, artifact_id, n, text, state, owner=owner)
            )
        except TooManyReplies:
            raise _too_many_replies() from None
        if comment is None:
            raise _no_comment()
        return _answer(_json(comment), 201)

    async def owner_item(request: Request) -> Response:
        agent = require_agent(store, request)
        artifact_id, n = request.path_params["id"], _number(request)
        owner = await item_owner(store, agent, "artifact", artifact_id)
        if request.method == "DELETE":
            if await run_in_threadpool(store.delete_comment, artifact_id, n, owner=owner):
                return Response(status_code=204)
            raise _no_comment()
        data = await json_body(request, {"resolved"}, {"resolved"})
        comment = await run_in_threadpool(store.resolve_comment, artifact_id, n, _bool(data["resolved"]), owner=owner)
        if comment is None:
            raise _no_comment()
        return _answer(_json(comment))

    async def owner_drafts(request: Request) -> Response:
        agent = require_agent(store, request)
        owner = await item_owner(store, agent, "artifact", request.path_params["id"])
        if await run_in_threadpool(store.drop_drafts, request.path_params["id"], owner=owner):
            return Response(status_code=204)
        raise _no_artifact()

    async def published_item(request: Request) -> Response:
        # A published comment cannot be changed from the viewer; earlier
        # versions could, so the path answers in JSON like the others.
        response = error(405, "bad_request", "a published comment cannot be changed here")
        response.headers["Allow"] = ""
        response.headers["Cache-Control"] = "no-store"
        return response

    return [
        _route("/a/{id:artifact_id}/comments", public_list, "GET"),
        Route("/a/{id:artifact_id}/comments/{n}", published_item, methods=_ALL_METHODS),
        _route("/a/{id:artifact_id}/drafts", drafts, "GET", "POST"),
        # Before drafts/{d}: the first route with a matching path answers.
        _route("/a/{id:artifact_id}/drafts/batch", drafts_batch, "POST"),
        _route("/a/{id:artifact_id}/drafts/delete", drafts_delete, "POST"),
        _route("/a/{id:artifact_id}/drafts/{d}", draft_item, "PATCH", "DELETE"),
        _route("/a/{id:artifact_id}/review", review, "POST"),
        _route("/a/{id:artifact_id}/review/reopen", reopen_review, "POST"),
        _route("/a/{id:artifact_id}/review/finish/{request_id:artifact_id}", review_finish_item, "GET", "DELETE"),
        _route("/p/{id:artifact_id}/summary", project_summary, "GET"),
        _route("/api/v1/artifacts/{id:artifact_id}/comments", owner_list, "GET", "POST"),
        _route("/api/v1/artifacts/{id:artifact_id}/comments/{n}", owner_item, "PATCH", "DELETE"),
        _route("/api/v1/artifacts/{id:artifact_id}/comments/{n}/reply", owner_reply, "POST"),
        _route("/api/v1/artifacts/{id:artifact_id}/take", owner_take, "POST"),
        _route("/api/v1/artifacts/{id:artifact_id}/drafts", owner_drafts, "DELETE"),
    ]


async def _adding(add: Callable[[], object]) -> object:
    """Run a store call that adds drafts, its refusals as API errors."""
    try:
        return await run_in_threadpool(add)
    except TooManyDrafts:
        raise ApiError(409, "too_many_drafts", "there are too many drafts on this file") from None
    except NoSuchComment:
        raise _no_comment() from None
    except DraftReviewChanged:
        raise ApiError(409, "draft_review_changed", "The agent has since replied.") from None
    except DraftRefused as e:
        raise ApiError(400, "bad_request", str(e)) from None


def _route(path: str, handler: Callable[[Request], Awaitable[Response]], *methods: str) -> Route:
    """A route taking exactly ``methods``: no implicit HEAD, which would run a
    GET's read marking or a POST's body. Every answer, errors and 405 too, is
    JSON with Cache-Control: no-store."""

    async def endpoint(request: Request) -> Response:
        if request.method not in methods:
            allow = ", ".join(methods)
            response = error(405, "bad_request", f"use {allow}")
            response.headers["Allow"] = allow
        else:
            try:
                response = await handler(request)
            except ApiError as e:
                response = await on_api_error(request, e)
        response.headers["Cache-Control"] = "no-store"
        return response

    return Route(path, endpoint, methods=_ALL_METHODS)


def _json(c: Comment) -> dict:
    return {
        **({"by_agent": True} if c.by_agent else {}),
        "n": c.n,
        "author": c.author,
        "text": c.text,
        "anchor": json.loads(c.anchor) if c.anchor else None,
        "created_at": iso(c.created_at),
        "resolved": c.resolved_at is not None,
        "before_replace": c.before_replace,
        "mine": c.mine,
        "agent": c.agent,
        "approved_by": c.approved_by,
        "rejected_by": c.rejected_by,
        "replies": [_reply_json(r) for r in c.replies],
    }


def _reply_json(r: Reply) -> dict:
    return {
        "author": r.author,
        "text": r.text,
        "created_at": iso(r.created_at),
        "mine": r.mine,
        "agent": r.by_agent,
    }


def _draft_json(d: Draft) -> dict:
    result = {
        "id": d.id,
        "kind": d.kind,
        "of": d.of_n,
        "author": d.author or None,
        # A decision has no text.
        "text": d.text if d.kind in ("comment", "reply") else None,
        "anchor": json.loads(d.anchor) if d.anchor else None,
        "created_at": iso(d.created_at),
        "updated_at": iso(d.updated_at),
    }
    if d.pin_version is not None:
        result["version"] = d.pin_version
    if d.accept_replies is not None:
        result["accept_replies"] = d.accept_replies
    return result


def _updated(response: Response, updated_at: float) -> Response:
    """Tell the viewer when the file was last uploaded, so it sees a replace."""
    response.headers["X-Artifact-Updated"] = iso(updated_at) or ""
    return response


def _answer(content: object, status: int = 200) -> JSONResponse:
    return JSONResponse(content, status_code=status)


def _author_key(request: Request, *, required: bool = True) -> str | None:
    """The SHA-256 of the X-Author-Key header; 400 if required and missing
    or malformed, else None."""
    identity = getattr(request.state, "workspace_identity", None)
    if identity is not None:
        subject = b"workspace-google-sub\0" + identity.subject.encode("utf-8")
        return hashlib.sha256(subject).hexdigest()
    key = request.headers.get("x-author-key", "")
    if _AUTHOR_KEY_RE.fullmatch(key):
        return hashlib.sha256(key.encode()).hexdigest()
    if required:
        raise ApiError(400, "bad_request", "X-Author-Key must be 22 URL-safe base64 characters")
    return None


def _no_artifact() -> ApiError:
    return ApiError(404, "not_found", "no such artifact")


def _no_comment() -> ApiError:
    return ApiError(404, "not_found", "no such comment")


def _no_draft() -> ApiError:
    return ApiError(404, "not_found", "no such draft")


def _too_many_replies() -> ApiError:
    return ApiError(409, "too_many_replies", "this comment has the most replies it can hold")


def _list(v: object, field: str) -> list:
    """A non-empty list of at most MAX_BATCH items."""
    if not isinstance(v, list) or not 0 < len(v) <= MAX_BATCH:
        raise ApiError(400, "bad_request", f"{field} must be a list of 1 to {MAX_BATCH} items")
    return v


def _reply_boundary(data: dict) -> int | None:
    if "accept_replies" not in data:
        return None
    value = data["accept_replies"]
    if type(value) is not int or not 0 <= value <= 2**31 - 1:
        raise ApiError(400, "bad_request", "invalid accept reply count")
    return value


def _of(v: object) -> int:
    """The number of the comment a reply or a decision is about."""
    if isinstance(v, bool) or not isinstance(v, int):
        raise ApiError(400, "bad_request", "of must be a comment number")
    if not 0 < v < 10**9:
        raise _no_comment()
    return v


def _number(request: Request) -> int:
    n = request.path_params["n"]
    if not _N_RE.fullmatch(n):
        raise _no_comment()
    return int(n)


def _string(v: object, field: str, at_most: int) -> str:
    """A string without control characters, trimmed, at most ``at_most``
    code points."""
    if not isinstance(v, str) or _REFUSED.search(v):
        raise ApiError(400, "bad_request", f"{field} must be text without control characters")
    v = v.strip()
    if len(v) > at_most:
        raise ApiError(400, "bad_request", f"{field} is longer than {at_most} characters")
    return v


def one_line(v: object, field: str, at_most: int) -> str:
    """Like _string, on one line."""
    if isinstance(v, str) and _LINE_BREAKS.search(v):
        raise ApiError(400, "bad_request", f"{field} must be one line")
    return _string(v, field, at_most)


def _workspace_author(request: Request) -> str | None:
    identity = getattr(request.state, "workspace_identity", None)
    if identity is None:
        return None
    for candidate in (identity.name, identity.email, "Workspace user"):
        name = unicodedata.normalize("NFC", candidate)
        name = _REFUSED.sub(" ", name)
        name = _LINE_BREAKS.sub(" ", name)
        name = re.sub(r"[\u200e\u200f\u061c\u200b-\u200d\u2060\ufeff]", "", name)
        name = " ".join(name.split())[:MAX_AUTHOR].strip()
        if name:
            return name
    return "Workspace user"


def _draft_author(data: dict) -> str:
    # Explicit null is a provisional author; omission remains anonymous.
    return "" if "author" in data and data["author"] is None else _author(data)


def _author(data: dict) -> str:
    return one_line(data.get("author", ""), "author", MAX_AUTHOR) or "anonymous"


def _text(v: object) -> str:
    text = _string(v, "text", MAX_TEXT)
    if not text:
        raise ApiError(400, "bad_request", "text is empty")
    return text


def _bool(v: object, field: str = "resolved") -> bool:
    if not isinstance(v, bool):
        raise ApiError(400, "bad_request", f"{field} must be true or false")
    return v


def _fraction(v: object, field: str) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or not 0 <= v <= 1:
        raise ApiError(400, "bad_request", f"{field} must be a number from 0 to 1")
    return float(v)


def _anchor(v: object, pin: str | None) -> str | None:
    """The anchor as stored JSON, rebuilt from its checked fields; None for
    the whole file."""
    if v is None:
        return None
    if pin is None:
        raise ApiError(400, "bad_request", "comments on this file type take no anchor")
    fields = {
        "point": {"type", "x", "y"},
        "element": {"type", "selector", "text", "x", "y", "width"},
    }
    optional = {"point": {"spot", "box", "pic"}, "element": {"screen", "hash", "spot", "box", "pic"}}
    if not isinstance(v, dict) or v.get("type") != pin or not fields[pin] <= set(v) <= fields[pin] | optional[pin]:
        raise ApiError(400, "bad_request", f"anchor must be null or {sorted(fields[pin])} of type {pin!r}")
    anchor: dict = {
        "type": pin,
        "x": _fraction(v["x"], "anchor.x"),
        "y": _fraction(v["y"], "anchor.y"),
    }
    if pin == "element":
        width = v["width"]
        if isinstance(width, bool) or not isinstance(width, int) or not 0 < width <= MAX_WIDTH:
            raise ApiError(400, "bad_request", "anchor.width must be a whole number of pixels")
        anchor |= {
            "selector": one_line(v["selector"], "anchor.selector", MAX_SELECTOR),
            "text": one_line(v["text"], "anchor.text", MAX_ANCHOR_TEXT),
            "width": width,
        }
        if "screen" in v:
            screen = one_line(v["screen"], "anchor.screen", MAX_SCREEN)
            if screen:
                anchor["screen"] = screen
        if "hash" in v:
            h = one_line(v["hash"], "anchor.hash", MAX_HASH)
            # As a browser reports it: "#" and printable ASCII ("#" alone is
            # the page with no hash, its start screen).
            if h and not _HASH_RE.fullmatch(h):
                raise ApiError(400, "bad_request", "anchor.hash must be # and printable ASCII")
            if h:
                anchor["hash"] = h
    if "spot" in v:
        anchor["spot"] = _spot(v["spot"])
    if "pic" in v:
        if not isinstance(v["pic"], str) or not _PIC_RE.fullmatch(v["pic"]):
            raise ApiError(400, "bad_request", "anchor.pic must be WxH:16 hex digits")
        anchor["pic"] = v["pic"]
    if "box" in v:
        box = v["box"]
        if (
            not isinstance(box, list)
            or len(box) != 3
            or not all(isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= MAX_BOX for n in box)
            or box[2] == 0
        ):
            raise ApiError(400, "bad_request", f"anchor.box must be [left, top, side], whole numbers up to {MAX_BOX}")
        # Where the spot is in the picture: with them, and inside it.
        if "spot" not in anchor or "pic" not in anchor:
            raise ApiError(400, "bad_request", "anchor.box comes with anchor.spot and anchor.pic")
        w, h = (int(n) for n in anchor["pic"].split(":")[0].split("x"))
        if box[0] + box[2] > w or box[1] + box[2] > h:
            raise ApiError(400, "bad_request", "anchor.box must be inside the picture of anchor.pic")
        anchor["box"] = box
    return json.dumps(anchor)


def _spot(v: object) -> str:
    """A picture of a pin's spot (static/spots.js): a data URL of a WebP, JPEG
    or PNG image of at most MAX_SPOT characters, its bytes those of that type."""
    m = _SPOT_RE.fullmatch(v) if isinstance(v, str) and len(v) <= MAX_SPOT else None
    if m is None:
        raise ApiError(400, "bad_request", f"anchor.spot must be an image data: URL of at most {MAX_SPOT} characters")
    try:
        data = base64.b64decode(m["data"], validate=True)
    except binascii.Error:
        raise ApiError(400, "bad_request", "anchor.spot must be base64") from None
    kind = m["kind"]
    if not (
        (kind == "webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or (kind == "jpeg" and data[:3] == b"\xff\xd8\xff")
        or (kind == "png" and data[:8] == b"\x89PNG\r\n\x1a\n")
    ):
        raise ApiError(400, "bad_request", "anchor.spot is not the image it says")
    return v
