const { spawn } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const { createInterface } = require("node:readline");
const { setTimeout: delay } = require("node:timers/promises");

const STARTUP_TIMEOUT_MS = 15_000;
const QUERY_TIMEOUT_MS = 25_000;
// Slightly longer than the backend allows a model, so its error message arrives first.
const CHAT_TIMEOUT_MS = 190_000;

function startBackend(cwd) {
  const token = randomBytes(32).toString("hex");
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const env = { ...process.env, EARTH_EXPLORER_BACKEND_TOKEN: token };
  const args = ["run", "--project", "backend", "--no-sync", "python", "-B", "-m", "backend.main"];
  const uv = process.platform === "win32" ? "uv.exe" : "uv";
  const child = spawn(uv, args, { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
  const headers = { Authorization: `Bearer ${token}` };

  child.once("error", (error) => {
    console.error("[backend]", error.message);
    lifetime.abort(new Error(error.code === "ENOENT"
      ? "uv is missing from PATH. Install uv, then restart Earth Explorer."
      : "The geocoding service could not start."));
  });
  child.once("exit", (code, exitSignal) => {
    console.log(`[backend] exited (${code ?? exitSignal})`);
    lifetime.abort(new Error("The geocoding service stopped. Run npm run setup and restart Earth Explorer."));
  });
  child.stderr.on("data", (chunk) => process.stderr.write(`[backend] ${chunk}`));

  const port = new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    const lines = createInterface({ input: child.stdout });
    lines.on("line", (line) => {
      console.log(`[backend] ${line}`);
      const match = /^Earth Explorer backend port: (\d{1,5})$/.exec(line);
      const number = Number(match?.[1]);
      if (number > 0 && number <= 65_535) {
        resolve(number);
      }
    });
  });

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
  async function request(path, body, timeoutMs = QUERY_TIMEOUT_MS) {
    const host = await getHost();
    const response = await fetch(`${host}${path}`, {
      method: body ? "POST" : "GET",
      headers: { ...headers, "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
      redirect: "error",
      signal: AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]),
    });
    const payload = await response.json();
    if (!response.ok) {
      throw new Error(typeof payload.detail === "string" ? payload.detail : "The request failed.");
    }
    return payload.result;
  }

  return {
    stop,
    async status() {
      await getHost();
    },
    geocode: (query) => request("/api/query", { action: "geocode", q: query }),
    models: () => request("/api/models"),
    saveServer: (original, server) => request("/api/models/save", { original, server }),
    removeServer: (name) => request("/api/models/remove", { name }),
    useModel: (name) => request("/api/models/use", { name }),
    chat: (model, messages) => request("/api/chat", { model, messages }, CHAT_TIMEOUT_MS),
  };
}

module.exports = { startBackend };
