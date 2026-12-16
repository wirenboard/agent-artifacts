# Privacy policy of the browser extension

This policy covers the Agent Artifacts extension for Chrome and Firefox. The
extension is free and open source:
<https://github.com/aadegtyarev/agent-artifacts>.

The extension publishes screenshots to an Agent Artifacts server that you
choose. It has no server of its own, and its author receives nothing from it.

## What leaves your browser, and when

Everything goes to the one server you connected. Screenshots are sent only when
you publish them:

- **Publish** sends the screenshot and the page's title, also as part of the
  file name, with the agent and the project you chose.
- **Publish series** sends the screenshots you collected, their captions, the
  time each one was taken, and the title and the address of each page. The
  address goes without its query and its `#` part.
- **Connect** opens the server's own sign-in page. The extension never sees your
  password; the server gives it a key, which it sends back to that server with
  each request and renews there.
- When you open the extension, it asks the server for the names of your agents
  and projects.

There is no analytics, no advertising and no tracking. Nothing is sold, and
nothing is sent to anyone else.

## What stays in your browser

- The server's address, the key, and the agent and project you used last.
- The screenshots of a series, with their captions, times, and the titles and
  addresses of their pages, until you publish or clear them.

**Disconnect** in the extension's settings deletes the key here and asks the
server to revoke it. Removing the extension deletes everything it stored.

## What happens on the server

The server stores what you publish and decides who can open it and for how long.
It is run by you, your company or someone you trust, not by the author of the
extension. Ask whoever runs it about its rules.

## Questions and changes

Ask at <https://github.com/aadegtyarev/agent-artifacts/issues>; do not put
private screenshots there. The history of this file shows every change to the
policy.
