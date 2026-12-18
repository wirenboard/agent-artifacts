# Publishing the extension in the stores

Texts and answers for the Chrome Web Store and addons.mozilla.org.

- **Chrome:** a person uploads `agent-artifacts-store-chrome-X.Y.Z.zip` of the
  release in the Chrome Web Store dashboard and submits it for review. It is the
  Chrome package without the manifest `key`: the store's item has an ID of its
  own, `kbfakenndogbafdlckfleadnplfpmfpl`, which the server accepts since 0.13.1.
- **Firefox:** with the repository variable `EXTENSION_AMO_CHANNEL` set to
  `listed`, a release tag submits the version to the catalogue with the texts of
  `extension/amo-metadata.json`. Screenshots and the privacy policy are added in
  the Developer Hub. The notes for reviewers that the workflow sends are general.
  The test server and how to sign in there are in the add-on's Whiteboard in the
  Developer Hub, which covers every version: a new one needs no notes of its own.

The extension's page, <https://aadegtyarev.github.io/agent-artifacts/>, is
`site/`: `.github/workflows/page.yml` publishes it on every change in `main`.
Its Chrome button leads to the
[Chrome Web Store](https://chromewebstore.google.com/detail/agent-artifacts/kbfakenndogbafdlckfleadnplfpmfpl),
where the extension is since 2026-12-17. When addons.mozilla.org accepts it, point
the Firefox button to its listing and drop the line about GitHub under the buttons.

## Listing, both stores

**Name:** Agent Artifacts

**Summary:** in Chrome, the `description` of `extension/manifest.json`: Publish a
screenshot or a series of them from the current tab to Agent Artifacts. Firefox
gets its texts from `extension/amo-metadata.json`.

**Description:**

> Show your AI agent what you see. Agent Artifacts takes a screenshot of the
> current tab and publishes it to your Agent Artifacts server, in the agent's
> project, as a link you can open, share and comment on.
>
> - Choose the agent and the project, press Publish, copy the link.
> - Collect several screens with Alt+Shift+S, add captions, change their order and
>   publish them as one page.
> - In Firefox, capture the whole page as well as the visible area (leave this
>   line out in the Chrome Web Store).
>
> You need an Agent Artifacts server with accounts: your company's, or one you run
> yourself. The extension does not work without it.
>
> Free and open source, MIT license. No payments, no subscription, no ads and no
> analytics: what you publish goes only to the server you connect.
>
> Source code, instructions for running a server and questions:
> https://github.com/aadegtyarev/agent-artifacts

**Homepage:** <https://aadegtyarev.github.io/agent-artifacts/>

**Support:** <https://github.com/aadegtyarev/agent-artifacts/issues>

**Privacy policy:**
<https://github.com/aadegtyarev/agent-artifacts/blob/main/docs/extension-privacy.md>

**License:** MIT. **Price:** free, no in-app purchases.

## Chrome: privacy practices

**Single purpose:** Publish screenshots of the current tab to the Agent Artifacts
server the person connected.

| Permission | Why |
| --- | --- |
| `activeTab` | Takes the screenshot of the tab on which the person opened the extension, pressed its shortcut or chose its menu item. |
| `scripting` | Reads one `meta` tag of the current page to recognise an Agent Artifacts server and fill in its address; in Firefox also the size of the page, for **Full page**. |
| `storage` | Keeps the server's address, the key, the last chosen agent and project, and that a series is waiting. |
| `identity` | Opens the server's sign-in window and receives its answer. |
| `contextMenus` | Adds **Add to series**, **Add to series in 3 s** and **Open series** to the page's menu. |
| Host access (optional) | Asked for one server, when the person presses **Connect**, to publish there. Every installation can have another server, so the address is not known in advance. |

**Remote code:** No, I am not using remote code.

**Data usage:** website content (the screenshots), web history (titles and, in a
series, addresses of the captured pages), authentication information (the key the
server issued). All three certifications apply: nothing is sold, used for another
purpose or used for lending.

## Firefox: data and source

The manifest declares the same data as required: `websiteContent` (the
screenshots), `browsingActivity` (the titles and, in a series, the addresses of
the captured pages) and `authenticationInfo` (the key the server issued). All of
it goes only to the server the person chose.

The first **Full page** asks for access to all sites: Firefox captures the whole
page (`tabs.captureTab`) only with it. Without it **Visible area** still works.

The package is not minified. `python3 extension/build.py` builds it from this
repository with the standard library of Python 3.12 or later.

## Notes for reviewers

The extension needs a server. Give the reviewers of both stores the address of a
test server and a way to sign in there; keep both out of this repository. Steps:

1. Open the account page of the test server and sign in.
2. Open the extension on that page: it fills in the server. Press **Connect**,
   allow access to the server and press **Connect extension**.
3. Open any web page, open the extension, press **Publish**, then **Open**.
4. Press Alt+Shift+S on two pages, open the extension and press **Review and
   publish**, then **Publish series**.

## Images

- Screenshots: 1280x800, PNG, one to five.
- Small promo tile for Chrome: 440x280.
- The icon comes from the package.
