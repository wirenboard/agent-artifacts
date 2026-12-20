# Deploying agent-artifacts

How to run the service on a Linux server with Docker, behind nginx with TLS,
and hand out the first key. The examples use `art.example.org`. An agent can
do this for you: give it this repository and
[agent-setup.md](agent-setup.md#deploy).

## Before you start

| You need | Why |
| --- | --- |
| A Linux server with Docker and the compose plugin | the service runs in one container |
| A domain name pointing at the server | links are handed out under it |
| nginx and a TLS certificate for that name | the service speaks plain HTTP on `127.0.0.1` only |
| Some free disk | 2 GB of files by default, plus the database |

The service refuses to start when its public URL is `http://` on a host
reachable from the internet. Only `https://`, or `http://` on a loopback,
private-range or `.local`/`.lan` address, passes.

## 1. Run the container

```bash
git clone https://github.com/aadegtyarev/agent-artifacts.git
cd agent-artifacts
echo "AA_PUBLIC_URL=https://art.example.org" >> .env
docker compose up -d --build
docker compose exec -T app python -m agent_artifacts.healthcheck  # prints: ok
```

The health check connects to loopback inside the container and sends the authority
from `AA_PUBLIC_URL` as its Host header, including any non-default port. This is
also the probe used by Docker. The container listens on `127.0.0.1:8090` on the
host. It runs as an unprivileged user,
with a read-only root filesystem and no capabilities. Files, the database and
uploads in progress live in the `data` volume.

## 2. Put nginx in front

[deploy/nginx.conf](../deploy/nginx.conf) is a complete vhost. Copy it, replace
`art.example.org` and the certificate paths, and reload nginx:

```bash
sudo cp deploy/nginx.conf /etc/nginx/sites-available/art
sudo ln -s /etc/nginx/sites-available/art /etc/nginx/sites-enabled/art
sudo nginx -t && sudo systemctl reload nginx
```

Besides proxying, the vhost:

- keeps links out of the logs. A request line holds a link, and the link is
  the access to a file, so access logs are off and error logs keep only
  `crit`. An app outage then does not show in nginx's log; watch `/health`
  instead.
- limits each client IP: 10 requests a second for pages (bursts of 40), 2 a
  second for the API (bursts of 10), 10 comment, draft or review writes a minute
  (bursts of 5), 20 connections. Above that nginx answers `429`.
- accepts uploads a little above the 25 MB file limit.

The rate limits stop a single noisy client. A distributed flood needs
protection from the hosting provider or a CDN.

On nginx older than 1.25.1, replace `http2 on;` with `listen 443 ssl http2;`
as the comment in the file says.

### The raw origin (optional)

"Open separately" in the viewer's menu opens a file on a host of its own,
[the raw origin](contract.md#the-raw-origin). To offer it:

1. Point a second name at the same server, for example
   `raw.art.example.org`. A subdomain is same-site with the main name: if the
   parent domain hosts apps with logins, use a host on another registrable
   domain instead.
2. Get a certificate for it, the same way as for the main name.
3. Uncomment the raw origin server block at the end of
   [deploy/nginx.conf](../deploy/nginx.conf), set its name and certificate
   paths, and add the name to the port 80 block's `server_name` for the
   redirect to HTTPS. Reload nginx.
4. Add `AA_RAW_URL=https://raw.art.example.org` to `.env` and run
   `docker compose up -d`.

### Workspace browser sign-in (optional)

By default people open links anonymously. To require a verified account in one
Google Workspace hosted domain, configure all three settings together:
`AA_GOOGLE_CLIENT_ID`, `AA_GOOGLE_CLIENT_SECRET`, and
`AA_GOOGLE_HOSTED_DOMAIN` (the exact lowercase hosted domain, not an email
suffix). Supply the secret through your deployment's secret management, not a
repository file. Both `AA_PUBLIC_URL` and optional `AA_RAW_URL` must be HTTPS
origins. Register `https://art.example.org/auth/callback` as an authorized
redirect URI in the Google OAuth web client; if the raw origin is enabled, also
register `https://raw.art.example.org/auth/callback`. Substitute your actual
configured origins. The container needs outbound HTTPS to Google.

In Compose, pass the three values into the container using an override or your
secret-management integration; merely adding them to `.env` does not pass them
through automatically. In Workspace mode configure the proxy to preserve the
configured Host authority (including a non-default port), reject other hosts,
and keep request URLs and OAuth callback query strings out of logs. On a
failed callback the app logs only a fixed reason and the time the server
spent handling it, never OAuth parameters, cookies, or account details.

If using the optional raw-origin nginx block, it must also proxy exactly the
three authentication endpoints below to the app, in addition to the existing
raw path. Add these locations inside that raw server block:

```nginx
location = /auth/login {
    limit_except GET { deny all; }
    proxy_set_header Host $host;
    proxy_pass http://127.0.0.1:8090;
}
location = /auth/callback {
    limit_except GET { deny all; }
    proxy_set_header Host $host;
    proxy_pass http://127.0.0.1:8090;
}
location = /auth/logout {
    limit_except POST { deny all; }
    proxy_set_header Host $host;
    proxy_pass http://127.0.0.1:8090;
}
```

These examples assume the default HTTPS port; for a non-default port preserve
that port in the Host header. The two origins use separate host-only sessions,
so opening a raw file separately may require another sign-in. Sign-out on one
host does not sign out the other. Workspace membership does not grant admin
rights: agent and admin APIs still require their existing bearer keys, and
invite claims require a Workspace browser session. External reviewers are not
supported. The Workspace session database is `workspace-auth.sqlite` on the
data volume; losing it signs users out. Changing the configured hosted domain or
OAuth client invalidates existing sessions and pending logins for the new policy.
With files in Drive a session lasts up to 30 days without a visit, and once a day
of use the service asks `oauth2.googleapis.com` whether the account still has
access ([contract](contract.md#company-sign-in-optional)). It asks with the
person's grant in `workspace-drive-grants-v1` on the data volume, because without a
grant a session is neither kept nor ended early. To sign everybody out at once, for instance when you roll back to a release
before 0.14.0, which does not ask, stop the service and delete
`workspace-auth.sqlite`.

With accounts and files in Drive, each person may add a folder of their own My
Drive in the account and keep projects and files there instead of the shared
folder ([contract](contract.md#places)). The service reaches it with that
person's grant only, so it needs no other scope or setting. Such files take the
person's space in Google Drive and go with that person's Google account, unless
your Workspace administrator transfers them.

Deleting a file or a project erases it in Google Drive too, past Google's trash.
A backup of the database brings back the record of a deleted file, not the file.
Set `AA_DRIVE_READ_ONLY=1` before you start the service on a restored database:
its queue of objects to erase can be older than later decisions. While writes are
paused, what people deleted in the account just before stays hidden and goes when
writes resume. Look at the queue before that: run the
[recovery inventory](plans/workspace-drive-release.md#read-only-recovery-inventory)
on a copy of the database. `erasures` in its output is the queue, with the ID in
Google Drive (none for a review document whose creation was never confirmed);
`deletions` is what people deleted in the account and what joins the queue at its
deadline. To keep something, stop the service and remove its row: `DELETE FROM
drive_erasures WHERE sequence = N`, or `DELETE FROM account_deletions WHERE
artifact_id = '…'` (or `project_id`), which also shows it again. Then set
`AA_DRIVE_READ_ONLY=0` and start.

### Browser accounts (optional)

Set `AA_ACCOUNTS=1` to enable account pages. With the supplied Compose file,
set it in the installation's `.env` and recreate the app. The public origin
must be HTTPS; forward the canonical Host header and preserve the browser's
Origin on POST.
With Workspace configured, Google handles browser sign-in; otherwise a
connected browser can issue a one-time device code. Agent setup codes are
returned separately from the claim page address, and both types of code go
in form bodies, not URLs. Do not log request bodies or cookie headers. The
per-caller pairing limit uses the ASGI client address, not a header parsed by
the app; trust proxy headers only from your configured reverse proxy.
Account ownership, device sessions, and hashes of device, setup and recovery
codes live in `meta.sqlite`. Include it in the same backups as the files. On
non-Google installations, save the recovery code outside the current browser
before signing out the last device.

Disabling `AA_ACCOUNTS` hides the account pages but preserves the visibility
and cleanup rules for deletions an older version left pending. Agents already linked to one account
keep their access to each other's files. To end an agent's access, revoke its
key under **Agent keys** before you disable accounts, or enable them again for
it: without the account pages only `agent remove` ends it, and that deletes the
agent's files and projects too, and refuses while it has files in Google Drive. Disconnect browser extensions under
**Extensions** first as well: their keys keep working with accounts off, and no
command removes them.

Up to and including 0.13.2 the account's **Delete** could be undone for a minute. Do not run a
build that does not understand those pending deletion markers against a database
that still has any: it would expose those files again. Back up `meta.sqlite` and `files/`
together and use a build that still honors these markers for a rollback.

### Storage mode at deployment

- **Disk:** set `AA_ACCOUNTS=1` for one-time device pairing and leave Google,
  Drive and Docs settings unset. File and project links open without sign-in.
- **Google Workspace:** use the Workspace sign-in settings above and
  `AA_ACCOUNTS=1`. Set `AA_DRIVE_FOLDER_ID` to the configured folder ID,
  `AA_DRIVE_FOLDER_KIND` to `my-drive` or `shared-drive`, and `AA_REVIEW_DOCS=1`
  for a native summary after explicit review closure. The supplied Compose
  file passes those settings from `.env`. Keep `AA_DRIVE_READ_ONLY` unset or
  `0` for normal writes.

Workspace new uploads use each linked agent's Workspace grant. Browser
views use the signed-in person's grant. The `drive` scope is not limited to
one folder by Google; the app validates its configured destination. The
setting does not move any existing disk files or change Google sharing.
See [backups, write pause and recovery](plans/workspace-drive-release.md).

## 3. Block the container's outbound connections

Optional, recommended in public mode. In public mode the app never connects
anywhere, so a firewall rule can make sure a compromised container cannot either.
Workspace needs outbound HTTPS to Google's sign-in endpoints and, when
configured, the Drive and Docs APIs. Do not use the blanket outbound block
below for a Workspace deployment. Give the compose network a
fixed bridge name in `compose.override.yaml` next to `compose.yaml`:

```yaml
networks:
  default:
    driver_opts:
      com.docker.network.bridge.name: br-artifacts
```

Recreate the network with `docker compose down && docker compose up -d`, then
drop new connections from that bridge. With plain iptables:

```bash
sudo iptables -I DOCKER-USER -i br-artifacts -m conntrack --ctstate NEW -j DROP
```

With ufw, put the same rule into `/etc/ufw/after.rules` so it survives
reboots, and keep the container away from services on the host:

```
*filter
:DOCKER-USER - [0:0]
-A DOCKER-USER -i br-artifacts -m conntrack --ctstate NEW -j DROP
COMMIT
```

```bash
sudo ufw insert 1 deny in on br-artifacts
sudo ufw reload
```

Replies to incoming requests still pass: they belong to connections nginx
opened.

## 4. Create the first admin key

```bash
docker compose exec app agent-artifacts agent add me --admin
```

It prints the key once. Connect your agent with it as
[agent-setup.md](agent-setup.md#connect) shows; from then on your agent
invites people and manages limits: [admin guide](admin-guide.md).

Keys without invites, for your own agents or scripts:

```bash
docker compose exec app agent-artifacts agent add ci-bot
docker compose exec app agent-artifacts agent list
docker compose exec app agent-artifacts agent remove ci-bot   # also deletes its files; refused while it has any in Google Drive
```

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `AA_PUBLIC_URL` | required by `compose.yaml` | base of the links handed out |
| `AA_RAW_URL` | empty | [the raw origin](#the-raw-origin-optional) for "Open separately"; empty hides that menu item |
| `AA_EXTENSION_URL` | empty | absolute HTTPS URL where people get the browser extension; under Extensions in the account it adds **Set up the extension**: this link as **Get the extension**, how to install and connect the extension, and this server to copy; with no extension connected and this empty, that section is hidden |
| `AA_EXTENSION_IDS` | empty | IDs of a browser extension build of your own that may sign in, besides the pinned ones, separated by commas or spaces: a Chrome extension ID (32 letters `a`–`p`) and a Firefox add-on ID (`name@domain` or a `{GUID}`), exactly as in the build's manifest, case included; anything else stops the start |
| `AA_TTL_HOURS` | `48` | lifetime of a file after its last upload, then it goes to the archive and still takes space; files in a project or in Google Drive have none |
| `AA_MAX_FILE_MB` | `25` | size limit of one file |
| `AA_MAX_TOTAL_MB` | `2048` | size limit of all files on the server, without those in Google Drive |
| `AA_USER_QUOTA_MB` | `500` | size limit of one key's live files on the server |
| `AA_PORT` | `8090` | host port on `127.0.0.1` |

Point `AA_EXTENSION_URL` at `https://aadegtyarev.github.io/agent-artifacts/`, the extension's page: its
buttons lead to the Chrome Web Store and to the package for Firefox. The latest release is not enough:
this repository submits its Firefox versions to the catalogue of addons.mozilla.org, and their releases
hold no `.xpi`. For a build of your own, point it at the latest release of your fork:
`.github/workflows/extension.yml` builds the packages on a release tag and attaches them to the tag's
release: the Chrome zip, the zip for the Chrome Web Store and the Firefox `.xpi`.

A fork builds an extension of its own: addons.mozilla.org signs an add-on ID only for the account
that first signed it, so the fork's build needs IDs of its own, and the server must accept them.

1. Create API credentials on addons.mozilla.org and store them as the repository secrets
   `AMO_JWT_ISSUER` and `AMO_JWT_SECRET`.
2. Set the repository variables: `EXTENSION_FIREFOX_ID`, an add-on ID such as
   `screenshots@example.org`; `EXTENSION_CHROME_KEY`, the public key that fixes the Chrome ID,
   from `openssl genrsa 2048 | openssl rsa -pubout -outform DER | openssl base64 -A` (an unpacked
   extension needs only the public key); and, if you like, `EXTENSION_SERVER`, your server's origin, which the
   popup then shows on first run. Without it the popup fills in the server when opened on
   the account page; with it, the address is in the published package.
3. `python3 extension/build.py` with the same values (`--firefox-id`, `--chrome-key`, `--server`,
   or the variables above) prints the build's two IDs: set them as `AA_EXTENSION_IDS` on the
   server, and `AA_EXTENSION_URL` to the fork's latest release.
4. Push a release tag `vX.Y.Z` matching `project.version`: the workflow builds, signs and
   attaches the packages.

With the repository variable `EXTENSION_AMO_CHANNEL` set to `listed`, the workflow submits the version to
the public catalogue of addons.mozilla.org instead, with the texts of `extension/amo-metadata.json`, and the
release holds no `.xpi`. A fork first puts its own homepage, support address and source into that file. A
version number can be used once: a version signed for a release page cannot be listed later. [Publishing the
extension in the stores](extension-stores.md) has the texts and answers for both stores.

`compose.yaml` passes `AA_PUBLIC_URL`, `AA_RAW_URL`, `AA_EXTENSION_URL` and `AA_EXTENSION_IDS` into the
container.
To change another one, add it under `environment:` in `compose.override.yaml`:

```yaml
services:
  app:
    environment:
      AA_MAX_FILE_MB: "50"
```

Raise `client_max_body_size` in nginx to match a bigger file limit.

`AA_TTL_HOURS`, `AA_MAX_TOTAL_MB` and `AA_USER_QUOTA_MB` are starting values.
Once an admin changes one through the API, the database value wins.

## Back up

Everything lives in the `data` volume: `files/` and `meta.sqlite` (keys as
hashes, invites, settings, projects, and a row for every file with its
comments). Back up both. While the service runs, copy the database first, then the files:

```bash
docker compose exec app python -c "import sqlite3; sqlite3.connect('/data/meta.sqlite').backup(sqlite3.connect('/data/backup.sqlite'))"
docker compose cp app:/data/backup.sqlite ./meta-$(date +%F).sqlite
docker compose cp app:/data/files ./files-$(date +%F)
```

With a Google sign-in, this copy leaves out the sessions and people's grants for
Google Drive: after a restore they sign in and give Drive access again, and nothing
else is lost. A snapshot of the whole volume has both. The grants open people's
Drive, so keep such a snapshot protected.

In that order, after a restore, a file uploaded between the two copies has
no row and is removed as a leftover once it is an hour old; a file deleted
between them is a lost file, below. A snapshot of the whole volume, or a copy
taken with the service stopped, has neither.

To restore, put `meta.sqlite` and `files/` back into the volume together,
with the service stopped.

If only the database comes back, every file whose own file is missing
answers 404. On start and every
ten minutes after, the service removes such rows, with their comments, and
logs the owner and the file name of each. Keys, invites and settings stay.
With more than 5 files missing at once it takes the `files/` folder itself
for missing (a restore in progress, an unmounted volume), removes none and
logs the error `N of M files are missing; none removed: check the files
folder`. Put `files/` back.

## Service releases

The service uses Semantic Versioning (`MAJOR.MINOR.PATCH`) for its documented
HTTP API and CLI. Use a patch for compatible fixes and a minor release for
compatible features. While the service is at `0.x`, use a minor release for
breaking changes and describe the migration in the changelog. From `1.0.0`
on, breaking changes require a major release.

For each release, update `project.version` in `pyproject.toml`, run
`uv lock`, and add a dated heading with the same version to
[CHANGELOG.md](../CHANGELOG.md) in the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
form: `## [MAJOR.MINOR.PATCH] - YYYY-MM-DD`. After the changes merge, tag the released
commit as `vMAJOR.MINOR.PATCH` and deploy that commit. Check the version
under **Settings…** in the running service.

## Upgrade

```bash
git pull
docker compose up -d --build
docker compose exec -T app python -m agent_artifacts.healthcheck
```

Back up the database first: a new release migrates it on its first start
(numbered versions, `PRAGMA user_version`), and an older release may not work
with it afterwards. A newer database is left untouched and logged. The
[changelog](../CHANGELOG.md) marks each such release with "The database moves
to version N" and names the older releases that still serve it, if any. To go
back to one of those, start the older image on the same database. For any
other, restore the backup first; what was written since is lost.

From 0.14.0 on, a file on the server's disk is not deleted when its lifetime ends but
goes to the archive. That holds for files whose lifetime ended shortly before the
upgrade and that were not removed yet: their links open again. Delete what must not.

To roll back across the migration to version 2 (comments without
`for_agent` and `read_at`) without losing what was written since, add the
columns back before starting the older image:

```bash
docker compose exec app python -c "import sqlite3; d=sqlite3.connect('/data/meta.sqlite'); d.executescript('ALTER TABLE comments ADD COLUMN read_at REAL; ALTER TABLE comments ADD COLUMN for_agent INTEGER NOT NULL DEFAULT 0; PRAGMA user_version = 1;')"
```

Restoring the backup is the fallback; it loses what was written after it.
