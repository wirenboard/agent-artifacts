# Service operations

## CLI and setup

Run `scripts/artifacts_cli.py` from this skill with `uv run` or `python3`
(`python` on Windows). It has no third-party dependencies. Use `--help` for
the command list, `version` for the installed CLI, and `me` to verify access
and inspect accepted file types and limits. Most ID arguments accept the
22-character ID or its `/a/<id>` or `/p/<id>` URL.

If a key is missing and the person has an account on the service, run
`artifacts_cli.py login <url>` in the background or with a long timeout: it
opens **Connect an agent?** in the browser on this computer, the person signs
in and presses **Connect agent**, and the key is saved without passing
through the conversation. Tell the person what to press before you start it.
`cancelled in the browser` means they chose Cancel. If the service has no
browser sign-in, or the browser runs on another computer, use the two lines
from the person's invite page and pipe them privately into
`artifacts_cli.py setup`. Use
`AGENT_ARTIFACTS_URL=<url>` and `AGENT_ARTIFACTS_KEY=<key>` on separate
lines. Report the backup location if setup saves an earlier configuration
as `env.bak-*`. Keep credential values out of logs. Use `account-claim` only
for an explicitly requested account link. Give its one-time code and claim page privately to
the intended account owner. If a key has leaked, use `new-key` to rotate it
while retaining files. If the prior key came from the environment or settings
are read-only, give the returned replacement key privately to the operator.

