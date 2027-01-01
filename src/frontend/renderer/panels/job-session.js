// The session of one document in an analysis job, under its row in Jobs: each request to the model with its messages,
// each answer as it came, and what the app made of it (job_sessions.py). Only to read.
// createSessionList has all of them, for the card of the job in the chat.
const { createJobSession, createSessionList, sessionLine } = (() => {
  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  const count = (value) => (Number.isInteger(value) ? value.toLocaleString("en") : "?");
  const json = (value) => JSON.stringify(value, null, 2);
  const messageText = ({ content }) => (typeof content === "string" ? content : json(content));

  // An entry as one line, with the texts that are folded under it: [name, text].
  function sessionLine(entry) {
    switch (entry.type) {
      case "session":
        // Sessions from before have no requester.
        return entry.requester ? {
          title: `Asked for by ${entry.requester}. Specialization: ${entry.specialization}. ${
            Object.entries(entry.models ?? {}).map(([role, name]) => `Model to ${role}: ${name}`).join(", ")}`, texts: [] } : null;
      case "attempt":
        return { title: `Attempt ${entry.attempt}`, heading: true, texts: [] };
      case "step":
        return { title: `Step ${entry.position}: ${entry.label}`, texts: [] };
      case "request": {
        const { messages = [], ...settings } = entry.body ?? {};
        return {
          title: `Request ${entry.call} to ${settings.model}${entry.repair ? ", again after an answer that could not be used" : ""}`,
          texts: [...messages.map((message) => [message.role, messageText(message)]), ["settings", json(settings)]],
        };
      }
      case "answer":
        return {
          title: `Answer ${entry.call}: ${entry.seconds} s, ${count(entry.input_tokens)} tokens in, ${count(entry.output_tokens)} out`,
          texts: [...(entry.thinking ? [["thinking", entry.thinking]] : []), ["answer", entry.text],
            ...(entry.tool_calls ? [["tools", json(entry.tool_calls)]] : [])],
        };
      case "tool":
        return {
          title: `${entry.name} ${entry.worked ? "answered" : `did not work: ${entry.result?.error ?? ""}`}`,
          texts: [["asked", String(entry.arguments)], ["answer", json(entry.result)]],
        };
      case "lookup":
        return {
          title: `Looked up at ${entry.service}: ${entry.outcome}${entry.status ? ` (${entry.status})` : ""}`,
          texts: [["asked", json(entry.asked)]],
        };
      case "made":
        return { title: entry.table ? `Made the table “${entry.title}” (${entry.table})` : "Nothing was found, so no table was made", texts: [["regions", json(entry.regions)]] };
      case "check":
        return { title: entry.usable ? `Answer ${entry.call} was used` : `Answer ${entry.call} was not used: ${entry.reason}`, texts: [] };
      case "no_answer":
        return {
          title: entry.outcome === "not_sent" ? `Request ${entry.call} was not sent`
            : `No answer to request ${entry.call}: ${String(entry.code).replaceAll("_", " ")}${entry.status ? ` (${entry.status})` : ""}`,
          texts: entry.body ? [["what the server said", entry.body]] : [],
        };
      case "step_result":
        return entry.state === "done" ? { title: `Step ${entry.position} is done`, texts: [["result", json(entry.result)]] }
          : { title: `Step ${entry.position} failed: ${entry.reason}`, texts: [] };
      case "finished":
        return {
          title: { done: "Done", stopped: "Stopped", again: "It is asked for again later", failed: "Failed" }[entry.state] + (entry.reason ? `: ${entry.reason}` : ""),
          texts: [],
        };
      default:
        return null;
    }
  }

  function createJobSession({ call, id }) {
    const about = create("p", "model-detail", `Session ${id}`);
    const list = create("div", "session-entries");
    const message = create("p", "form-error", "");
    let drawn = 0;
    let loading = false;
    // The steps of the attempt that is drawn last, by their position: those that run at the same time write between
    // each other, and each entry goes under its own step.
    let steps = new Map();

    function place(entry) {
      const nodes = drawEntry(entry);
      if (entry.type === "attempt") {
        steps = new Map();
      }
      if (entry.type === "step") {
        steps.set(entry.position, create("div", "session-step"));
        list.append(steps.get(entry.position));
      }
      (steps.get(entry.position) ?? list).append(...nodes);
    }

    function drawEntry(entry) {
      const line = sessionLine(entry);
      if (!line) {
        return [];
      }
      const time = entry.time ? `${new Date(entry.time).toLocaleTimeString()}  ` : "";
      if (!line.texts.length) {
        return [create("p", line.heading ? "session-attempt" : "model-detail", time, line.title)];
      }
      const box = create("details", "", create("summary", "", time, line.title));
      // The texts are long: they are drawn when somebody looks.
      box.addEventListener("toggle", () => {
        if (box.open && box.childNodes.length === 1) {
          box.append(...line.texts.flatMap(([name, text]) => [create("span", "model-detail", name), create("pre", "", text || "(empty)")]));
        }
      });
      return [box];
    }

    return {
      element: create("section", "job-session", about, list, message),
      // Adds what is new: a session only grows, so what is open stays open.
      async load() {
        if (loading) {
          return;
        }
        loading = true;
        try {
          const session = await call("jobSession", id);
          about.textContent = `Session ${id} · ${session.file}`;
          session.entries.slice(drawn).forEach(place);
          drawn = session.entries.length;
          message.textContent = "";
        } catch (error) {
          message.textContent = error.message;
        } finally {
          loading = false;
        }
      },
    };
  }

  const MARKS = {
    planned: ["○", "queued"], waiting: ["○", "queued"], retry_wait: ["○", "waits to try again"], running: ["●", "in progress"], done: ["✓", "done"],
    failed: ["!", "failed"], needs_review: ["!", "waits"], stopped: ["–", "stopped"], skipped: ["–", "not read"],
  };

  // The documents of a job, each with its state and its session: to read, and to follow while the model works on it.
  // show(job) says how far the job is. Only what is open asks the backend.
  function createSessionList({ call, number }) {
    const about = create("span", "model-detail", "");
    const list = create("div", "job-sessions-list");
    const more = create("button", "text-button", "Show more");
    more.type = "button";
    more.hidden = true;
    const message = create("p", "form-error", "");
    const element = create("details", "job-sessions", create("summary", "", "Sessions ", about), list, more, message);
    const rows = new Map();
    let pages = 1;
    let loading = false;
    let again = false;

    function follow(row) {
      const { box, view } = row;
      const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
      const running = row.state === "running";
      row.seen = row.state;
      return view.load().then(() => {
        if (running && atEnd) {
          box.scrollTop = box.scrollHeight;
        }
      });
    }

    function rowOf(item) {
      let row = rows.get(item.ordinal);
      if (!row) {
        row = { mark: create("span", ""), state: null, line: create("span", "model-detail", ""), box: create("div", "job-session-box"), view: null, id: null };
        row.element = create("details", "job-session-row", create("summary", "", row.mark, " ", item.label ?? `Item ${item.ordinal}`, " ", row.line), row.box);
        row.element.addEventListener("toggle", () => {
          if (row.element.open && row.view) {
            follow(row);
          }
        });
        rows.set(item.ordinal, row);
        list.append(row.element);
      }
      const [mark, words] = MARKS[item.state] ?? ["·", item.state];
      row.state = item.state;
      row.mark.className = `job-mark ${item.state}`;
      row.mark.textContent = mark;
      row.line.textContent = item.state === "failed" && item.reason ? `${words}: ${item.reason}` : words;
      if (item.session && item.session !== row.id) {
        // A step that runs once more has a session of its own.
        row.id = item.session;
        row.view = createJobSession({ call, id: item.session });
        row.seen = null;
        row.box.replaceChildren(row.view.element);
      } else if (!item.session && !row.view) {
        row.box.replaceChildren(create("p", "model-detail", ["done", "failed", "skipped"].includes(item.state) ? "It has no session." : "It has not started yet."));
      }
      if (row.element.open && row.view && (item.state === "running" || row.seen !== item.state)) {
        follow(row);
      }
    }

    async function load() {
      if (loading) {
        // What changed since is asked for right after.
        again = true;
        return;
      }
      loading = true;
      try {
        do {
          again = false;
          let cursor = null;
          for (let page = 0; page < pages; page += 1) {
            const found = await call("jobItems", number, null, cursor);
            found.items.forEach(rowOf);
            cursor = found.next_cursor;
            more.hidden = !found.has_more;
            if (!found.has_more) {
              break;
            }
          }
        } while (again);
        message.textContent = "";
      } catch (error) {
        message.textContent = error.message;
      } finally {
        loading = false;
      }
    }

    element.addEventListener("toggle", () => {
      if (element.open) {
        load();
      }
    });
    more.addEventListener("click", () => {
      pages += 1;
      load();
    });
    return {
      element,
      show(job) {
        const { total } = job.progress.documents;
        const running = job.state === "running" ? job.counts?.running ?? 0 : 0;
        about.textContent = [`${count(total)} ${total === 1 ? "document" : "documents"}`, ...(running ? [`${count(running)} in progress`] : [])].join(" · ");
        if (element.open) {
          load();
        }
      },
    };
  }

  return { createJobSession, createSessionList, sessionLine };
})();

if (typeof module !== "undefined") {
  module.exports = { createJobSession, createSessionList, sessionLine };
}
