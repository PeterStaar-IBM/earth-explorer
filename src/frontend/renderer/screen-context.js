// What is open left of the chat, sent with each question so that "this collection" or "this document" has a meaning
// (plan of the chat's screen context, §3). Each view has a provider that reports from its panel's own state, never
// from the page: { mode, status, ...fields }, or null for nothing. The backend checks the fields and looks them up
// (src/backend/earth_explorer/screen_context.py).
const screenContext = (() => {
  const VERSION = 1;
  // Every view in index.html. tests/frontend/screen-context.test.js fails when a view there is not here.
  const SCREEN_VIEWS = ["globe", "models", "services", "tools", "sessions", "jobs", "collections", "library", "assets",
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

  return { VERSION, SCREEN_VIEWS, createScreen };
})();

if (typeof module !== "undefined") {
  module.exports = screenContext;
}
