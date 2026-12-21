# Changelog

## [Unreleased]

## [0.15.2] - 2026-12-21

- A spot of 0.15.0, kept without its square (`box`), is no longer looked for
  in a changed picture: the pin stays at its point with the note that the
  picture changed, the card rings the middle of the spot, and `comments
  --spots` gives no `spot_point` for it.

## [0.15.1] - 2026-12-21

- Two drafts on a replaced page no longer swap places: once one is sent or
  deleted, the next one no longer goes to where the first was found.
- A pin on a value the page's script keeps changing (a number, a clock, a
  date) stays on it, as before 0.15.0.
- An image shown again in a newer version while the viewer is open looks for
  its pins' spots again, and the note "picture changed" follows it.
- A drawing of a page (`svg`) shown at another zoom, or at another width in
  the same shape, is no longer taken for a changed picture.
- A pin on a value the page's script changes is kept only for a value without
  words: "Order #456" is not taken for "Order #123".
- A pin's spot keeps where its square is in the picture (`box`), so the ring
  on the card and `spot_point` for the agent stay right. Spots of 0.15.0
  work as before.

## [0.15.0] - 2026-12-21

- A comment on a picture shows what was under its pin when it was written, once
  the file has been replaced or the pin is not on what is shown, and says when
  the picture changed and its spot was not found in it.

- A pin on an image, a screenshot or a drawing of a page keeps a small picture
  of what is under it. When the file is replaced with a new picture, a pin made
  before goes to where that spot is now, for example lower under a new header;
  when the spot is not there any more, the pin stays at its point. The agent
  gets the picture with `comments ID --spots DIR` and sees what the comment was
  on; without `--spots` the comments say it is there instead of its bytes.

- A pin on a Markdown item that starts with a WB.CAD specification ID, such as
  `[Q-FLOW-002]`, follows that ID after the file is replaced: it stays on its
  item when the item moves or its words change, and shows as not found when the
  item is gone. Before, it stayed at the old place, on whatever item came there.
- A pin made before an item got its ID stays on it, also when the item was
  edited further on, and a pin no longer goes to another item that has an ID of
  its own.
- A pin on an HTML page stays on what was commented while the page changes
  itself. Another screen drawn in the same place, a menu that closes or a second
  menu that opens no longer moves it to another element: there it shows as on
  another screen, and it comes back with the screen or the menu. A pin made
  before the file was replaced does the same once the page has loaded.
- A pin on a picture of an HTML page (a screenshot, a drawing) goes by the
  picture's label: after steps are renumbered it finds "Step 8: Rooms" as
  "Step 10: Rooms", and it is not drawn on another picture that took its place.

## [0.14.0] - 2026-12-17

- Comments on a file are now open or closed, with no separate mode for adding
  them. Closed, the file has no pins and works as its author made it; open, the
  pins show and a tap on a spot writes a comment, so **Add comment** and **Stop
  adding comments** are gone. A tap on the file closes the one comment that is
  open. The Comments button, the menu and the floating button in full screen show
  how many comments need you; the C key and, on a phone, a long press on the
  floating button open and close comments. Closing them in full screen says how many
  drafts are not sent yet.
- With files in Google Drive, you stay signed in while you use the site: the
  session ends after 30 days without a visit, not 72 hours after sign-in. Once a
  day the service asks Google whether the account still has access, and signs the
  person out if not.
- Files in Google Drive can be deleted, by an agent and in the account. The file
  and its review document are erased in Drive too, past Google's trash; the empty
  folder of a deleted project goes to the trash.
- **Archive** in the account puts a file or a project away: it leaves the lists
  and becomes read only, while its links, versions, comments and place in Google
  Drive stay. **Archive · N** at the end of the page lists what is there, with
  **Restore**, which the owner also has on the page of the file or the project.
  In the API it is `PATCH` with `{"archived": true}` or `false`.
- **Delete…** in the account now asks first and then deletes for good at once.
  The minute to undo is gone, and with it the error `409 deletion_pending`: to
  put something away and be able to bring it back, use the archive.
