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
(`expires_at` is `null`). When it ends, the file goes to the archive by itself.

## The archive, and deletion

When a person asks to remove, hide or clean up something, put it in the archive:
`archive <id>`, or `project-archive <pid>` for a project with its files. It leaves
the lists and becomes read only; the link keeps opening for the same people, and
versions and comments stay. Say what you put away, and that the links still work
and it can be brought back. `restore <id>` and `project-restore <pid>` do that,
when the person asks; a file returns to its project. `list --archived` and
`projects --archived` show what is there.

- Never put away or bring back what the person did not name or describe.
- `archived` as an error: the file or its project is in the archive, so it takes
  no version, comment or reply. Do not upload a copy instead: ask whether to
  bring it back. `project_archived`: the same, and only the project as a whole can
  be brought back.
- The archive frees no space on a server without Google Drive.
- "this service has no archive", or `bad_request` from `archive`: the service is
  older. Say so, and do not delete instead.

`delete` and `project-delete` are for good: the link, the comments and the
versions go, and a file kept in Google Drive is erased there too, past Google's
trash. Nobody can bring it back. Delete only what the person asked to delete in
so many words; when the request could mean the archive, use the archive.

## The shared folder and the person's own

With Google Drive behind the service a person may have two places for files: the
folder shared by everyone and one of their own. Who opens what is set in Google
Drive. `me` shows `places`: the `default`, and `own_folder_url`, `null` without an
own folder. `place` in the JSON of a file or project is `shared` or `own`.

- Upload without `--place` unless the person named one: the file goes where they
  chose by default, and a file of a project always to its project's place. Say
  in the answer where it is when that is their own folder, since other people
  need access in Google Drive before the link opens for them. When the default is
  `shared` and the content is plainly not for everybody (pay, health, a person's
  private matters), ask before the upload.
- `place_required`: the person wants to be asked. Ask in one question which of the
  two it is for this file or job, then repeat with `--place`. When they say it is
  for good, record it: `default-place shared|own|ask`.
- `no_own_folder`: only the person can add the folder, in their account
  (`account_url` in the answer). Do not upload to the shared folder instead
  without asking: more people would see the file.
- Move something (`move <id> own`, `project-move <pid> shared`) only when the
  person asks for that item. A move to `shared` lets everyone with access to the
  shared folder open it with its earlier versions and comments: say so first
  unless they already know. Links, versions and comments stay.
- `shared_directly` in the answer to a move to `own`: with `true` tell the person
  that some people were given access to it directly and can still open it, and
  that this is changed in Google Drive; with `null` that Google did not say.
- `storage_unavailable` or `storage_conflict` after a move: the service finishes or
  drops it within some minutes. Read `place` again then, and do not delete or
  upload a second copy meanwhile.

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
standalone; its lifetime then starts, unless it is kept in Google Drive. Workspace Drive
moves within the shared folder require managed folders with equivalent access in
the same configured My Drive root. A file put into a project of the
[other place](#the-shared-folder-and-the-persons-own) moves there too, and in the
person's own folder each project can be shared with other people: in both cases
the people who can open the file change, so do it only when they asked for it.
Files with captured review evidence or a review Doc stay in projects.
For an unresolved move, retry the identical `set`, or wait: after five minutes the
service finishes or drops it itself. Discussion and Doc history remain with the
original artifact.

## Browser extension

A person who asks how to publish a screenshot of a browser tab, or how to
install or connect the Agent Artifacts extension, sets it up themselves; the
agent explains, in the person's language. It needs an account on this
service with at least one agent connected to it, and Chrome, or Firefox 142
or later.

1. **Get it.** The account page's **Extensions**, then **Set up the
   extension**, has the **Get the extension** link, these steps and this server's address
   with **Copy**; it shows only when the service sets `AA_EXTENSION_URL`.
   Otherwise the [extension's page](https://aadegtyarev.github.io/agent-artifacts/)
   leads to the packages.
   Chrome: the [Chrome Web Store](https://chromewebstore.google.com/detail/agent-artifacts/kbfakenndogbafdlckfleadnplfpmfpl);
   it connects to a service of version 0.13.1 or later. For an older one, take
   `agent-artifacts-chrome-X.Y.Z.zip` of a release, not the `store-chrome` one,
   unzip it into a folder of its own and keep the folder, open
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
