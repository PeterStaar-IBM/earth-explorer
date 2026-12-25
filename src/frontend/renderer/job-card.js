// A job in the chat: its overview with Start and Cancel, then one line that follows it, and one line at its end.
// The card asks the backend once a second while the job scans, and every 2 seconds after that, until it ends.
const { createJobCard, endText, titleParts, duration } = (() => {
  const SCANNING_MS = 1000;
  const WAITING_MS = 2000;
  const ENDED = new Set(["dry_run", "done", "done_with_errors", "failed", "stopped", "cancelled"]);

  const plural = (count, [one, many]) => `${count.toLocaleString("en")} ${count === 1 ? one : many}`;

  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  function button(text, className, onClick) {
    const node = create("button", className, text);
    node.type = "button";
    node.addEventListener("click", onClick);
    return node;
  }

  // The line at the end of a job, for the chat and the session log.
  // "Added 1 document to the library, and found 6 that were already in it. All are in the collection “Basins”."
  function addedText(job, done) {
    const outcomes = job.overview?.outcomes;
    if (!outcomes) {
      return `Added ${plural(done, ["document", "documents"])} to the library.`;
    }
    const added = (outcomes.new ?? 0) + (outcomes.split ?? 0);
    const versions = outcomes.version ?? 0;
    const found = (outcomes.link ?? 0) + (outcomes.unchanged ?? 0);
    const pieces = [
      ...(added ? [`added ${plural(added, ["document", "documents"])} to the library`] : []),
      ...(versions ? [`saved ${plural(versions, ["new version", "new versions"])}`] : []),
      ...(found ? [`found ${found.toLocaleString("en")} that ${found === 1 ? "was" : "were"} already in ${added || versions ? "it" : "the library"}`] : []),
    ];
    if (!pieces.length) {
      return "Nothing was added to the library.";
    }
    const sentence = pieces.length > 1 ? `${pieces.slice(0, -1).join(", ")}, and ${pieces.at(-1)}` : pieces[0];
    const collection = job.overview.collection;
    const all = added + versions + found;
    return `${sentence[0].toUpperCase()}${sentence.slice(1)}.${collection
      ? ` ${all === 1 ? "It is" : "All are"} in the collection “${collection}”.` : ""}`;
  }

  function endText(job) {
    const counts = job.counts ?? {};
    const done = counts.done ?? 0;
    const failed = (counts.failed ?? 0) + (counts.needs_review ?? 0);
    const failures = failed ? ` ${plural(failed, ["file", "files"])} failed: /jobs show ${job.number}.` : "";
    switch (job.state) {
      case "cancelled":
        return `Job #${job.number} was cancelled.${job.message && job.message !== "Cancelled." ? ` ${job.message}` : ""}`;
      case "dry_run":
        return `Dry run #${job.number}: nothing was converted.`;
      case "stopped":
        return `Job #${job.number} stopped: ${done.toLocaleString("en")} done.${failures} /jobs resume ${job.number} goes on.`;
      case "failed":
        if (!done && !failed) {
          return `Job #${job.number} failed: ${job.message ?? "see /jobs"}`;
        }
        return `Nothing was added to the library.${failures}`;
      default:
        if (job.message === "Nothing to do.") {
          return `Nothing to add from ${job.title}: everything is in the library, or can't be read.`;
        }
        return `${addedText(job, done)}${failures}`;
    }
  }

  // "~/papers/1996" → the name 1996, in the folder ~/papers. The title of several sources stays whole.
  function titleParts(title = "") {
    const at = title.lastIndexOf("/");
    if (!/^~?\//.test(title) || / and [\d,]+ more$/.test(title) || at === title.length - 1) {
      return { name: title, parent: "" };
    }
    return { name: title.slice(at + 1), parent: title.slice(0, at) || "/" };
  }

  // How long a job ran: "40 s", "2 min 10 s", "1 h 5 min".
  function duration(job) {
    const seconds = Math.round((Date.parse(job.ended) - Date.parse(job.started)) / 1000);
    if (!Number.isFinite(seconds) || seconds < 0) {
      return "";
    }
    if (seconds < 60) {
      return `${seconds} s`;
    }
    const minutes = Math.floor(seconds / 60);
    return minutes < 60 ? `${minutes} min${seconds % 60 ? ` ${seconds % 60} s` : ""}`
      : `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`;
  }

  const STATES = { scanning: "scanning", waiting_for_start: "waits for Start", running: "running" };

  // onEnd(job): once, when the job has ended, such as to show its documents in a view that is open.
  // onLibrary: shows the Library, from the link at the end of a job that added documents.
  function createJobCard({ bubble, call, number, record, onShow, onLibrary = null, onEnd = () => {} }) {
    bubble.classList.add("job-card");
    let timer = null;
    let finished = false;
    // The result line and the links, once the job has ended.
    let ending = [];

    function schedule(delay) {
      clearTimeout(timer);
      timer = setTimeout(update, delay);
    }

    async function act(action, job) {
      try {
        await call("changeJob", action, number, job.revision);
      } catch (error) {
        // Such as an overview that changed in the Jobs view: it is shown again.
        bubble.append(create("p", "form-error", error.message));
      }
      await update();
    }

    // The documents that the job made or changed belong to this session, as for web pages that a model read.
    async function recordAssets() {
      let cursor = null;
      do {
        const page = await call("jobItems", number, "done", cursor);
        // Each entry is saved before the view loads again (onEnd), so that it shows the session of each document.
        await Promise.all(page.items
          .filter((item) => item.asset_id && ["new", "version", "split"].includes(item.outcome))
          .map((item) => record({
            type: "asset", action: item.outcome === "version" ? "updated" : "created", id: item.asset_id,
            version: item.version, title: item.title ?? item.name, document: true,
          })));
        cursor = page.has_more ? page.next_cursor : null;
      } while (cursor);
    }

    function finish(job) {
      finished = true;
      const text = endText(job);
      const failed = job.state === "failed" || (job.counts?.failed ?? 0) + (job.counts?.needs_review ?? 0) > 0;
      // Documents that the job saved or found: the Library shows them.
      const added = (job.counts?.done ?? 0) > 0;
      ending = [
        create("p", `job-end${failed ? " failed" : job.state === "done" ? " ok" : ""}`,
          create("span", "job-mark", failed ? "!" : job.state === "done" ? "✓" : "–"), " ", text),
        create("div", "job-card-links",
          ...(added && onLibrary ? [button("Show in Library", "text-button", () => onLibrary())] : []),
          button("Details", "text-button", () => onShow(number))),
      ];
      bubble.append(...ending);
      record({ type: "app", text });
      if (!document.hasFocus() && typeof Notification === "function") {
        new Notification("Earth Explorer", { body: text });
      }
      // After the documents are in the session, so that a view that loads them again shows where they are used.
      recordAssets().catch(() => {}).finally(() => onEnd(job));
    }

    function draw(job) {
      const { name, parent } = titleParts(job.title);
      const parts = [
        create("div", "job-card-kind", create("span", "", `${job.kind_title} · #${job.number}`),
          create("span", "", ENDED.has(job.state) ? (job.started && job.ended ? duration(job) : "") : STATES[job.state] ?? "")),
        create("div", "job-card-title", create("strong", "", name), ...(parent ? [create("span", "job-card-parent", parent)] : [])),
      ];
      parts[1].title = job.title;
      if (job.state === "scanning") {
        parts.push(create("p", "model-detail", job.message ?? "Scanning…"));
      } else if (job.state === "waiting_for_start" || (ENDED.has(job.state) && !job.started)) {
        parts.push(...(job.overview?.lines ?? []).map((line) => create("p", "", line)));
      }
      if (job.state === "waiting_for_start") {
        parts.push(create("div", "form-actions",
          button("Show the files", "secondary", () => onShow(number)),
          button("Cancel", "secondary", () => act("cancel", job)),
          button("Start", "", () => act("start", job))));
      } else if (job.state === "running") {
        const bar = document.createElement("progress");
        bar.max = Math.max(1, job.total);
        bar.value = (job.counts.done ?? 0) + (job.counts.failed ?? 0) + (job.counts.needs_review ?? 0);
        parts.push(create("p", "model-detail", jobLine(job)), bar,
          create("div", "form-actions", button("Show", "text-button", () => onShow(number)),
            button("Stop", "text-button", () => act("stop", job))));
      }
      bubble.replaceChildren(...parts, ...ending);
    }

    async function update() {
      let job;
      try {
        job = await call("job", number);
      } catch (error) {
        bubble.replaceChildren(create("p", "form-error", error.message));
        return;
      }
      draw(job);
      if (ENDED.has(job.state)) {
        if (!finished) {
          finish(job);
        }
        return;
      }
      schedule(job.state === "scanning" ? SCANNING_MS : WAITING_MS);
    }

    update();
    return { stop: () => clearTimeout(timer) };
  }

  return { createJobCard, endText, titleParts, duration };
})();

if (typeof module !== "undefined") {
  module.exports = { createJobCard, endText, titleParts, duration };
}
