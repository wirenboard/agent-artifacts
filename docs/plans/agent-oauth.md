# Agent sign-in through the browser (OAuth)

Status: built; the contract is in
[contract.md](../contract.md#connecting-an-agent-from-the-browser-optional).

## Why

An installation with accounts already lets every person sign in and create
agent keys on the account page. Today the person copies **Copy setup** from
`/account` and pastes it into the agent, so the key passes through the chat
or the clipboard. Instead, the agent's CLI opens the browser, the person
signs in and presses one button, and the CLI receives the key itself.

The flow is the standard OAuth 2.0 authorization code grant with PKCE for
native apps (RFC 6749, RFC 7636, RFC 8252), so other OAuth clients (a
credential manager, another agent's helper) work without service-specific
code.

## Scenario

1. `artifacts_cli.py login <url>` starts a listener on
   `http://127.0.0.1:<free port>/callback` and opens
   `/oauth/authorize?response_type=code&client_id=artifacts-cli&redirect_uri=…&state=…&code_challenge=…&code_challenge_method=S256`.
2. The service checks the request and keeps it in a short-lived browser
   cookie, then opens **Connect an agent?** at `/account/agents/connect`.
   Without a session, the person signs in first and returns there: with
   Google on a Workspace installation; without Google, the browser must
   already be linked to the account (otherwise the page sends it home).
3. The page names the signed-in account and a prefilled, editable agent name.
   **Connect agent** sends the browser to the CLI's address with a one-time
   code; **Cancel** sends `error=access_denied`.
4. The CLI exchanges the code and its PKCE verifier at `POST /oauth/token`,
   checks the key with `GET /api/v1/me` and saves it like `setup`, keeping a
   different earlier key in `env.bak-*`. The key is never printed.
5. Any client can revoke a key at `POST /oauth/revoke`; the person can also
   revoke it under **Agent keys**.

Installations without accounts are unchanged: the `/oauth` paths answer
`404`, and `login` says so at once and points to `setup`. Invites, `setup`,
`new-key` and `account-claim` work as before.

## Contract

- Enabled only with `AA_ACCOUNTS=1`. Works with and without Google sign-in.
- `redirect_uri` must be `http://127.0.0.1:<port><path>`: loopback IPv4
  literal, port 1024–65535, an absolute path of safe characters, no query,
  fragment or user info. Any port is accepted (RFC 8252 §7.3). An invalid
  `client_id` or `redirect_uri` shows an error page and never redirects. Other
  request errors redirect with `error=invalid_request` and the `state`.
- `client_id` is a public client name (`[A-Za-z0-9._-]{1,64}`), no secret.
  PKCE `S256` is required; `plain` is refused. `state` is required (1–512
  printable ASCII) and returned unchanged.
- The authorization request is not stored on the server before consent: an
  unauthenticated GET writes nothing to the database. It lives in a `__Host-`
  cookie (HTTP-only, `SameSite=Lax`, 10 minutes). A newer request replaces it.
- The consent form carries a proof bound to that cookie, so a stale page
  cannot approve a newer request. Its CSP allows form submission only to the
  service and to the request's exact loopback origin.
- **Connect agent** checks the name now and again at the exchange. The code is
  256 random bits, single use, valid 2 minutes, kept only as a hash in the
  service process memory (the service runs one process; a restart cancels
  pending codes and the client retries). At most 5 codes of one account and
  1000 in all wait at a time. No key exists until the exchange.
- `POST /oauth/token` (form-encoded, at most 4 KB):
  - `authorization_code`: `code`, `redirect_uri`, `client_id` and
    `code_verifier` must match the consent. In one transaction it creates the
    agent, links it to the account that consented and returns
    `{"access_token": key, "token_type": "Bearer", "refresh_token": key,
    "expires_in": 86400, "agent": name}`.
  - `refresh_token`: returns the same key as `access_token` while it is
    active. A revoked or unknown key answers `400 invalid_grant`, which a
    client treats as "sign in again".
  - The key is the only credential; it is not rotated by refresh. Answers are
    `no-store`. Errors follow RFC 6749 §5.2.
- `POST /oauth/revoke` (RFC 7009): `token=<key>` revokes a non-admin key;
  files and projects stay. Always `200`.
- Keys issued this way are ordinary account agent keys: never admin, listed
  under **Agent keys**, revocable there.

## Interface

One new page, **Connect an agent?**, in the `.join` column of the account
entry pages. It shows the signed-in email (or "this account" without Google),
an agent name field (prefilled like **Create key**), **Connect agent**
(primary) and **Cancel** (plain). An expired or missing request shows the
message page with what to do. Reuses the account form, field and buttons; no
new component.

## Tests

- Unit and route tests: request validation and error routing, cookie handling,
  consent proof, deny, name conflicts at consent and exchange, PKCE, code
  reuse and expiry, redirect_uri/client_id mismatch, refresh and revoke,
  Workspace and device modes, raw origin, no accounts.
- CLI: `login` against a real server in device mode: connect, a wrong
  `state` ignored, a second login keeps the earlier key in a backup, Cancel,
  a service without accounts, no address.
- Browser: the consent page at 380 and 1280 px, light and dark, default and
  enlarged Text, keyboard order and focus.
