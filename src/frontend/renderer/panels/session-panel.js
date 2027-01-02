// The Sessions view: one row for each saved session, as in the Library, and a timeline of the chosen one with its JSON.

function formatSize(bytes) {
  return bytes < 1_000_000 ? `${Math.max(1, Math.round(bytes / 1000))} KB` : `${(bytes / 1_000_000).toFixed(1)} MB`;
}

// One line that says what happened in an entry.
function describeEntry(entry) {
  const seconds = entry.seconds === undefined ? null : `${entry.seconds} s`;
  const parts = {
    session: () => [entry.id],
    system: () => [`Prompt and ${entry.tools.length} tools`],
    model_request: () => [`Step ${entry.step}`, `${entry.messages} messages to ${entry.model}`],
    model_response: () => [`Step ${entry.step}`, entry.finishReason, seconds],
    model_load: () => [entry.model, seconds],
    warm_up: () => [`The model read the prompt and the tools`, seconds],
    agent_request: () => [entry.agent, `Step ${entry.step}`, `${entry.messages} messages to ${entry.model}`],
    agent_response: () => [entry.agent, `Step ${entry.step}`, entry.finishReason, seconds],
    agent_tool_call: () => [entry.agent, entry.title, entry.details],
    agent_tool_result: () => [entry.agent, entry.summary],
    tool_call: () => [entry.name, JSON.stringify(entry.arguments)],
    tool_result: () => [entry.name, entry.summary, seconds],
    api_request: () => [entry.service, `${entry.method} ${entry.url}`],
    api_response: () => [entry.service, entry.error ?? entry.status, seconds, entry.bytes === undefined ? null : formatSize(entry.bytes)],
    api_cached: () => [entry.service, `${entry.parameters.q} (already looked up)`],
    place: () => [entry.name],
    markers: () => entry.sets.map(({ title, found }) => `${title} (${found.toLocaleString("en")})`),
    asset: () => [entry.action, entry.title, `version ${entry.version}`,
      entry.document ? "document" : `${entry.rows.toLocaleString("en")} rows`],
    circle: () => [entry.label],
    shapes: () => [entry.label, entry.features.map(({ name }) => name).join(", ")],
    chart: () => [entry.title],
    finished: () => [entry.status, seconds, entry.error],
    tool: () => [entry.title, entry.details, entry.result],
  }[entry.type] ?? (() => [entry.text]);
  let text;
  try {
    text = parts().filter((part) => part !== null && part !== undefined).join(" · ");
  } catch {
    text = "";  // The file may have been edited by hand.
  }
  return text.replace(/\s+/g, " ").slice(0, 300);
}

const DATA_LABELS = { model_request: "full request", api_response: "raw response" };

