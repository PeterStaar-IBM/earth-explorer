const { spawn } = require("node:child_process");
const path = require("node:path");
const { randomBytes } = require("node:crypto");
const { createInterface } = require("node:readline");
const { setTimeout: delay } = require("node:timers/promises");

const STARTUP_TIMEOUT_MS = 15_000;
const QUERY_TIMEOUT_MS = 25_000;

// The folder with all the app's data: .local/ in the repository, or the absolute path in EARTH_EXPLORER_HOME.
// It is decided once, here, and given to the backend. docs/data.md describes what is in it.
function dataHome(root) {
  const wanted = (process.env.EARTH_EXPLORER_HOME ?? "").trim();
  if (!wanted) {
    return path.join(root, ".local");
  }
  if (!path.isAbsolute(wanted)) {
    throw new Error(`EARTH_EXPLORER_HOME must be an absolute path, not ${wanted}.`);
  }
  return path.normalize(wanted);
}

// root is the repository. The backend runs in src/backend, where Python finds the package earth_explorer.
function startBackend(root, home = dataHome(root)) {
  const token = randomBytes(32).toString("hex");
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const env = { ...process.env, EARTH_EXPLORER_BACKEND_TOKEN: token, EARTH_EXPLORER_HOME: home };
  // The backend says why it stops, for example when another Earth Explorer uses the same data.
  let stoppedBecause = null;
  const project = path.join(root, "src", "backend");
  const args = ["run", "--project", project, "--no-sync", "python", "-B", "-m", "earth_explorer.main"];
  const uv = process.platform === "win32" ? "uv.exe" : "uv";
  const child = spawn(uv, args, { cwd: project, env, stdio: ["ignore", "pipe", "pipe"] });
  const headers = { Authorization: `Bearer ${token}` };

  child.once("error", (error) => {
    console.error("[backend]", error.message);
    lifetime.abort(new Error(error.code === "ENOENT"
      ? "uv is missing from PATH. Install uv, then restart Earth Explorer."
      : "The geocoding service could not start."));
  });
  // "close" comes after the last line of output, so the reason is known by then.
  // Whether the backend answered once: then it stopped later, for example after a crash, and setup is not the cause.
  let started = false;
  child.once("close", (code, exitSignal) => {
    console.log(`[backend] exited (${code ?? exitSignal})`);
    lifetime.abort(new Error(stoppedBecause ?? (started
      ? "The Earth Explorer backend stopped. Quit Earth Explorer and start it again."
      : "The geocoding service stopped. Run npm run setup and restart Earth Explorer.")));
  });
  child.stderr.on("data", (chunk) => process.stderr.write(`[backend] ${chunk}`));

  const port = new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    const lines = createInterface({ input: child.stdout });
    lines.on("line", (line) => {
      console.log(`[backend] ${line}`);
      stoppedBecause = /^Earth Explorer backend stopped: (.+)$/.exec(line)?.[1] ?? stoppedBecause;
      const match = /^Earth Explorer backend port: (\d{1,5})$/.exec(line);
      const number = Number(match?.[1]);
      if (number > 0 && number <= 65_535) {
        resolve(number);
      }
    });
  });

  // Resolves when the backend has ended, and its lock on the data is free.
  const closed = new Promise((resolve) => child.once("close", resolve));

  function stop(reason = new Error("The geocoding service stopped.")) {
    lifetime.abort(reason);
    child.kill("SIGTERM");
  }

  const timeout = setTimeout(() => {
    stop(new Error("The geocoding service timed out during startup. Check setup and restart."));
  }, STARTUP_TIMEOUT_MS);

  const ready = (async () => {
    try {
      const host = `http://127.0.0.1:${await port}`;
      while (!signal.aborted) {
        try {
          const response = await fetch(`${host}/health`, {
            headers,
            redirect: "error",
            signal: AbortSignal.any([signal, AbortSignal.timeout(1_000)]),
          });
          if (response.ok && (await response.json()).status === "ok") {
            started = true;
            return host;
          }
        } catch {
          // The socket can be open before the application starts accepting requests.
        }
        await delay(150, undefined, { signal });
      }
    } catch (error) {
      console.error("[backend]", signal.reason?.message ?? error.message);
    } finally {
      clearTimeout(timeout);
    }
    return null;
  })();

  async function getHost() {
    const host = await ready;
    signal.throwIfAborted();
    if (!host) throw new Error("The geocoding service is unavailable.");
    return host;
  }

  // Sends a POST when there is a body, and a GET otherwise.
  async function send(path, body, stopSignal) {
    const host = await getHost();
    try {
      return await fetch(`${host}${path}`, {
        method: body ? "POST" : "GET",
        headers: { ...headers, "Content-Type": "application/json" },
        body: body && JSON.stringify(body),
        redirect: "error",
        signal: AbortSignal.any([signal, stopSignal]),
      });
    } catch (error) {
      // A backend that ended answers "fetch failed" before its end is known: wait for it, and say why it ended.
      if (error instanceof TypeError) {
        await Promise.race([closed, delay(1_000)]);
      }
      if (signal.aborted) {
        throw signal.reason;
      }
      throw error;
    }
  }

  // The trace has the requests to services, for the session log.
  async function request(path, body, onTrace) {
    const response = await send(path, body, AbortSignal.timeout(QUERY_TIMEOUT_MS));
    const payload = await response.json();
    if (onTrace) {
      payload.trace?.forEach(onTrace);
    }
    if (!response.ok) {
      throw new Error(typeof payload.detail === "string" ? payload.detail : "The request failed.");
    }
    return payload.result;
  }

  // Passes each event on as it arrives, and returns the last one.
  // The backend limits how long a model can stay silent, so there is no limit here.
  async function stream(path, body, stopSignal, onEvent, onTrace) {
    const response = await send(path, body, stopSignal);
    if (!response.ok) {
      throw new Error("The request failed.");
    }
    const decoder = new TextDecoder();
    let buffer = "";
    for await (const chunk of response.body) {
      buffer += decoder.decode(chunk, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const event of lines.map((line) => JSON.parse(line))) {
        if (event.error) {
          throw new Error(event.error);
        }
        if (event.messages || event.ready) {
          return event;
        }
        if (event.trace) {
          onTrace?.(event.trace);
        } else {
          onEvent?.(event);
        }
      }
    }
    throw new Error("The reply ended early.");
  }

  // The result has the new messages and a status: complete, or incomplete for an answer that broke off. screen: what is open left of the chat (docs/api.md), such as
  // { v: 1, view: "library", mode: "document", status: "ready", document: "3f0c1a2b_v1" }, or null.
  // question: { session, request_id, agent, turns, forward }, from the main process, which knows the session of the window. A job that the
  // model prepares belongs to them, so that the same question makes it once.
  function chat(model, messages, onEvent, onTrace, stopSignal = signal, screen = null, question = {}) {
    // Getting something else ready would only make this answer wait.
    if (preparing && (preparing.name !== model || preparing.agent !== question.agent)) {
      preparing.controller.abort(new Error("A question came first."));
      preparing = null;
    }
    return stream("/api/chat", { model, messages, ...(screen ? { screen } : {}), ...question }, stopSignal, onEvent, onTrace);
  }

  let preparing = null;

  // Loads a model, so that its first answer is faster. Choosing another model or agent stops this, and so does a
  // question to another one.
  function prepare(name, agent, onTrace) {
    preparing?.controller.abort(new Error("Another model or agent was chosen."));
    preparing = { name, agent, controller: new AbortController() };
    return stream("/api/models/prepare", { name, agent }, preparing.controller.signal, null, onTrace);
  }

  return {
    stop,
    closed,
    chat,
    prepare,
    async status() {
      await getHost();
    },
    geocode: (query, onTrace) => request("/api/query", { action: "geocode", q: query }, onTrace),
    models: () => request("/api/models"),
    chatDestination: (agent, model, earlier) => request("/api/chat/destination", { agent, model, earlier }),
    saveServer: (original, server) => request("/api/models/save", { original, server }),
    removeServer: (name) => request("/api/models/remove", { name }),
    setThinking: (name, level) => request("/api/models/thinking", { name, level }),
    setLimits: (name, limits) => request("/api/models/limits", { name, limits }),
    setTask: (task, role, model) => request("/api/models/task", { task, role, model }),
    settings: () => request("/api/settings"),
    saveSettings: (settings) => request("/api/settings/save", { settings }),
    services: () => request("/api/services"),
    saveService: (id, { enabled, url, key, approve }) => request("/api/services/save", { id, enabled, url, key, approve }),
    tools: (agent, model) => request(`/api/tools${pageQuery(null, { agent, model })}`),
    saveTool: (name, enabled, agent, model) => request("/api/tools/save", { name, enabled, agent, model }),
    agents: (model) => request(`/api/agents${pageQuery(null, { model })}`),
    saveAgent: (id, settings, revision, model, check) => request("/api/agents/save", { id, settings, revision, model, check }),
    addAgent: (settings, revision, model, check) => request("/api/agents/add", { settings, revision, model, check }),
    removeAgent: (id, revision, model) => request("/api/agents/remove", { id, revision, model }),
    saveDefaultAgent: (id, model) => request("/api/agents/default", { id, model }),
    assets: (cursor, collection) => request(`/api/assets${pageQuery(cursor, { collection })}`),
    byReference: (reference, kind) => request(`/api/assets/by-reference/${encodeURIComponent(reference)}?kind=${kind}`),
    assetMarkers: (assets, selection) => request("/api/assets/markers", { assets, selection }),
    assetRows: (page) => request("/api/assets/rows", page),
    createAsset: (title, columns) => request("/api/assets/create", { title, columns }),
    editAsset: (asset, columns, rows) => request("/api/assets/edit", { asset, columns, rows }),
    copyAsset: (asset) => request("/api/assets/copy", { asset }),
    deleteAsset: (id, version) => request("/api/assets/delete", { id, version }),
    library: (cursor, collection, query, model, pipeline) =>
      request(`/api/library${pageQuery(cursor, { collection, query, model, pipeline })}`),
    // The presets that --model can use on this computer, for the completion and /services.
    vlmModels: () => request("/api/vlm-models"),
    // Collections of documents and tables, named by their name or short id.
    collections: (cursor, topic) => request(`/api/collections${pageQuery(cursor, { topic })}`),
    collectionMembers: (collection, cursor, kind) =>
      request(`/api/collections/members${pageQuery(cursor, { collection, kind })}`),
    changeCollection: (body) => request("/api/collections/change", body),
    deleteDocuments: (body) => request("/api/library/delete", body),
    reconvert: (body) => request("/api/library/reconvert", body),
    addDocument: (url) => request("/api/library/add", { url }),
    viewDocument: (reference) => request("/api/library/view", { reference }),
    documentSection: (reference, heading) => request("/api/library/section", { reference, heading }),
    thumbnail: (reference) => request("/api/library/thumbnail", { reference }),
    picture: (reference, number) => request("/api/library/picture", { reference, number }),
    materials: (reference) => request("/api/library/materials", { reference }),
    picturePlaces: (reference, number) => request("/api/library/picture-places", { reference, number }),
    tableRows: (reference, table) => request("/api/library/table-rows", { reference, table }),
    documentTable: (reference, table, title) => request("/api/library/table", { reference, table, title }),
    deleteDocument: (id, version) => request("/api/library/delete", { id, version }),
    editMetadata: (document, set, remove) => request("/api/library/metadata", { document, set, remove }),
    useModel: (name) => request("/api/models/use", { name }),
    // Background work (jobs.py): a page of jobs, one job, a page of its items, and a change.
    jobs: (kind, cursor, hidden, state) => request(`/api/jobs?${new URLSearchParams({
      ...(kind ? { kind } : {}), ...(cursor ? { cursor } : {}), ...(hidden ? { hidden: "true" } : {}), ...(state ? { state } : {}),
    })}`),
    job: (number) => request(`/api/jobs/${jobNumber(number)}`),
    jobItems: (number, state, cursor) => request(`/api/jobs/${jobNumber(number)}/items?${new URLSearchParams({
      ...(state ? { state } : {}), ...(cursor ? { cursor } : {}),
    })}`),
    changeJob: (action, job, revision, kind, selection, approval, review) =>
      request("/api/jobs/change", { action, job, revision, kind, selection, approval, review }),
    jobResults: (reference, state, cursor, ordinal) => request(`/api/jobs/${jobNumber(reference)}/results?${new URLSearchParams({
      ...(state ? { state } : {}), ...(cursor ? { cursor } : {}), ...(ordinal ? { ordinal } : {}),
    })}`),
    jobResult: (reference, change) => request(`/api/jobs/${jobNumber(reference)}/results/${encodeURIComponent(change)}`),
    jobHeadings: (reference, ordinal) => request(`/api/jobs/${jobNumber(reference)}/headings?${new URLSearchParams({ ordinal })}`),
    jobEvidence: (reference, evidence) =>
      request(`/api/jobs/${jobNumber(reference)}/evidence/${encodeURIComponent(evidence)}`),
    jobWritten: (reference) => request(`/api/jobs/${jobNumber(reference)}/written`),
    jobSession: (session) => request(`/api/jobs/sessions/${encodeURIComponent(session)}`),
    analysisOperations: () => request("/api/jobs/operations"),
    prepareAnalysis: (body) => request("/api/jobs/analysis", body),
    agentTasks: () => request("/api/jobs/tasks"),
    prepareTask: (body) => request("/api/jobs/task", body),
    // Files and folders for the library: a job that scans them and waits for Start.
    addFiles: (body) => request("/api/library/add", body),
    // The session logs. The entries of one session must be sent one after the other: see session-log.js.
    appendSession: (body) => request("/api/sessions/append", body),
    holdSession: (id, file, entry) => request("/api/sessions/hold", { id, file, entry }),
    closeSession: (id) => request("/api/sessions/close", { id }),
    sessions: (cursor) => request(`/api/sessions${pageQuery(cursor)}`),
    readSession: (file) => request("/api/sessions/read", { file }),
    sessionData: (file, name) => request("/api/sessions/data", { file, name }),
    showSessionData: (file, name) => request("/api/sessions/show", { file, name }),
  };
}

// A job for a path: its number, or its UUID or the first 8 characters of it. Never anything else.
function jobNumber(number) {
  if (Number.isInteger(number) && number >= 1) {
    return number;
  }
  if (typeof number === "string" && /^[0-9a-f]{8}[0-9a-f-]{0,28}$/i.test(number)) {
    return number.toLowerCase();
  }
  throw new Error("Give the number of a job, such as 12, or its UUID.");
}

// The page of a list after the cursor, or its first page; with filters such as a collection, when they are text.
function pageQuery(cursor, filters = {}) {
  const query = Object.entries({ cursor, ...filters }).filter(([, value]) => typeof value === "string" && value);
  return query.length ? `?${new URLSearchParams(query)}` : "";
}

module.exports = { dataHome, startBackend };
