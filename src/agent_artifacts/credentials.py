"""Agent key format and storage. Browser credentials use a separate namespace."""

import hashlib
import re
import secrets

# Not starting with a dot: "." and ".." would never reach the app in a URL.
NAME_RE = r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}"
# NAME_RE for the browser to check in Create key and Connect an agent?, where
# whitespace may also pass (see browser_agent_name); the field's maxlength
# holds the length. An HTML pattern compiles with the v flag, so "-" is
# escaped inside a class.
BROWSER_NAME_PATTERN = r"\s*[A-Za-z0-9_\-][A-Za-z0-9_.\-\s]*"
_REVOKED_PREFIX = "revoked:"


def browser_agent_name(value: str) -> str:
    """A name typed into a browser form: trimmed of whitespace, then each run
    of whitespace, with the hyphens touching it, one hyphen ("Claude - Code
    Work" becomes Claude-Code-Work, "a -- b" a-b). Hyphens without whitespace,
    dots and underscores stay as typed ("a--b"), so a name that NAME_RE already
    takes is unchanged; NAME_RE still decides. Only Create key and Connect an
    agent? do this. The API, CLI, admin and invites take the name as it is: it
    is an identifier, compared exactly."""
    # The lookbehind starts a match only where a hyphen run starts, so a long
    # run of hyphens alone is not rescanned from each of its hyphens.
    # U+FEFF is whitespace to the browser's pattern but not to Python: treat
    # it as a space, or the browser would pass a name the server refuses.
    return re.sub(r"(?<!-)-*\s[\s-]*", "-", value.replace("\ufeff", " ").strip())


def new_key() -> str:
    return "aa_" + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def revoked_key_marker() -> str:
    # Not a SHA-256 hex digest; cannot authenticate as an agent key, even on
    # older builds. The marker is unique so it fits agents.key_hash UNIQUE.
    return _REVOKED_PREFIX + secrets.token_hex(32)


def is_revoked(key_hash: str) -> bool:
    return key_hash.startswith(_REVOKED_PREFIX)
