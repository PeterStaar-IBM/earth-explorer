// Opens what a tool asks for left of the chat (show_view, and the four tools of the map), but never under the
// hands of the user: who went elsewhere since the question, or is editing, gets a button instead.
const { createNavigator, reached, destinationName } = (() => {
  // Whether the view shows what was asked for, from what it reports itself (screen-context.js).
  function reached(wanted, screen) {
    if (!screen || screen.view !== wanted.view || screen.status !== "ready") {
      return false;
    }
    if (wanted.view === "globe") {
      return true;
    }
    const part = wanted.picture ? ["picture", wanted.picture] : wanted.table ? ["table", wanted.table] : [];
    const fields = ["collection_id", "job", "document", "asset", "state"];
    // A list without a filter was asked for: a filter that is left over is not it.
    const filters = ["topic", "kind", "search", "model", "pipeline"];
    return fields.every((name) => screen[name] === wanted[name]) && filters.every((name) => screen[name] === undefined)
      && screen.part?.kind === part[0] && screen.part?.number === part[1];
  }

  function destinationName({ view, job, state, document, picture, table, asset, collection_id: collection }) {
    return job ? `job #${job}` : picture ? `picture ${picture}` : table ? `table ${table}` : document ? "the document"
      : asset ? "the table" : collection ? "the collection" : state ? `the jobs: ${state.replaceAll("_", " ")}`
        : { collections: "the collections", jobs: "the jobs", library: "the library", assets: "the tables", globe: "the globe" }[view];
  }

  // active(): the session on screen. isEditing(view): something typed in this view, or in the one on screen, is not
  // saved. open(destination): opens it, and ends when it is drawn. screen(): what is on screen.
  function createNavigator({ active, isEditing, open, screen }) {
    let moves = 0;
    let latest = 0;

    // Why a tool may not open this view now, or null. asked: the moves when the question was asked.
    function held({ session, asked, view }) {
      return session !== active() ? "session" : moves !== asked ? "moved" : isEditing(view) ? "editing" : null;
    }

    // Opens a destination, and says what became of it: opened, deferred (the user gets a button), failed or
    // superseded (the user, or a later request, went elsewhere while it loaded).
    async function go({ session, asked, isCurrent = () => true, destination }) {
      if (!isCurrent()) {
        return { outcome: "superseded" };
      }
      const reason = held({ session, asked, view: destination.view });
      if (reason) {
        return { outcome: "deferred", reason };
      }
      const current = ++latest;
      let problem = null;
      try {
        await open(destination);
      } catch (error) {
        problem = error.message;
      }
      if (current !== latest || moves !== asked || session !== active() || !isCurrent()) {
        return { outcome: "superseded" };
      }
      return !problem && reached(destination, screen()) ? { outcome: "opened" } : { outcome: "failed", ...(problem ? { reason: problem } : {}) };
    }

    return {
      // The user opened something, with a click or a command.
      moved() {
        moves += 1;
      },
      get moves() { return moves; },
      held,
      go,
      // The button of a request that waited: a click is the user's own choice.
      async choose(destination) {
        moves += 1;
        return go({ session: active(), asked: moves, destination });
      },
    };
  }

  return { createNavigator, reached, destinationName };
})();

if (typeof module !== "undefined") {
  module.exports = { createNavigator, reached, destinationName };
}
