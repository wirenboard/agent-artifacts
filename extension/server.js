// The server as the extension's account: the account key, refreshed once on a 401; a key that cannot
// be refreshed is revoked. The popup and the series tab pass their state (server, key, refresh). Another
// page may have changed what is saved meanwhile: a key saved since is used, a disconnection or another
// server ends the call, and only the key this call sent is ever dropped. Below it, what both pages load and
// say about the chosen agent, a project's owner and a file's lifetime.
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

  // For the chosen agent: the projects it may publish into, the one it used last, where the account keeps
  // other files, its file limit and how long a file outside projects is kept. Without the limits a file can still be published. An answer for
  // an agent no longer chosen, a failure too, is dropped. After a failure no projects are left: the ones
  // before are named as another agent sees them. While S.loading the form cannot be published.
  async loadAgent(S) {
    const { agent } = S;
    S.loading = true;
    const read = async (path, none) => {
      const res = await Server.call(S, path, { headers: { "X-Artifacts-Agent": agent } });
      return res.ok ? res.json() : none;
    };
    const found = { projects: [], places: undefined, project: "", limit: 0, ttl: undefined };
    let failed;
    try {
      const [projects, { limits, places }] = await Promise.all([read("/api/v1/projects", []), read("/api/v1/me", {}).catch(() => ({}))]);
      const last = (await (globalThis.browser ?? chrome).storage.local.get("last")).last ?? {};
      Object.assign(found, { projects, places: places?.own_folder_url ? places : undefined,
        limit: limits?.max_file_bytes ?? 0, ttl: limits?.ttl_seconds });
      found.project = projects.some(p => p.id === last[agent]) ? last[agent] : found.places ? "@" + found.places.default : "";
    } catch (e) { failed = e; }
    if (S.agent !== agent) return;
    Object.assign(S, found, { loading: false });
    if (failed) throw failed;
  },

  // Agents of one account share their projects: the one that owns a project is named when it is not
  // the chosen agent, and a file published there is its file, in its space. A person with a folder of
  // their own chooses it or the shared one in the same list: "@own", "@shared", and "@ask" until then.
  projectName: (S, p) => [p.title, p.agent, S.places && p.place === "own" && "my folder"].filter(Boolean).join(" · "),
  choices(S) {
    const projects = S.projects.map(p => [p.id, Server.projectName(S, p)]);
    if (!S.places) return [...projects, ["", "No project"]];
    const none = [["@own", "No project · my folder"], ["@shared", "No project · shared folder"]];
    if (S.places.default === "shared") none.reverse();
    return [...(S.project === "@ask" ? [["@ask", "Choose a project or a folder"]] : []), ...none, ...projects];
  },
  note(S) {
    if (S.project === "@ask") return "Your account asks each time where to save a file.";
    if (S.project && S.project[0] !== "@") return "";
    const own = S.project === "@own" ? " You set who can open it in Google Drive." : "";
    return `Without a project the file is kept ${Server.kept(S.ttl)}.${own}`;
  },
  owner: S => S.projects.find(p => p.id === S.project)?.agent ?? S.agent,
  published(S) {
    const project = S.projects.find(p => p.id === S.project);
    const none = { "@own": "No project · my folder", "@shared": "No project · shared folder" }[S.project] ?? "No project";
    return `${Server.owner(S)} · ${project ? project.title : none + ", kept " + Server.kept(S.ttl)}`;
  },
  // The server's lifetime of a file outside projects, in whole hours, never more than it is; null is none.
  kept(seconds) {
    if (seconds === null) return "until deleted";
    const hours = Math.floor(seconds / 3600);
    return hours > 0 ? `${hours} ${hours === 1 ? "hour" : "hours"}` : "for a limited time";
  },

  // One upload as the chosen agent into the chosen project: the file's link, or an Error "refused" with
  // the answer's status, code and, for another agent's full space, that agent.
  async upload(S, { file, name, title, key }) {
    const form = new FormData();
    form.append("file", file, name);
    form.append("name", name);
    form.append("title", title);
    if (S.project[0] === "@") form.append("place", S.project.slice(1));
    else if (S.project) form.append("project", S.project);
    const headers = { "X-Artifacts-Agent": S.agent, "Idempotency-Key": key };
    const res = await Server.call(S, "/api/v1/artifacts", { method: "POST", body: form, headers });
    if (res.ok) return (await res.json()).url;
    const { error, agent } = await res.json().catch(() => ({}));
    if (["place_required", "no_own_folder"].includes(error)) { // set anew in the account: show that, and choose no project instead
      await Server.loadAgent(S).catch(() => {});
      S.project = S.places ? "@ask" : "";
    }
    throw Object.assign(new Error("refused"), { status: res.status, code: error, agent });
  },

  // What a failed upload of a "screenshot" or a "series" means: [whether Retry helps, the line]. A
  // refusal, which a Retry would only repeat (it made no file), gets a next step of its own.
  failure(S, e, what) {
    const { status = 0, code = "", agent } = e, could = `Could not publish the ${what}. `;
    if (e.message === "busy") return [true, could + "Try again."]; // a series: frames kept coming while it was built
    if (e.message !== "refused" || status >= 500 && status !== 507 || status === 408 || code === "idempotency_in_progress") {
      return [true, could + "Check the connection and try again."];
    }
    if (status === 429) return [true, could + "Wait a minute and try again."];
    if (status === 413) return [false, `The ${what} is over the server's limit for one file.${what === "series" ? " Remove frames and try again." : ""}`];
    if (code === "quota_exceeded") return [false, `${could}The space of ${agent ?? Server.owner(S)} is full: delete some of its files and try again.`];
    if (code === "storage_full") return [false, could + "The server is out of space. Ask its administrator."];
    if (status === 403) return [false, could + "This agent cannot publish now. Choose another agent."];
    if (code === "no_own_folder") return [false, could + "Your own folder is no longer used. Without a project the file now goes to the shared folder."];
    if (code === "place_required") return [false, could + "Choose where to save it."];
    if (status === 404 || code === "archived") return [false, could + "The project is no longer available. Choose another project."];
    return [false, could + "Try again."];
  },
};
