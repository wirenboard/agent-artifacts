# Changelog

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
