// Signs in: the popup closes when the sign-in window opens, so this page finishes the job.
// OAuth with PKCE (S256), the same exchange as artifacts_cli.py login; the account key is kept
// in storage.local and never shown to pages.
const api = globalThis.browser ?? chrome;
const b64url = bytes => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const random = n => b64url(crypto.getRandomValues(new Uint8Array(n)));

async function connect(server) {
  const redirect = api.identity.getRedirectURL();
  const verifier = random(48), state = random(16);
  const challenge = b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
  const url = new URL("/oauth/authorize", server);
  url.search = new URLSearchParams({ response_type: "code", client_id: "artifacts-extension", redirect_uri: redirect,
    state, code_challenge: challenge, code_challenge_method: "S256" });
  const back = new URL(await api.identity.launchWebAuthFlow({ url: url.href, interactive: true }));
  if (back.searchParams.get("state") !== state || !back.searchParams.get("code")) throw new Error("denied");
  const res = await fetch(new URL("/oauth/token", server), { method: "POST", body: new URLSearchParams({
    grant_type: "authorization_code", code: back.searchParams.get("code"), redirect_uri: redirect,
    client_id: "artifacts-extension", code_verifier: verifier }) });
  const token = await res.json();
  if (!res.ok || !token.account_key) throw new Error("no key");
  await api.storage.local.set({ server, key: token.access_token, refresh: token.refresh_token });
}

api.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg.type !== "connect") return false;
  connect(msg.server).then(() => reply({ ok: true }), e => reply({ ok: false, error: String(e.message || e) }));
  return true;
});
