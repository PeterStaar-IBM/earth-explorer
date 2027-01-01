// What is open left of the chat, sent with each question so that "this collection" or "this document" has a meaning
// (plan of the chat's screen context, §3). Each view has a provider that reports from its panel's own state, never
// from the page: { mode, status, ...fields }, or null for nothing. The backend checks the fields and looks them up
// (src/backend/earth_explorer/screen_context.py).
const screenContext = (() => {
  const VERSION = 1;
  // Every view in index.html. tests/frontend/screen-context.test.js fails when a view there is not here.
  const SCREEN_VIEWS = ["globe", "models", "services", "tools", "settings", "agents", "sessions", "jobs", "collections", "library", "assets",
    "diagnostics"];
  // A snapshot is a few references and names: more than this is a mistake, and nothing is sent.
  const MAX_BYTES = 4000;

  // providers: one function for each view in SCREEN_VIEWS. activeView: the name of the view that is shown.
  // Returns snapshot(): a fresh copy for the view that is shown now, or null.
  function createScreen({ activeView, providers, onProblem = (problem) => console.error(problem) }) {
    const missing = SCREEN_VIEWS.filter((view) => typeof providers[view] !== "function");
    const unknown = Object.keys(providers).filter((view) => !SCREEN_VIEWS.includes(view));
    if (missing.length || unknown.length) {
      onProblem(new Error(`Screen providers: missing ${missing.join(", ") || "none"}, unknown ${unknown.join(", ") || "none"}.`));
    }

    return function snapshot() {
      const view = activeView();
      if (!SCREEN_VIEWS.includes(view) || typeof providers[view] !== "function") {
        return null;
      }
      let found;
      try {
        found = providers[view]();
      } catch (error) {
        onProblem(error);
        return null;
      }
      if (!found || typeof found !== "object" || typeof found.mode !== "string") {
        return null;
      }
      // A copy, so that nothing the panel changes later reaches the question that was sent.
      const text = JSON.stringify({ ...found, v: VERSION, view });
      if (text.length > MAX_BYTES) {
        onProblem(new Error(`The ${view} view reported ${text.length} characters for the chat.`));
        return null;
      }
      const { v, view: name, ...fields } = JSON.parse(text);
      return { v, view: name, ...fields };
    };
  }

  // What a view has drawn, and which request may change it: only the latest. begin() starts a request that replaces
  // what is shown (nothing is confirmed until drawn), more() one that adds rows to it (it stays), show() draws at once
  // without a request, such as the list again after ←. An older answer that arrives later changes nothing.
  function createViewState(fields = {}) {
    let latest = 0;
    let now = { ...fields, status: "loading" };
    return {
      begin(next) {
        latest += 1;
        now = { ...next, status: "loading" };
        return latest;
      },
      // More of what is drawn: a next page, or a quiet refresh. Null while something else is opening: the old view's
      // Show more or a poll must not cancel the opening, which would then never draw nor leave loading (Codex's
      // review, R7). A caller does nothing with null.
      more() {
        if (now.status === "loading") {
          return null;
        }
        latest += 1;
        return latest;
      },
      isLatest: (ticket) => ticket !== null && ticket === latest,
      drawn(ticket, next = {}) {
        if (ticket === latest) {
          now = { ...now, ...next, status: "ready" };
        }
      },
      failed(ticket) {
        if (ticket === latest && now.status === "loading") {
          now = { ...now, status: "error" };
        }
      },
      show(next) {
        latest += 1;
        now = { ...next, status: "ready" };
      },
      get now() { return now; },
    };
  }

  const REFERENCE = /^[0-9a-f]{8}_v[1-9]\d{0,5}$/;
  const MAX_ASSETS = 20;

  // What the globe shows, for the chat, from the session's map (session-restore.js): the highlighted place by its
  // name, the tables whose results are on it (the latest 20), and the result that is selected. Not the camera.
  function globeScreen(map, selected = null) {
    const name = map?.place?.display_name ?? map?.place?.name;
    const assets = [...new Set((map?.assets ?? []).filter((item) => typeof item === "string" && REFERENCE.test(item)))]
      .slice(-MAX_ASSETS);
    const { name: title, lat, lon } = selected ?? {};
    const chosen = typeof title === "string" && title.trim() && [lat, lon].every(Number.isFinite)
      && Math.abs(lat) <= 90 && Math.abs(lon) <= 180;
    return {
      mode: "map", status: "ready",
      ...(typeof name === "string" && name.trim() ? { place: name } : {}),
      ...(assets.length ? { assets } : {}),
      ...(chosen ? { marker: { name: title.slice(0, 200), lat, lon } } : {}),
    };
  }

  return { VERSION, SCREEN_VIEWS, createScreen, createViewState, globeScreen };
})();

if (typeof module !== "undefined") {
  module.exports = screenContext;
}
