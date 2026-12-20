# agent-artifacts: setup for an AI agent

This page is written for an AI agent that a person asked to set up
agent-artifacts. There are three jobs; do the one you were asked for.

- **Connect**: the person gave you two lines, `AGENT_ARTIFACTS_URL=…` and
  `AGENT_ARTIFACTS_KEY=…`, or only the service's address and they have an
  account there. Install the skill and save the key.
- **Update**: the skill is already installed and the person asks to update
  it. Replace the skill folder; the key stays.
- **Deploy**: the person wants to run the service on their own server.

## Connect

You need `git`, and `uv` or Python 3.10 or newer. Works on Linux, macOS and
Windows. Below, `run` means `uv run` if uv is installed, otherwise `python3`
(`python` on Windows).

1. Fetch the repository into a temporary folder:

   ```bash
   git clone --depth 1 https://github.com/aadegtyarev/agent-artifacts.git <tmp>/agent-artifacts
   ```

2. Copy `skill/agent-artifacts` into the folder your harness loads personal
   skills from:

   | Harness | Folder |
   | --- | --- |
   | Claude Code | `~/.claude/skills/` |
   | Codex | `~/.agents/skills/` |
   | pi | `~/.agents/skills/` (it also reads `~/.pi/agent/skills/`; use one) |
   | anything else | its personal skills folder, if it has one |

   On Windows, `~` is your user folder (`%USERPROFILE%`).

   If your harness has no skills, copy the folder to `~/.agents/skills/` and add
   this line to your global instructions file (`AGENTS.md` or what your
   harness reads):
   `To share a file as a link or handle feedback or review notes on it, follow ~/.agents/skills/agent-artifacts/SKILL.md.`

