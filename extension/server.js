// The server as the extension's account: the account key, refreshed once on a 401; a key that cannot
// be refreshed is revoked. The popup and the series tab pass their state (server, key, refresh). Another
// page may have changed what is saved meanwhile: a key saved since is used, a disconnection or another
// server ends the call, and only the key this call sent is ever dropped. Below it, what both pages say
// about a project, its owner and a file's lifetime.
globalThis.Server = {
  async call(S, path, init = {}) {
    const store = (globalThis.browser ?? chrome).storage.local;
    const send = () => fetch(S.server + path, { ...init, headers: { ...init.headers, Authorization: "Bearer " + S.key } });
    const sent = S.key, res = await send();
    if (res.status !== 401) return res;
    const now = await store.get(["server", "key", "refresh"]);
    if (now.server !== S.server) throw new Error("changed");
    if (!now.key) { S.key = undefined; throw new Error("revoked"); }
    if (now.key !== sent) { S.key = now.key; S.refresh = now.refresh; return send(); }
    const body = new URLSearchParams({ grant_type: "refresh_token", refresh_token: S.refresh, client_id: "artifacts-extension" });
    const fresh = await fetch(S.server + "/oauth/token", { method: "POST", body });
    if (!fresh.ok) { // S first: a page listening to the store sees its own key go, not a disconnection
      const mine = (await store.get("key")).key === sent;
      S.key = undefined;
      if (mine) await store.remove(["key", "refresh"]);
      throw new Error("revoked");
    }
    const token = await fresh.json();
    S.key = token.access_token; S.refresh = token.refresh_token ?? S.refresh;
    await store.set({ key: S.key, refresh: S.refresh });
    return send();
  },

  // Agents of one account share their projects: the one that owns a project is named when it is not
  // the chosen agent, and a file published there is its file, in its space.
  projectName: p => p.agent ? `${p.title} · ${p.agent}` : p.title,
  owner: S => S.projects.find(p => p.id === S.project)?.agent ?? S.agent,
  published(S) {
    const project = S.projects.find(p => p.id === S.project);
    return `${Server.owner(S)} · ${project ? project.title : "No project, kept " + Server.kept(S.ttl)}`;
  },
  // The server's lifetime of a file outside projects, set in whole hours.
  kept(seconds) {
    const hours = Math.round(seconds / 3600);
    return hours > 0 ? `${hours} ${hours === 1 ? "hour" : "hours"}` : "for a limited time";
  },
};