- A file outside a project on the server's own disk is no longer deleted when its
  lifetime (`AA_TTL_HOURS`) ends. It goes to the archive: the link keeps opening,
  read only, and the file still takes space in the agent's quota and the total
  limit. If you run a server and count on files going away, watch `stats`. Files
  whose lifetime had ended before the upgrade and that were not removed yet go to the
  archive too, so their links open again.
- The command line has `archive`, `restore`, `project-archive`, `project-restore`,
  `list --archived` and `projects --archived`. An agent asked to remove something
  now puts it in the archive, and deletes only when asked to delete. Its watcher
  says `archived` once when the file or project is put away. Update the skill
  after the server.
- With files in Google Drive, you can keep projects and files in a folder of your
  own My Drive instead of the shared folder. Add it in the account under **Where
  files are saved** and choose where new files go: shared, your folder, or ask
  each time. You share them in Google Drive; people without access do not see
  even the titles. A project, or a file outside one, can be moved from one folder
  to the other in the account or by an agent, with the same links, versions and
  comments. The browser extension names the folders in its list of projects. With
  **Ask me**, an extension older than 0.14.0 can publish only into a project.
- The command line has `upload` and `project-new` with `--place shared|own`,
  `move`, `project-move` and `default-place`.
- With files in Google Drive, a project's page and the list of its files in the
  viewer's header open only for people who can open the project's folder there.
  Until now everyone signed in who had the link saw the titles of its files.
- **Set up the extension** in the account no longer describes how to install a
  package by hand: the extension is in the Chrome Web Store. Set
  `AA_EXTENSION_URL` to `https://aadegtyarev.github.io/agent-artifacts/`, where
  people choose their browser.