3. Save the key. Pass the two lines the person gave you on stdin, not as
   arguments, so the key stays out of the process list:

   ```bash
   printf 'AGENT_ARTIFACTS_URL=%s\nAGENT_ARTIFACTS_KEY=%s\n' "<url>" "<key>" \
     | run <skills folder>/agent-artifacts/scripts/artifacts_cli.py setup
   ```

   In PowerShell:

   ```powershell
   "AGENT_ARTIFACTS_URL=<url>`nAGENT_ARTIFACTS_KEY=<key>" |
     run <skills folder>\agent-artifacts\scripts\artifacts_cli.py setup
   ```

   It checks the key against the service, then writes it to
   `~/.config/agent-artifacts/env` (`%APPDATA%\agent-artifacts\env` on
   Windows) and prints `saved to …`. A wrong key prints
   `{"error":"unauthorized",…}`, exits with 1 and saves nothing.

   If the person gave you only the address and has an account on the
   service, connect in the browser instead; there is nothing to paste:

   ```bash
   run <skills folder>/agent-artifacts/scripts/artifacts_cli.py login <url>
   ```

   It opens **Connect an agent?** in the browser on this computer. The person
   signs in if asked (with Google, or, on a service without Google sign-in,
   in a browser already linked to their account) and presses **Connect
   agent**. It waits up to 10 minutes, so run it in the background or with a
   long timeout, then prints `connected as <name>; saved to …`. **Cancel**
   exits with 1 and saves nothing. A service without accounts answers at
   once that it has no browser sign-in: ask the person for the two lines.
   The browser must run on this computer; `--no-browser` only prints the
   address instead of opening it. Over SSH, use the two lines.

4. Check it:

   ```bash
   run <skills folder>/agent-artifacts/scripts/artifacts_cli.py me
   ```

   It prints the person's name, used space and quota, and the service's
   limits, for example
   `{"name":"petrov","admin":false,"used_bytes":0,"files":0,"quota_bytes":524288000,"own_quota":false,"last_upload_at":null,"limits":{"ttl_seconds":172800,"max_file_bytes":26214400,"max_text_bytes":2097152,"types":[".html",".htm",".md",…]}}`.

5. Delete the temporary clone and tell the person it is ready. Suggest a
   first try: "make a small HTML page and give me a link". Some harnesses load
   new skills only after a restart; say so if yours does.

Do not repeat the key in your answer, and do not write it anywhere except
through `setup`.

### Feedback notifications

`artifacts_cli.py wait ID` now streams events until stopped. Scripts that
need the old one-result behavior must add `--once`.

In Claude Code, use [Monitor](https://code.claude.com/docs/en/tools-reference#monitor-tool)
for the stream. It forwards each line without waiting for the command to exit.
When the agent does all the review work on the file or project, add
`--take` so each request shows as being done the moment it arrives;
`upload` and `replace` say on stderr when nothing on the computer watches
the file.
When Claude's deadline ends the watch, renew it if feedback is still expected.
With no Monitor tool, use a background Bash task for `wait ID --once` and
renew it after the result. Neither route needs Pi.

For automatic feedback notifications in an interactive Pi session, the
skill's `scripts/watch_pi.py` needs `pi-intercom` loaded in that session,
its CLI on `PATH`, and inbound triggers enabled (`inboundTrigger: "always"`).
It sends only the event and validated IDs back to the session that started
it, not comment text or credentials. Without the helper, plain `wait` still
works in Pi, but `start_process` alone only records the result in its log.

After restarting a harness, verify the watches for reviews still in progress.
In Pi, `watch_pi.py status ID` shows the latest stage in this session and
whether its PID still exists on POSIX. The status stays under
`$XDG_STATE_HOME/agent-artifacts/watch/` (default `~/.local/state`) after the
process exits. It stores only lifecycle metadata, not keys or review text.
`polling` with an event records the most recent delivery while still watching.
`notified` records broker delivery of a terminal event, not that the agent
handled it.

## Update

The key is not in the skill folder, so replacing the folder keeps it. Run
`setup` only in the one case step 4 names. Paths below use `/`; on Windows use
`\`, as in [Connect](#connect).

1. Note what you have now:

   ```bash
   run <skills folder>/agent-artifacts/scripts/artifacts_cli.py version
   run <skills folder>/agent-artifacts/scripts/artifacts_cli.py me
   ```

   Keep the name `me` prints. A version from before this command exits with
   an error; call it "older". That is not a broken install.

2. Find every copy. Check each skills folder from the table in
   [Connect](#connect) step 2 for an `agent-artifacts` folder, and note
   whether it is a symlink (`ls -l`; on Windows `dir` shows `<SYMLINK>` or
   `<JUNCTION>`). Several folders may be links to one real folder or clone;
   update each real one once.

3. Get the new files:

   - A symlink into a clone of the repository: run
     `git -C <clone> pull --ff-only`. If it fails, stop and tell the person;
     do not reset the clone.
   - A plain folder: clone into a temporary folder, as in Connect step 1.
     Copy the new `skill/agent-artifacts` next to the old one as
     `agent-artifacts.new`, rename the old one to `agent-artifacts.old`, then
     `agent-artifacts.new` to `agent-artifacts`. If a step fails, put the old
     folder back.

4. Check it, in every folder you updated:

   ```bash
   run <skills folder>/agent-artifacts/scripts/artifacts_cli.py version
   run <skills folder>/agent-artifacts/scripts/artifacts_cli.py me
   ```

   `me` must print the same name as in step 1. `no key` means the key file
   is gone; `unauthorized` means the key was revoked or changed on the
   server. In both cases ask the person for their two lines and run Connect
   step 3.

5. Tell the person the old and new versions and what changed for them. To
   see it: for a plain folder, compare `agent-artifacts.old` with the new
   one (`SKILL.md`, `admin.md`, the scripts); for a clone, run
   `git -C <clone> log --oneline ORIG_HEAD..HEAD -- skill/`. The
   version is a date, not a unique revision. For a same-day or instructions-only
   update, verify the installed `SKILL.md` against the fetched copy even if the
   CLI version did not change. Then delete `agent-artifacts.old` and the
   temporary clone. Stop the watchers that still run the old copy and start them
   again. Some harnesses load a changed skill only after a restart; say so if
   yours does.

## Deploy

Follow [deploy.md](deploy.md) step by step. Ask the person, before you start:

- which server, and whether you may use `sudo` there;
- the domain name for the service, already pointing at that server;
- how they get TLS certificates (an existing certificate, certbot, acme.sh).

Confirm with the person before each change outside the service's own folder:
the nginx site, the firewall rules, the certificate. At the end, create the
admin key with `agent add <name> --admin`, then connect yourself or the
person's agent with it as in [Connect](#connect). From then on, invites and
limits go through `artifacts_cli.py`; see [admin-guide.md](admin-guide.md).