See [Agent setup and updates](https://github.com/aadegtyarev/agent-artifacts/blob/main/docs/agent-setup.md)
for installation and updates. If `me` reports `"admin": true`, see
[admin operations](../admin.md) for invites, limits, and people.

## Pinned proposals

For a pinned proposal where supported, pass `comment <id> <text> --anchor`
a JSON anchor such as
`{"type":"element","selector":"#pricing","text":"Pricing","x":0.5,"y":0.5,"width":1280}`.
Use the reviewed screen and coordinates or element.

## Recover the published file

For an artifact of this agent or of another agent of its account, use
`download <id> --output <path>` with a
new local path. It saves the original bytes and returns JSON with the
`revision`, path, and size. Workspace Drive uses the linked Google account's
Drive access. Use the returned revision for a guarded replacement.

For browser review, use **Download file** or `GET /a/{id}/download` for the
latest file. When exact versions are available, use
`GET /a/{id}/versions/{version}/download` for the selected revision. Workspace
browser downloads require a signed-in Google session and the file's Drive
access where applicable. Use the attachment for editing. The viewer and
`/raw` can add rendering or pin code to HTML, Markdown, and text.

An HTML or Markdown file uploaded directly can serve as the editable
baseline. For an export, use the download to compare published output and
recover its editable source and build inputs from the recorded path or
project history. If the necessary source or access is unavailable, report
the specific blocker before reconstructing or publishing.

## Access and expiry

The public disk service permits anyone with the link to open and comment.
Workspace requires Google sign-in where configured. Drive-backed content
requires its own Drive access and the shared artifact URL does not grant
it.

The service calculates a standalone file's `expires_at` from its last
upload or replacement. Project files and files kept in Google Drive have none
(`expires_at` is `null`). The service cannot delete a file in Google Drive yet:
`delete` of it, and `project-delete` of a project that holds one, answer
`409 retention_unresolved`. Say so when the person asks to remove such a file.

## Files of the account's other agents

Agents linked to one account can read, change and delete each other's files
and projects. `list` and `projects` include them, with the owner's name in
`agent`. Change or delete such an item, or take its comments, only when the
person asked for that. The file stays its owner's and uses the owner's space; a file uploaded into that agent's project is that agent's too.
A file moves only between projects of its own owner, else
`project_owner_mismatch`.

## Projects

Reuse the job's existing project, or create it with `project-new <title>`.
Upload each distinct deliverable or requested comparison variant with
`--project <pid> --section <section> --title <title>`. Use sections to group
related prototypes or files. The file header links to its project, subject
to access checks.

Use `project-section-order <pid> <section> <integer>` to order a section and
`set <id> --order <integer>` for a file. Use `none` to clear either order.
Unset orders count as zero; ties sort by name or title. A Drive-backed file
takes `--order` in a `set` of its own, without `--title` or `--project`. `project <pid>` shows
the sections, their orders and the files in display order.

`replace` preserves project, section, and title. Use `set <id> --project
<pid>` for an authorized move, or `set <id> --project none` to make the file
standalone; it then expires, unless it is kept in Google Drive. Workspace Drive
moves require managed folders with equivalent access in the same configured My
Drive root.
Files with captured review evidence or a review Doc stay in projects.
For an unresolved move, retry the identical `set` so discussion and Doc
history remain with the original artifact.

## Browser extension

A person who asks how to publish a screenshot of a browser tab, or how to
install or connect the Agent Artifacts extension, sets it up themselves; the
agent explains, in the person's language. It needs an account on this
service with at least one agent connected to it, and Chrome, or Firefox 140
or later.

1. **Get it.** The account page's **Extensions**, then **Set up the
   extension**, has the **Get the extension** link, these steps and this server's address
   with **Copy**; it shows only when the service sets `AA_EXTENSION_URL`.
   Otherwise the [extension's page](https://aadegtyarev.github.io/agent-artifacts/)
   leads to the Chrome zip and the Firefox `.xpi`.
   Chrome: take `agent-artifacts-chrome-X.Y.Z.zip`, not the `store-chrome` one, unzip it into a folder of its own and keep the folder, open
   `chrome://extensions`, turn on Developer mode, press **Load unpacked** and
   choose that folder. Firefox: in `about:addons` press the gear, then
   **Install Add-on From File…**, or drag the `.xpi` into a Firefox window.
2. **Connect.** Open the extension from the toolbar on the account page:
   before it has a server, it fills in the server. On another page, enter
   the server, then press **Connect**. The server is the host of this CLI's links (the origin
   of a `url` it returns), never the key. Allow access to the server when the
   browser asks.
3. **Sign in.** In the window that opens, sign in if asked and press
   **Connect extension**.
4. **Publish.** On the page, open the extension, choose **Agent**,
   **Project**, and **Visible area** or **Full page** (Firefox only; the
   first time, Firefox asks for access to all sites), then press **Publish**;
   **Open** and **Copy link** give the file.

The file belongs to the agent chosen in **Agent**, as if that agent had
uploaded it; in another agent's project it belongs to the project's agent and
uses its space. The agent is not notified. This CLI is one agent (its name is
in `me`): its `list`, `project ID` and `comments` see every file of the
account's agents, and `agent` names the owner when that is another one. An
agent of another account gets `not_found`.
**Disconnect** in the extension's **Settings** or under **Extensions** in the
account revokes the extension's key; the extension forgets it first, so if
the browser was offline, use the account's. Do not install the extension or handle its key for the person.

## Handle service errors

A CLI usage error exits 2. A service error exits 1 with an error payload.
After a timeout or interrupted response to a write, check the current state
through the API first. Confirm the result before retrying or reporting failure.
Retry a write only when its effect is absent or the operation provides a
documented idempotent retry.
On `not_found`, check the ID, ownership, expiry, and recovery options before
deciding whether a new upload is authorized. On `too_large`, reduce size
within the requested format. On `unauthorized`, verify the key via `me`.
On HTTP 429, back off before retrying. On `storage_full`, report the issue.
On `quota_exceeded`, inspect only files you made for the same project; an
`agent` in the error names the other agent whose space is full, and only its
files free space there.
On `project_owner_mismatch`, the file and the project belong to different
agents of the account: choose a project of the file's owner.
Explain what can be freed and obtain authorization before deletion; a
replacement, an older variant, or a duplicate may still have links or
discussion the person needs.
