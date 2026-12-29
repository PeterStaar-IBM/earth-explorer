// The session of one document in an analysis job, under its row in Jobs: each request to the model with its messages,
// each answer as it came, and what the app made of it (job_sessions.py). Only to read.
const { createJobSession, sessionLine } = (() => {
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
          texts: [...(entry.thinking ? [["thinking", entry.thinking]] : []), ["answer", entry.text]],
        };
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
          list.append(...session.entries.slice(drawn).flatMap(drawEntry));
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

  return { createJobSession, sessionLine };
})();

if (typeof module !== "undefined") {
  module.exports = { createJobSession, sessionLine };
}
