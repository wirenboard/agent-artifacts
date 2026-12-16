# Browser extension: publish a screenshot of the tab

Agreed design: [Connection, keys and user path](https://art.adsrv.ru/a/n9xroTm1i3LIKNiyoGIwsg)
and [wireframes](https://art.adsrv.ru/a/cbwWKGVM1snlpK7kIeAxJw), both in the project
[Browser extension: screenshots](https://art.adsrv.ru/p/ILbvrOTKg0MKuLft9aaj3A).
The wireframes were accepted for implementation on 2026-12-08.

Status: built; see [the contract](../contract.md#connecting-an-agent-from-the-browser-optional),
[the user guide](../user-guide.md#publish-a-screenshot-from-the-browser) and `extension/`.

## What it does

An extension for Chrome and Firefox captures the current tab and publishes the
image as a file of an agent the person picks, in a project of the account or
without a project. The file belongs to that agent exactly as if the agent had
uploaded it, or to the project's agent when the project is another agent's: the
agent sees it through its API and its watcher gets the comments.

- The extension connects once to the person's **account** on the server set in
  its settings, through the same consent flow as `artifacts_cli.py login`, and
  receives an **account key**. Agent keys are never copied into the extension.
- Servers without accounts (`AA_ACCOUNTS=0`) are not supported: the extension
  says "This server has no accounts".
- **Visible area** in both browsers. **Full page** in Firefox only; in Chrome
  it is disabled, with a caption that Chrome allows it only with debugging access,
  which the extension does not ask for.
- The last chosen agent is preselected. Projects are the existing projects of
  all agents of the account, another agent's with its name, plus **No project**
  (how long it is kept is said under the field). No
  project creation from the extension. Nothing marks the file as uploaded by
  the extension.
- Publishing gives the link with **Open** and **Copy link**. A failure shows one
  red line (`--red`) in place of **Publish** with **Retry** under it; the image
  and choices stay, and a retry never creates a second file. After a refusal,
  which a retry would only repeat, the line says what to do next and **Publish**
  stays.
- `/account` lists connected extensions in their own **Extensions** section.
  **Disconnect** revokes the key at once, without a confirmation: connecting
  again takes two clicks. The section links to where the extension can be
  downloaded: the address is the installation's `AA_EXTENSION_URL` setting,
  because installations and forks differ. Without extensions and without the
  setting the section is hidden.

## Slices

Each slice is a separate reviewed pull request.

1. **Upload retry key.** Done in #200, released in 0.5.0. `POST /api/v1/artifacts` accepts an
   `Idempotency-Key` header. The same agent and key within 24 hours returns the
   artifact the first request created instead of a second one; the same key with
   different content answers `409`. Useful to the CLI as well.
2. **Extension sign-in and account keys.** Done in #201, released in 0.5.0.
   - `/oauth/authorize` also accepts the extension's own redirect addresses:
     `https://<id>.chromiumapp.org/…` (Chrome) and
     `https://<id>.extensions.allizom.org/…` (Firefox), for the extension's
     pinned IDs only.
   - For those, the consent page asks **Connect the extension?** without a name
     field, and the exchange issues an account key instead of creating an agent.
   - Account keys live in their own table (hash, account, browser label,
     created, last used), are revoked by `/oauth/revoke`, and are listed in the
     new **Extensions** section of `/account` with **Disconnect**.
   - The `AA_EXTENSION_URL` setting adds a download link to that section.
3. **Acting as a linked agent.** Done in #203.
   - An account key alone answers only `GET /api/v1/account/agents`, the
     account's agent names, last used first.
   - With `X-Artifacts-Agent: <name>` naming an agent linked to the same account,
     it may call `GET /api/v1/projects` and `POST /api/v1/artifacts` as that agent
     (later `GET /api/v1/me` too, for the agent's limits; see the contract).
   - Every other call, or an agent outside the account, answers `403`.
4. **The extension.** Done in #206.
   - A new `extension/` folder: one Manifest V3 source for both browsers, with a
     background worker for sign-in and the popup from the wireframes.
   - Permissions: `activeTab`, `storage`, `identity`, `scripting` (reads the
     account page's server tag, see `contract.md`), plus host access to the
     configured server, asked when the address changes (optional host
     permissions, requested on Connect or Save). In Firefox `scripting` also
     measures the page for Full page, and the package has optional access
     to all sites (`<all_urls>`), asked on the first Full page: Firefox gives
     `tabs.captureTab` only with it. Chrome has no Full page and no access
     to all sites. Firefox needs 140 or later (the
     data-collection declaration AMO requires).
   - A server without accounts is recognised by `GET /oauth/authorize` without
     parameters: `404` there, `400` on a server with accounts.
   - The Chrome ID is pinned with the manifest `key`, the Firefox one with
     `browser_specific_settings.gecko.id`:
     - Chrome: `ndianfncllmhgafjpfoigihmghbjdoaj`; the Chrome Web Store item
       has an ID of its own, `kbfakenndogbafdlckfleadnplfpmfpl`;
     - Firefox: `screenshots@agent-artifacts`.

     The signing key for the Chrome ID is kept outside the repository.
   - CI builds the extension on every release tag and attaches the Chrome
     and Firefox packages to the GitHub release, so `AA_EXTENSION_URL` can
     point at the latest release.
   - Chrome installs the package unpacked, in developer mode.
   - Firefox installs a package permanently only when it is signed by
     addons.mozilla.org, even when the add-on is not listed there. Until
     signing is set up, Firefox installs it as a temporary add-on.
   - Publishing in the stores is a separate decision.
5. **Docs and release.** Docs done in this change; the release is separate.
   - `docs/contract.md`, the design references for the Extensions section and
     the popup, `docs/user-guide.md`, the changelog and the version.
   - Each server slice updates its own contract text; this slice ties them
     together.

## Open

- Store distribution (Chrome Web Store, addons.mozilla.org) and who owns the
  signing keys. Signing the Firefox package in CI uses the repository secrets
  `AMO_JWT_ISSUER` and `AMO_JWT_SECRET` (set) and the `unlisted` channel.
- Firefox full-page capture (`tabs.captureTab` with a page rectangle) is
  confirmed in slice 4 on Firefox 159: a 1354 x 2400 page gives a 1354 x 2400
  image. The page height is capped at 16,000 px.
