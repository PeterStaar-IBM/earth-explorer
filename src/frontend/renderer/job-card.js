// A job in the chat: its overview with Start and Cancel, then one line that follows it, and one line at its end.
// The card asks the backend once a second while the job scans, and every 2 seconds after that, until it ends.
const { createJobCard, endText, jobName, duration, noteOverview, sawOverview, retryLabel, gapLabel, madeText, regionsText, countedLines } = (() => {
  const SCANNING_MS = 1000;
  const WAITING_MS = 2000;
  // After a question to the backend that failed.
  const AGAIN_MS = 5000;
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

  // The overviews that were on screen, by job: the revision. Some jobs start only after that (look_first).
  const overviews = new Map();

  function noteOverview(job) {
    if (job.state === "waiting_for_start") {
      overviews.set(job.number, job.revision);
    }
  }

  const sawOverview = (job) => overviews.get(job.number) === job.revision;

  // "Retry 3 documents · up to 24 requests"
  // steps: those that put documents together, and failed themselves.
  function retryLabel({ documents, steps = 0, calls, task = false }) {
    if (task) {
      // What is left of the limits of a task, never more.
      return `Retry · ${callsText(calls)}`;
    }
    const what = [...(documents || !steps ? [plural(documents, ["document", "documents"])] : []), ...(steps ? [plural(steps, ["step", "steps"])] : [])];
    return `Retry ${what.join(" and ")} · ${callsText(calls)}`;
  }

  const callsText = (calls) => (calls ? `up to ${plural(calls, ["request", "requests"])}` : "no new requests");

  // "Write without 2 documents · up to 24 requests", for a job that makes one thing from many documents.
  function gapLabel({ documents, calls }) {
    return `Write without ${plural(documents, ["document", "documents"])} · ${callsText(calls)}`;
  }

  // What a job made of many documents: "from 25 of 27 documents, 2 could not be read". null when it makes nothing.
  function madeText({ makes, output, gap }) {
    if (!makes) {
      return null;
    }
    if (!output) {
      return gap ? `Nothing is written yet: ${plural(gap.documents, ["document", "documents"])} could not be read. Retry, or write without ${
        gap.documents === 1 ? "it" : "them"}.` : "";
    }
    const { used, none, failed, left_out: leftOut = 0 } = output.notes;
    const read = used + none + failed;
    if (output.outcome === "no_results") {
      return leftOut ? "Nothing that it wrote could be confirmed in the documents, so nothing was made." : "Nothing was found, so nothing was made.";
    }
    return [`from ${used.toLocaleString("en")} of ${plural(read, ["document", "documents"])}`,
      ...(failed ? [`${failed.toLocaleString("en")} could not be read`] : []),
      ...(leftOut ? [`${plural(leftOut, ["sentence", "sentences"])} left out`] : [])].join(", ");
  }

  // "3 places in Iceland, 2 in Italy", for a task of an agent that made a table.
  function regionsText({ regions = [] }) {
    return regions.map(({ region, places }, at) => `${at ? places.toLocaleString("en") : plural(places, ["place", "places"])} in ${region}`).join(", ");
  }

  // What was counted in each region: with another kind of place among it, the numbers say something else.
  function countedLines({ regions = [] }) {
    return regions.filter(({ counted }) => counted?.length).map(({ region, counted }) => `${region}: ${counted.join("; and ")}`);
  }

  // The end of a task that an agent did by itself.
  function taskEnd(job) {
    const made = job.overview?.made;
    const item = `/jobs show ${job.number} says why.`;
    if (job.state === "done") {
      return made?.table ? `The table “${made.title}” is ready: ${regionsText(made)}.${made.note ? ` ${made.note}` : ""}`
        : `${job.title}: nothing was found, so no table was made.`;
    }
    return job.state === "stopped" ? `Job #${job.number} stopped. ${job.message ? `${job.message} ` : ""}/jobs resume ${job.number} goes on with what is left.`
      : `${job.title}: it could not be finished, and no table was made. ${item}`;
  }

  // The end of a job that read documents with a model: "Extract references · Basins: 25 of 27 documents done, 2 failed."
  function analysisEnd(job) {
    const { done = 0, failed = 0, needs_review: review = 0, stopped = 0 } = job.counts ?? {};
    const { total } = job.progress.documents;
    if (job.state === "stopped") {
      return `Job #${job.number} stopped: ${done.toLocaleString("en")} of ${plural(total, ["document", "documents"])} done. `
        + `${job.message ? `${job.message} ` : ""}${stopped ? `/jobs resume ${job.number} goes on.` : ""}`.trim();
    }
    if (!total) {
      return `${job.title}: there is nothing to read. /jobs show ${job.number} says why.`;
    }
    if (job.progress.makes) {
      const { output } = job.progress;
      const text = madeText(job.progress);
      if (output?.title) {
        return output.kind === "table" ? `The table “${output.title}” is ready: ${plural(output.notes.rows ?? 0, ["row", "rows"])} ${text}.`
          : `The document “${output.title}” is ready, ${text}.`;
      }
      return `${job.title}: ${text || `it could not be finished. /jobs show ${job.number} says why.`}`;
    }
    const left = total - done - failed - review;
    const pending = job.progress.results?.states.pending ?? 0;
    return `${job.title}: ${done.toLocaleString("en")} of ${plural(total, ["document", "documents"])} done${[
      ...(failed ? [`${failed.toLocaleString("en")} failed`] : []), ...(review ? [`${review.toLocaleString("en")} to review`] : []),
      ...(left > 0 ? [`${left.toLocaleString("en")} left out`] : []),
    ].map((part) => `, ${part}`).join("")}.${failed ? ` /jobs show ${job.number} says why.` : ""}${
      pending ? ` ${plural(pending, ["result waits", "results wait"])} for your review.` : ""}`;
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
    if (job.progress?.unit === "steps" && job.started && ["done", "done_with_errors", "failed", "stopped"].includes(job.state)) {
      return analysisEnd(job);
    }
    if (job.kind === "agent_task" && job.started && ["done", "failed", "stopped"].includes(job.state)) {
      return taskEnd(job);
    }
    if (job.look_first && job.message === "Nothing to do.") {
      return `${job.title}: there is nothing to read. /jobs show ${job.number} says why.`;
    }
    const failures = failed ? ` ${plural(failed, ["file", "files"])} failed: /jobs show ${job.number}.` : "";
    switch (job.state) {
      case "cancelled":
        return `Job #${job.number} was cancelled.${job.message && job.message !== "Cancelled." ? ` ${job.message}` : ""}`;
      case "dry_run":
        return `Dry run #${job.number}: nothing was ${job.look_first ? "sent or changed" : "converted"}.`;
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

  // "~/papers/1996" → 1996: the card shows the name of a folder or file, not its path. The title of several
  // sources stays whole.
  function jobName(title = "") {
    const at = title.lastIndexOf("/");
    return !/^~?\//.test(title) || / and [\d,]+ more$/.test(title) || at === title.length - 1 ? title : title.slice(at + 1);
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

  // The table or document that a job made, to open it: also a table that was saved with a click.
  function madeBy({ progress, overview }) {
    if (overview?.made?.available) {
      return { kind: "table", reference: overview.made.table };
    }
    const { output, results } = progress ?? {};
    const [table] = results?.tables ?? [];
    return output?.available ? output : !output && table ? { kind: "table", reference: table.table } : null;
  }

  const STATES = { scanning: "scanning", waiting_for_start: "waits for Start", running: "running" };

  // onOpen(reference, kind): opens the table or document that the job made.
  // onGlobe(reference): puts the places of its table on the globe.
  // onEnd(job): once, when the job has ended, such as to show its documents in a view that is open.
  // onLibrary: shows the Library, from the link at the end of a job that added documents.
  // restored: a card of a saved session. A job that ended before says so again, without a new entry in the session.
  function createJobCard({ bubble, call, number, record, onShow, onOpen = null, onGlobe = null, onLibrary = null, onEnd = () => {}, restored = false }) {
    bubble.classList.add("job-card");
    // The job as it is now, and how it ended. They are drawn again; the sessions under them stay, with what is open.
    const head = create("div", "job-card-head");
    const end = create("div", "job-card-end");
    let sessions = null;
    bubble.append(head, end);
    let timer = null;
    let finished = false;
    // An answer that comes after a later one is not drawn.
    let latest = 0;
    let quiet = restored;

    function schedule(delay) {
      clearTimeout(timer);
      timer = setTimeout(update, delay);
    }

    async function act(action, job) {
      let problem = null;
      try {
        await call("changeJob", action, number, job.revision);
      } catch (error) {
        problem = error.message;
      }
      await update();
      if (problem) {
        // Such as an overview that changed in the Jobs view: it is shown again.
        head.append(create("p", "form-error", problem));
      }
    }

    // action: retry, or write_without. approval: what its button says.
    async function goOn(job, action, approval) {
      try {
        await call("changeJob", action, number, job.revision, null, null, approval);
      } catch (error) {
        end.append(create("p", "form-error", error.message));
        return;
      }
      await follow();
    }

    // The job runs again, such as after Resume in the Jobs view.
    function follow() {
      finished = false;
      quiet = false;
      end.replaceChildren();
      return update();
    }

    // The documents that the job made or changed belong to this session, as for web pages that a model read.
    async function recordAssets(job) {
      const made = job.progress?.output ?? job.overview?.made;
      if (made?.id) {
        await record({ type: "asset", action: made.version > 1 ? "updated" : "created", id: made.id, version: made.version, title: made.title,
          ...(made.kind === "document" ? { document: true } : {}) });
      }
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
      const added = !job.look_first && (job.counts?.done ?? 0) > 0;
      const made = madeBy(job);
      end.replaceChildren(
        create("p", `job-end${failed ? " failed" : job.state === "done" ? " ok" : ""}`,
          create("span", "job-mark", failed ? "!" : job.state === "done" ? "✓" : "–"), " ", text),
        ...countedLines(job.overview?.made ?? {}).map((line) => create("p", "model-detail", line)),
        ...(made && onOpen ? [create("div", "form-actions", button(made.kind === "table" ? "Open table" : "Open document", "", () => onOpen(made.reference, made.kind)),
          ...(job.overview?.made && onGlobe ? [button("Show on the globe", "secondary", () => onGlobe(made.reference))] : []))] : []),
        create("div", "job-card-links",
          ...(added && onLibrary ? [button("Show in Library", "text-button", () => onLibrary())] : []),
          button(job.progress?.results ? "Show the results" : "Details", "text-button", () => onShow(number)),
          // The button says what the click approves, and the click sends exactly that.
          ...(job.retry ? [button(retryLabel(job.retry), "text-button", () => goOn(job, "retry", job.retry))] : []),
          ...(job.progress?.gap ? [button(gapLabel(job.progress.gap), "text-button", () => goOn(job, "write_without", job.progress.gap))] : [])),
      );
      if (quiet) {
        return;
      }
      record({ type: "app", text });
      if (!document.hasFocus() && typeof Notification === "function") {
        new Notification("Earth Explorer", { body: text });
      }
      // After the documents are in the session, so that a view that loads them again shows where they are used.
      recordAssets(job).catch(() => {}).finally(() => onEnd(job));
    }

    function draw(job) {
      const parts = [
        create("div", "job-card-kind", create("span", "", `${job.kind_title} · #${job.number}`),
          create("span", "", ENDED.has(job.state) ? (job.started && job.ended ? duration(job) : "") : STATES[job.state] ?? "")),
        create("div", "job-card-title", create("strong", "", job.name ?? jobName(job.title))),
      ];
      if (job.state === "scanning") {
        parts.push(create("p", "model-detail", job.message ?? "Scanning…"));
      } else if (job.state === "waiting_for_start" || (ENDED.has(job.state) && !job.started)) {
        parts.push(...(job.overview?.lines ?? []).map((line) => create("p", "", line)));
      }
      if (job.state === "waiting_for_start") {
        // Start would be refused: the overview no longer holds, or the work can't fit in the model.
        const problem = job.overview?.stale ?? job.overview?.blocked;
        if (problem) {
          parts.push(create("p", "form-error", problem));
        }
        parts.push(create("div", "form-actions",
          button(job.kind === "agent_task" ? "Details" : job.look_first ? "Show the documents" : "Show the files", "secondary", () => onShow(number)),
          button("Cancel", "secondary", () => act("cancel", job)),
          problem ? button("Look again", "", () => act("look_again", job)) : button("Start", "", () => act("start", job))));
        noteOverview(job);
      } else if (job.state === "running") {
        // The bar and its line, as in the Jobs view; the title above already names the folder.
        parts.push(progressBlock(job),
          create("div", "form-actions", button("Show", "text-button", () => onShow(number)),
            button("Stop", "text-button", () => act("stop", job))));
      }
      head.replaceChildren(...parts);
      // What the model is asked and answers about each document, from the start on.
      if (job.started && job.progress?.unit === "steps") {
        if (!sessions) {
          sessions = createSessionList({ call, number });
          bubble.append(sessions.element);
        }
        sessions.show(job);
      }
    }

    async function update() {
      latest += 1;
      const current = latest;
      let job;
      try {
        job = await call("job", number);
      } catch (error) {
        if (current === latest) {
          head.replaceChildren(create("p", "form-error", error.message));
          if (!/^There is no job/.test(error.message)) {
            schedule(AGAIN_MS);
          }
        }
        return;
      }
      if (current !== latest) {
        return;
      }
      draw(job);
      if (ENDED.has(job.state)) {
        if (!finished) {
          finish(job);
        }
        return;
      }
      quiet = false;
      schedule(job.state === "scanning" ? SCANNING_MS : WAITING_MS);
    }

    update();
    return { stop: () => clearTimeout(timer), follow };
  }

  return { createJobCard, endText, jobName, duration, noteOverview, sawOverview, retryLabel, gapLabel, madeText, regionsText, countedLines };
})();

if (typeof module !== "undefined") {
  module.exports = { createJobCard, endText, jobName, duration, noteOverview, sawOverview, retryLabel, gapLabel, madeText, regionsText, countedLines };
}