function createSessionPanel({ element, call, isOpen, onOpen }) {
  const message = element.querySelector(".page-message");
  const file = element.querySelector(".page-file");
  const list = element.querySelector("#session-list");
  const rows = list.querySelector(".card-list");
  const details = element.querySelector("#session-details");
  const title = details.querySelector("h3");
  const timeline = details.querySelector(".timeline");
  const expand = details.querySelector("#expand-session");
  // What is drawn, for the chat, and which request may draw it (screen-context.js).
  const state = screenContext.createViewState({ mode: "list" });
  const back = details.querySelector("#close-session");
  const pager = createListPager(rows, { onMore: (cursor) => more(cursor), onRefresh: () => load() });
  // The menu of a row (detail-view.js).
  const rowMenu = createRowMenu(element);
  // The session on screen, and its row.
  let opened = null;

  const dateTime = (time) => new Date(time).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

  function continueSession({ id, file, summary }) {
    onOpen({ id: id ?? file, file, title: summary });
  }

  // One row, as in the Library: the day it started as its picture, what it was about, one line with when it started
  // and last changed, its ID and the window that has it open, and a menu.
  function drawRow(session) {
    const started = new Date(session.started);
    const day = Number.isNaN(started.getTime()) ? "–"
      : started.toLocaleDateString("en", { month: "short", day: "numeric" }).toUpperCase();
    const shortId = session.id?.slice(0, 8);
    const openIn = isOpen(session.id);
    const changed = session.updated && session.updated !== session.started ? `last change ${dateTime(session.updated)}` : null;
    const row = listRow({
      picture: labelPicture(day, "session-day"),
      title: session.summary ?? "A session without a question",
      line: [session.id ? rowId(session.id) : "no ID (older session)", " · ",
        [dateTime(session.started), changed, openIn ? `open (${openIn})` : null].filter(Boolean).join(" · ")],
      onOpen: () => show(session, row.querySelector(".document-title")),
      menu: (_, anchor) => rowMenu.open(anchor, [
        { text: "Show the timeline", action: () => show(session, anchor) },
        { text: "Continue", action: () => continueSession(session) },
        ...(shortId ? [{ text: `Copy the ID (${shortId})`, action: () => navigator.clipboard.writeText(session.id)
          .then(() => { message.textContent = `Copied ${session.id}.`; })
          .catch((error) => { message.textContent = error.message; }) }] : []),
      ]),
    });
    return row;
  }

  // The large data of an entry is only loaded when it is wanted.
  function drawData(session, entry) {
    const open = document.createElement("button");
    open.type = "button";
    open.className = "text-button";
    open.textContent = `Show the ${DATA_LABELS[entry.type] ?? "map data"}`;
    open.addEventListener("click", async () => {
      open.disabled = true;
      const content = document.createElement("pre");
      content.className = "session-json";
      content.tabIndex = 0;
      try {
        const { text, length } = await call("showSessionData", session.file, entry.data);
        content.textContent = text;
        if (text.length < length) {
          content.append(`\n\n… The first ${text.length.toLocaleString("en")} of ${length.toLocaleString("en")} characters. `
            + `The complete data is in ${session.file.replace(/\.jsonl$/, ".data")}/${entry.data}.`);
        }
        open.replaceWith(content);
      } catch (error) {
        open.textContent = error.message;
      }
    });
    return open;
  }

  function drawEntry(session, entry) {
    const block = document.createElement("details");
    const summary = document.createElement("summary");
    const time = document.createElement("time");
    const date = new Date(entry.time);
    time.textContent = Number.isNaN(date.getTime()) ? "–" : date.toLocaleTimeString("en-GB");
    const type = document.createElement("strong");
    type.textContent = entry.type;
    const text = document.createElement("span");
    text.textContent = describeEntry(entry);
    summary.append(time, type, text);
    const json = document.createElement("pre");
    json.className = "session-json";
    json.textContent = JSON.stringify(entry, null, 2);
    block.append(summary, json);
    if (entry.data) {
      block.append(drawData(session, entry));
    }
    return block;
  }

  async function show(session, button) {
    const current = state.begin({ mode: "detail" });
    message.textContent = "";
    try {
      const entries = await call("session", session.file);
      if (!state.isLatest(current)) {
        return;
      }
      opened = { session, button };
      title.textContent = session.summary ?? session.id ?? session.file;
      details.querySelector(".detail-origin").textContent = [dateTime(session.started), session.id ?? session.file]
        .join(" · ");
      timeline.replaceChildren(...entries.map((entry) => drawEntry(session, entry)));
      expand.textContent = "Expand all";
      list.hidden = true;
      details.hidden = false;
      openDetail(element, () => back.click());
      element.scrollTop = 0;
      back.focus();
      state.drawn(current, { session: session.id ?? session.file });
    } catch (error) {
      if (state.isLatest(current)) {
        message.textContent = error.message;
        state.failed(current);
      }
    }
  }

  function close() {
    details.hidden = true;
    closeDetail(element);
    timeline.replaceChildren();
    list.hidden = false;
  }

  back.addEventListener("click", () => {
    close();
    state.show({ mode: "list" });
    opened?.button.focus();
  });
  expand.addEventListener("click", () => {
    const open = expand.textContent === "Expand all";
    for (const block of timeline.children) {
      block.open = open;
    }
    expand.textContent = open ? "Collapse all" : "Expand all";
  });
  details.querySelector("#continue-session").addEventListener("click", () => continueSession(opened.session));

  // The first page of the sessions.
  async function load() {
    const current = state.begin({ mode: "list" });
    close();
    message.textContent = "Loading the sessions…";
    try {
      const page = await call("sessions");
      if (!state.isLatest(current)) {
        return;
      }
      rows.replaceChildren(...page.sessions.map(drawRow));
      pager.update(page, true);
      message.textContent = page.sessions.length ? "" : "No sessions yet.";
      file.textContent = `${page.total.toLocaleString("en")} session${page.total === 1 ? "" : "s"}. Saved in ${page.directory}`;
      state.drawn(current);
    } catch (error) {
      if (state.isLatest(current)) {
        message.textContent = error.message;
        state.failed(current);
      }
    }
  }

  async function more(cursor) {
    const current = state.more();
    if (current === null) {
      return;
    }
    try {
      const page = await call("sessions", cursor);
      if (state.isLatest(current)) {
        rows.append(...page.sessions.map(drawRow));
        pager.update(page, false);
      }
    } catch (error) {
      if (state.isLatest(current)) {
        message.textContent = error.message;
      }
    }
  }

  // asking: the session whose question this is, so that its own log is not taken for another session.
  return { load, screen: (asking) => sessionScreen(state.now, asking) };
}

// What the Sessions view shows, for the chat (screen-context.js): the list, or one session by its ID, marked when it
// is the session that asks. Never its messages. While loading or after an error, only the mode and status.
function sessionScreen({ mode, status, session }, asking = null) {
  if (status !== "ready") {
    return { mode, status };
  }
  if (mode === "list") {
    return { mode, status };
  }
  // An ID as the backend takes it (a UUID, or the file name of an older session); anything else is not sent.
  if (typeof session !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$/.test(session)) {
    return null;
  }
  return { mode, status, session, ...(session === asking ? { current: true } : {}) };
}

if (typeof module !== "undefined") {
  module.exports = { describeEntry, sessionScreen };
}
