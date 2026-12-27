// The Sessions view: a table of the saved sessions, and a timeline of the chosen one with its JSON.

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
  const rows = list.querySelector("tbody");
  const details = element.querySelector("#session-details");
  const title = details.querySelector("h3");
  const timeline = details.querySelector(".timeline");
  const expand = details.querySelector("#expand-session");
  let latest = 0;
  const back = details.querySelector("#close-session");
  const pager = createListPager(rows.closest("table"), { onMore: (cursor) => more(cursor), onRefresh: () => load() });
  // The session on screen, and its row.
  let opened = null;

  function cell(...content) {
    const node = document.createElement("td");
    node.append(...content);
    return node;
  }

  function drawRow(session) {
    const row = document.createElement("tr");
    const open = document.createElement("button");
    open.type = "button";
    open.className = "session-id";
    open.textContent = session.id ?? "No ID (older session)";
    const time = new Date(session.started).toLocaleString([], { dateStyle: "medium", timeStyle: "medium" });
    row.append(cell(open), cell(time, isOpen(session.id) ? ` (${isOpen(session.id)})` : ""), cell(session.summary ?? "–"));
    // Clicks on the button also arrive here.
    row.addEventListener("click", () => show(session, open));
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
    const current = ++latest;
    message.textContent = "";
    try {
      const entries = await call("session", session.file);
      if (current !== latest) {
        return;
      }
      opened = { session, button };
      title.textContent = session.id ?? session.file;
      timeline.replaceChildren(...entries.map((entry) => drawEntry(session, entry)));
      expand.textContent = "Expand all";
      list.hidden = true;
      details.hidden = false;
      openDetail(element, () => back.click());
      element.scrollTop = 0;
      back.focus();
    } catch (error) {
      if (current === latest) {
        message.textContent = error.message;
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
    opened?.button.focus();
  });
  expand.addEventListener("click", () => {
    const open = expand.textContent === "Expand all";
    for (const block of timeline.children) {
      block.open = open;
    }
    expand.textContent = open ? "Collapse all" : "Expand all";
  });
  details.querySelector("#continue-session").addEventListener("click", () => {
    const { id, file, summary } = opened.session;
    onOpen({ id: id ?? file, file, title: summary });
  });

  // The first page of the sessions.
  async function load() {
    const current = ++latest;
    close();
    message.textContent = "Loading the sessions…";
    try {
      const page = await call("sessions");
      if (current !== latest) {
        return;
      }
      rows.replaceChildren(...page.sessions.map(drawRow));
      pager.update(page, true);
      message.textContent = page.sessions.length ? "" : "No sessions yet.";
      file.textContent = `${page.total.toLocaleString("en")} session${page.total === 1 ? "" : "s"}. Saved in ${page.directory}`;
    } catch (error) {
      if (current === latest) {
        message.textContent = error.message;
      }
    }
  }

  async function more(cursor) {
    const current = ++latest;
    try {
      const page = await call("sessions", cursor);
      if (current === latest) {
        rows.append(...page.sessions.map(drawRow));
        pager.update(page, false);
      }
    } catch (error) {
      if (current === latest) {
        message.textContent = error.message;
      }
    }
  }

  return { load };
}

if (typeof module !== "undefined") {
  module.exports = { describeEntry };
}