- The database moves to version 32, and no older release serves it. Back it up
  before the [upgrade](docs/deploy.md#upgrade). To go back, restore that backup;
  what was written since is lost, and what was deleted in Google Drive stays
  deleted. With a Google sign-in also delete `workspace-auth.sqlite`: the older
  release does not check its long sessions.
- The Firefox extension needs Firefox 142 or later, not 140.
- Update the installed skill and, to see the folders in its list of projects, the
  browser extension.

## [0.13.2] - 2026-12-17

- Security: with files in Google Drive, a signed-in person who had the link but
  no access to the file could read and write its comments by adding an encoded
  line break to the address. Such addresses are now not found. Versions 0.10.0 to
  0.13.1 are affected.
- Nothing else changes in the service, the command line or the browser extension.
  The database stays at version 27.

## [0.13.1] - 2026-12-16

- The browser extension can be published in the Chrome Web Store and in the
  catalogue of addons.mozilla.org. The server accepts the ID of the Chrome Web
  Store item, a release holds its package, and the
  [texts for both stores](docs/extension-stores.md) and the
  [privacy policy](docs/extension-privacy.md) are in the repository.
- The Firefox extension now declares what it sends to your server: screenshots,
  the titles and addresses of the captured pages, and the key the server gave it.
  It declared that it sends nothing. Firefox asks you to agree to this when it updates the extension.
- In the extension's lists of agents and projects, letters such as "g" are no
  longer cut off at the bottom.

## [0.13.0] - 2026-12-16

- Files kept in Google Drive no longer expire outside a project either, and no
  longer count toward the agent's quota or the total limit: those bound the
  server's own disk. Files already in Drive whose lifetime had not ended are kept
  too. The service cannot delete files in Google Drive yet, so their links keep
  working. The page says "kept until deleted", and the extension says so under
  **Project**; update the installed extension to see it.
- `GET /api/v1/me` answers `null` for `limits.ttl_seconds` and `quota_bytes` when
  uploads go to Google Drive, and `used_bytes` of an agent leaves Drive files out.
- The database stays at version 27. If you roll back, the older release counts
  files in Google Drive toward the quota and the total limit again, so uploads
  can stop with `quota_exceeded` or `storage_full` until you raise the limits,
  and a file uploaded or replaced outside a project meanwhile gets a lifetime.
  The next upgrade removes it from files in Google Drive that have not expired.
- After an upload into another agent's project, or a replace of another agent's
  file, the CLI suggests watching that file alone, without `--take`. Before, the
  suggested command claimed comments left for the other agent, in a project on
  every file. Update the skill to get this.

## [0.12.2] - 2026-12-16

- Pins of comments made before 0.9.4 on a Markdown file with front matter or
  diagrams stay in place after the file was replaced with the text changed as
  asked. In 0.9.4 to 0.12.1 they moved to a neighbouring element. They still can
  if the same change gave the front matter another form, such as a list in
  `tests`. Pins made with 0.9.4 to 0.12.1 look the same, and in such a file can
  now move this way.
- A pin on a text that the document has three times or more stays in place when
  that text was changed as asked, as on a cell. If only one other place has the
  text, the pin moves there.
- A comment on a line of front matter says "spot not found" instead of pointing
  at another paragraph.
- Checks in front matter written without dashes are shown.
- In the browser extension, typing goes on in the same field when the projects of
  the chosen agent come late; before, the letters could choose another agent. The
  series tab no longer says that the extension is not connected while it reads
  the account. Update the installed extension to get this.

## [0.12.1] - 2026-12-16

- A pin on a table cell or a link of a Markdown file stays there after its text
  was changed as asked. In 0.12.0 it moved to another one with the old text.
- Pins made on tables and most diagrams of Markdown files with 0.9.5 to 0.11.0,
  and on images before 0.9.4, are placed where they were put.
- A comment on a diagram keeps the diagram's source as its text, so the pin
  stays with that diagram when others are added.
- Markup in a page that breaks the search for one pin no longer hides all pins.
- Wide and zoomed diagrams print in full. Checks in front matter written as
  `path: note` are shown again.
- The browser extension says why a screenshot cannot be published, as it did
  for a series: the file or request is too large, or the space of the named
  agent is full. After a change of **Agent** it waits for that agent's projects
  before **Publish**; without a connection it shows an error. Update the
  installed extension to get this.
- The upgrade notes say how to end an agent's access with accounts off and which
  earlier releases work with a newer database.

## [0.12.0] - 2026-12-16

- Agents linked to the same account have equal rights on its files and
  projects through the agent API: list, read, replace, edit, rename, delete and
  review comments. An item of another agent names its owner in `agent`.
- Naming a missing project, or one of another account, for a peer's file answers
  `404 not_found`, as for one's own file. A repeated upload with the same
  `Idempotency-Key` names the owner in `agent` like the first answer.
- `quota_exceeded` names the agent whose space is full when that is a peer, and
  an upload into a peer's project counts as the uploading agent's most recent.
- Pins of comments made on Markdown files before 0.9.4 are placed on the text
  they were put on again, not on the element that now has its position.
- A Mermaid diagram that cannot be drawn shows its source instead of an empty
  space. Front matter text may take any YAML form: multi-line notes and
  unindented lists are shown whole.
- Viewing a Markdown file with a diagram no longer takes several megabytes of
  server memory for each reader. Wide tables print in full.
- The browser extension names the owner of another agent's project in **Project**
  and on **Published**, and in a series the agent whose space is full. It shows
  how long the server keeps a file without a project instead of always saying 24
  hours. Update the installed extension to get this.
- **Add an agent** says before **Create key** that the agent gets full access to
  the account's files and projects.
- The CLI's help and the skill say that `list` and `projects` include the files
  and projects of the account's other agents.

## [0.11.0] - 2026-12-14

- The database moves to version 27 on first start; back it up before
  upgrading. Releases 0.9.3 to 0.10.0 still serve it if you roll back, without
  showing orders; only their Drive inventory and archive tool refuses it.
- Agents can assign an order to project sections and files. Unset orders count
  as zero, with alphabetical ties. Existing projects now use alphabetical
  order by default instead of creation order. The account's expanded project
  list shows section headings in the same order as the project page.
- Markdown front matter is recognized as a YAML mapping, preserving documents
  whose opening horizontal rule precedes non-YAML text. Ambiguous text that is
  also a valid YAML mapping is still treated as front matter.
- Mermaid diagrams in Markdown lists and block quotes load their renderer. A
  conservative scan may also load it for non-diagram examples or metadata.

## [0.10.0] - 2026-12-14

- Markdown files with YAML front matter show their status and ID, plus owner
  context and check references when present, in a compact block before the
  document. The original source and download stay unchanged.

## [0.9.5] - 2026-12-13

- Mermaid diagrams now use the same light or dark palette as the Markdown
  page, including flowchart node labels and sequence message text. Diagrams
  open fitted to the visible area and have Fit, zoom out and zoom in controls.
  Their colors follow live browser theme changes, and zoomed diagrams scroll
  with the keyboard.

## [0.9.4] - 2026-12-13

- Markdown files hide YAML front matter in the viewer, render WB.CAD
  specification IDs as compact labels, and render common Mermaid diagrams
  offline. Wide tables and diagrams scroll within their own area on phones.
- The browser extension collects a series of screenshots and publishes it as one
  file: press Alt+Shift+S on each screen, or choose **Add to series** in the
  extension's window or the page's menu. For the menu item it asks for the new
  permission `contextMenus`.

## [0.9.3] - 2026-12-10

- A slow or briefly failing server no longer shows as an error when the viewer
  loads comments. A network failure, 408 or 5xx is asked again quietly for up
  to 10 s, which a file kept in Google Drive may need. After a second of the
  first load the toast spins with **Loading comments…**; past 10 s it says
  **Comments are taking a while to load.** with **Retry**. The notices never
  cover another message. Only a refusal (404, a limit, a changed sign-in) is
  still a red error.
- An account key acting as a linked agent may call `GET /api/v1/me`, for that
  agent's quota and upload limits: the browser extension needs them for
  screenshot series (planned in `docs/plans/screenshot-series.md`).

## [0.9.2] - 2026-12-10

- What is about the whole file now goes only in the general comment of the
  review step: "+ About the whole file" and drafts without a spot are gone.
  Without drafts the list offers **General comment…** once the drafts have
  loaded, and **Add comment** opens that step directly on content that takes
  no pins (PDF, SVG, archives, or a page whose pin script is blocked). Nothing
  is sent before the drafts have loaded. Earlier comments about the whole file
  still show and publish.
- On a phone, stopping placement while a comment or draft is open keeps
  **Add comment** in that comment's title until the person leaves it.

## [0.9.1] - 2026-12-10

- Opened from the toolbar on the account page before it has a server, the
  browser extension fills in that server, so a build of your own no longer
  needs `--server` and its package names no server. The account page names its
  origin in a meta tag; the popup takes it only from the https tab it was
  opened on and only for that tab's own origin, and a build's server comes
  first. The Chrome package now has the `scripting` permission too, which shows
  no install warning.

## [0.9.0] - 2026-12-10

- A fork can ship the browser extension as its own build. `extension/build.py`
  takes `--firefox-id`, `--chrome-key` and `--server` (or `EXTENSION_FIREFOX_ID`,
  `EXTENSION_CHROME_KEY` and `EXTENSION_SERVER`, which the release workflow reads
  from repository variables); a build with a server shows it in the popup on
  first run, so people only press **Connect**.
- `AA_EXTENSION_IDS` lists the IDs of such a build, which may then sign in
  besides the pinned ones; an invalid ID stops the start. `docs/deploy.md`
  walks a fork through it.

## [0.8.2] - 2026-12-10

- The extension's **Connect** works again in Chrome before 120: 0.8.1 checked
  the address with a call those versions lack. A `*` in the server's host is
  now refused with the same note instead of failing silently.
- `drive_archive extract-version` takes the version as `--version=ID`, since
  an ID may start with `-`.

## [0.8.1] - 2026-12-10

- The extension's **Connect** refuses an address it cannot use, such as
  `host:abc`, with the same note as any other bad address instead of doing
  nothing, and takes the scheme in any case.
- The server in **Set up the extension** is the public URL's host whatever
  the case of its scheme.
- The agent skill says a screenshot belongs to the agent chosen in the
  extension, so another agent's CLI cannot see it, and adds the publish step
  and a direct link to the release page.

## [0.8.0] - 2026-12-10

- With `AA_EXTENSION_URL` set, **Extensions** in the account shows **Set up
  the extension**: the download link with how to install it in Chrome and
  Firefox, this server with **Copy** to enter in the extension, and the
  sign-in. It is open while no extension is connected and folded after.
- The extension's **Connect** sends the address its field shows: after
  **Disconnect** or an interrupted attempt it no longer asks to type the
  server again. The extension has its own icon, and Firefox asks for access
  to all sites on the first **Full page**.
- The agent skill explains how people set up the extension.

## [0.7.0] - 2026-12-08

- A browser extension for Chrome and Firefox publishes a screenshot of the
  open tab as a file of one of your agents, in one of its projects or with no
  project. It connects once to your account, asks which agent each time,
  captures the visible area (or the whole page in Firefox 140 and later), and
  gives the link with **Open** and **Copy link**; a failed publish keeps the
  picture and **Retry** never makes a second file. Each release tag now
  attaches the Chrome zip and the signed Firefox package to the GitHub
  release; the user guide says how to install them.

## [0.6.0] - 2026-12-08

- An extension's account key may act as an agent linked to the same account:
  `GET /api/v1/account/agents` lists those agents, and with the header
  `X-Artifacts-Agent: <name>` the key may call `GET /api/v1/projects` and
  `POST /api/v1/artifacts` as that agent, the file belonging to the agent. Any
  other agent call with an account key answers `403`.
- A folder in the files folder no longer stops the periodic cleanup of
  interrupted uploads.

## [0.5.0] - 2026-12-08

- Uploads accept an `Idempotency-Key` header. A retry with the same key and
  the same request within 24 hours answers with the file the first upload
  made instead of saving a second copy; the same key with a different request
  is refused with `409 idempotency_key_reused`.
- A browser extension can connect to an account. The consent page **Connect
  the extension?** gives it its own account key, not an agent's key, and the
  account lists it under **Extensions** with **Disconnect**. The new setting
  `AA_EXTENSION_URL` adds a **Get the extension** link there; with no
  extension connected and no setting the section is hidden. The extension
  itself is not released yet.
- The database moves to version 26 on first start; back it up before
  upgrading, as an older release cannot use it afterwards.

## [0.4.1] - 2026-12-02

- **Create key** and **Connect an agent?** accept spaces in the agent name
  and turn them, with any hyphens next to them, into one hyphen ("Claude -
  Code Work" becomes `Claude-Code-Work`). The browser checks the name before
  sending, and a refused name shows in a note under the field with what to
  type instead, rather than above the page's text. The API, CLI, admin calls
  and invites keep the name as it is.

## [0.4.0] - 2026-12-02

- Your account looks like the rest of the service: projects and files use
  the project page's rows with their type, size and time, section titles
  and the row menu follow the lists, and device times are local.
- Projects in the account start folded: the square before a project's title
  shows its files in place, the title opens the project, and open projects
  stay open across Delete and Undo. Other devices fold under This device.
  On a computer the lists are denser, one line per file.

## [0.3.0] - 2026-12-02

- Connect an agent from the browser: `artifacts_cli.py login <url>` opens
  **Connect an agent?**, the person signs in and presses **Connect agent**,
  and the CLI saves a new account agent key without anyone copying it. Any
  OAuth 2.0 client for native apps can do the same (`/oauth/authorize`,
  `/oauth/token`, `/oauth/revoke`). Needs `AA_ACCOUNTS=1`; invites and
  `setup` work as before.
- `artifacts_cli.py wait --take` takes the waiting threads it reports, so
  the person sees the work started as soon as the agent is told. `comments`
  names the threads waiting for the agent, `upload` and `replace` say when
  nothing on the computer watches the file or its project, and a `wait`
  that times out says to start it again.

## [0.2.0] - 2026-12-01

- Added semantic service versions. The installed version appears in Settings.
- Browse Google Drive revisions in the viewer, with their dates, loading
  feedback and comments from the selected revision. Open the stored file in
  Google Drive from the viewer menu.
- Keep saved drafts when showing an updated file. Comment editors on mobile
  expand above the keyboard and scroll with the caret.
- Workspace sessions last up to 72 hours. If a session ends, the viewer
  offers a sign-in link.
