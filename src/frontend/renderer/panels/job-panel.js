// The Jobs view: background work of all kinds. A job shows its overview and waits for Start; then its progress.
// The view asks the backend again once a second while it is open and a job is active, and never when it is hidden.
const { createJobPanel, jobLine, jobStateText, progressOf, progressBlock, jobScreen } = (() => {
  const POLL_MS = 1000;
  const ACTIVE = new Set(["scanning", "waiting_for_start", "running"]);

  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content.filter((part) => part !== null && part !== undefined));
    return node;
  }

  function button(text, className, onClick) {
    const node = create("button", className, text);
    node.type = "button";
    node.addEventListener("click", onClick);
    return node;
  }

  const plural = (count, [one, many]) => `${count.toLocaleString("en")} ${count === 1 ? one : many}`;

  function duration(seconds) {
    if (seconds < 90) {
      return `${Math.max(1, Math.round(seconds))} s`;
    }
    if (seconds < 5400) {
      return `${Math.round(seconds / 60)} min`;
    }
    return `${(seconds / 3600).toFixed(1)} h`;
  }

  function jobStateText(state) {
    return {
      scanning: "scanning", waiting_for_start: "waiting for Start", dry_run: "dry run", running: "running",
      done: "done", done_with_errors: "done, with errors", failed: "failed", stopped: "stopped", cancelled: "cancelled",
    }[state] ?? state;
  }

  // A job that counts its steps, such as an analysis (analysis_jobs.py).
  const inSteps = (job) => job.progress?.unit === "steps";

  // "about 6 min left", or why nobody knows.
  function timeLeft(job) {
    const { stages, wait_reason: reason } = job.progress;
    if (job.state !== "running") {
      return null;
    }
    const waiting = reason?.replace(/\.$/, "");
    if (job.seconds_left) {
      return [`about ${duration(job.seconds_left)} left`, waiting].filter(Boolean).join(" · ");
    }
    if (waiting) {
      return waiting;
    }
    const part = stages.find(({ seconds_left: left }) => left);
    return part ? `about ${duration(part.seconds_left)} left of ${part.title.toLowerCase()}, the rest is not known yet`
      : "estimating the time";
  }

  // "Reading references · 84 of 120 windows · 19 of 27 documents · about 6 min left"
  function stepsOf(job) {
    const { progress } = job;
    const { documents, stages } = progress;
    const stage = stages.find(({ done, total }) => done < total);
    const counts = job.counts ?? {};
    const failed = (counts.failed ?? 0) + (counts.needs_review ?? 0);
    const parts = [
      ...(progress.run_revision > 1 ? [`Run ${progress.run_revision}`] : []),
      ...(job.state === "running" && stage && stage.stage !== "finish"
        ? [stage.title, `${stage.done.toLocaleString("en")} of ${plural(stage.total, stage.unit)}`] : []),
      `${documents.done.toLocaleString("en")} of ${plural(documents.total, ["document", "documents"])}`,
      ...(failed ? [`${failed.toLocaleString("en")} failed`] : []),
    ];
    const left = timeLeft(job);
    const more = progress.active - progress.current.length;
    const current = progress.current.map(({ name, label }) => (label ? `${name} (${label})` : name));
    return {
      value: progress.done, max: Math.max(1, progress.total), text: [...parts, ...(left ? [left] : [])].join(" · "),
      current: current.length ? `Now: ${current.join(", ")}${more > 0 ? ` and ${more.toLocaleString("en")} more` : ""}` : "",
    };
  }

  // One line for a job, for the list and the chat: "#12 · ~/papers · 34 of 166 · 2 failed · 3 min left".
  function jobLine(job) {
    const counts = job.counts ?? {};
    const finished = (counts.done ?? 0) + (counts.failed ?? 0) + (counts.needs_review ?? 0) + (counts.stopped ?? 0);
    const parts = [`#${job.number}`, job.title];
    if (job.state === "running" && inSteps(job)) {
      return [...parts, stepsOf(job).text].join(" · ");
    }
    if (job.state === "running") {
      parts.push(`${finished.toLocaleString("en")} of ${plural(job.total, job.items_name)}`);
    } else if (job.state === "waiting_for_start") {
      parts.push(`waiting for Start · ${plural(job.total, job.items_name)}`);
    } else {
      parts.push(job.stopping ? `stopping, ${plural(job.stopping, job.items_name)} still ending` : jobStateText(job.state));
      if (counts.done) {
        parts.push(`${counts.done.toLocaleString("en")} done`);
      }
    }
    if (counts.failed) {
      parts.push(`${counts.failed.toLocaleString("en")} failed`);
    }
    if (counts.needs_review) {
      parts.push(`${counts.needs_review.toLocaleString("en")} to review`);
    }
    if (job.state === "running" && job.seconds_left) {
      parts.push(`${duration(job.seconds_left)} left`);
    }
    return parts.join(" · ");
  }

  // The progress of a job: pages finished of the pages to convert when the backend counts them, else files.
  // { value, max, text, current }: text such as "184 of 397 pages · 4 of 8 files · 21 min left".
  function progressOf(job) {
    if (inSteps(job)) {
      return stepsOf(job);
    }
    const counts = job.counts ?? {};
    const files = (counts.done ?? 0) + (counts.failed ?? 0) + (counts.needs_review ?? 0);
    const pages = job.progress?.unit === "pages" ? job.progress : null;
    const parts = [
      ...(pages ? [`${pages.done.toLocaleString("en")} of ${plural(pages.total, ["page", "pages"])}`] : []),
      `${files.toLocaleString("en")} of ${plural(job.total ?? 0, job.items_name ?? ["item", "items"])}`,
    ];
    const failed = (counts.failed ?? 0) + (counts.needs_review ?? 0);
    if (failed) {
      parts.push(`${failed.toLocaleString("en")} failed`);
    }
    const left = pages ? pages.seconds_left ?? job.seconds_left : job.seconds_left;
    if (job.state === "running" && left) {
      parts.push(`about ${duration(left)} left`);
    }
    const current = (job.progress?.current ?? []).map(({ name, pages: count }) =>
      count ? `${name} (${plural(count, ["page", "pages"])})` : name);
    return {
      value: pages ? pages.done : files, max: Math.max(1, pages ? pages.total : job.total ?? 0),
      text: parts.join(" · "), current: current.length ? `Now: ${current.join(", ")}` : "",
    };
  }

  // The bar with its line, and the file that is being converted.
  function progressBlock(job) {
    const found = progressOf(job);
    const bar = document.createElement("progress");
    bar.max = found.max;
    bar.value = found.value;
    bar.setAttribute("aria-label", found.text);
    return create("div", "job-progress", bar, create("p", "job-progress-text", found.text),
      found.current && job.state === "running" ? create("p", "model-detail", found.current) : null);
  }

  // A mark for each state of an item.
  const MARKS = { done: "✓", running: "●", waiting: "○", planned: "○", failed: "!", needs_review: "!", stopped: "–",
    skipped: "–" };

  function createJobPanel({ element, call, onOpenItem, onOpenDocument, onDecided, onChange }) {
    const list = element.querySelector(".card-list");
    const message = element.querySelector(".page-message");
    const filter = element.querySelector(".job-kind");
    const analysis = createAnalysisForm({ element, call, onPrepared: (number) => openJob(number) });
    // The results of an analysis, which stay as they are drawn while the job is drawn again.
    const results = createAnalysisResults({ call, onOpenDocument, onDecided });
    const details = element.querySelector(".job-details");
    const listBox = element.querySelector(".job-list");
    const pager = createListPager(list, { onMore: (cursor) => loadList(cursor), onRefresh: () => loadList() });
    // The sessions that are open under their rows, by their UUID. They stay as they are while the job is drawn again.
    const openSessions = new Map();
    let opened = null;
    let itemCursor = null;
    let onlyFailed = false;
    let timer = null;
    // The message on screen is about a refresh that failed: the next one that works takes it away.
    let pollFailed = false;
    // What is drawn, for the chat, and which request may draw it (screen-context.js). A refresh while a job runs, and
    // more rows, keep what is shown; another job or the list replaces it.
    const state = screenContext.createViewState({ mode: "list" });
    let overviewOpen = false;
    let shownJob = null;
    // The first page of each converted file (detail-view.js).
    const drawPicture = createThumbnails(element, call);

    const visible = () => !element.classList.contains("hidden-view");

    function schedule(active) {
      clearTimeout(timer);
      timer = active && visible() ? setTimeout(() => (opened ? openJob(opened, true) : loadList(null, true)), POLL_MS) : null;
    }

    function actions(job) {
      const buttons = [];
      const act = (action, label, primary = false, approval = null) => buttons.push(button(label, primary ? "" : "secondary", async () => {
        try {
          const changed = await call("changeJob", action, job.number, job.revision, null, null, approval);
          onChange?.(changed);
          await openJob(job.number);
        } catch (error) {
          message.textContent = error.message;
        }
      }));
      if (job.state === "waiting_for_start") {
        act("cancel", "Cancel");
        if (job.look_first) {
          act("look_again", "Look again");
        }
        act("start", "Start", true);
      } else if (job.state === "running") {
        act("stop", "Stop");
      }
      if (job.state === "stopped" && job.counts.stopped) {
        act("resume", "Resume", true);
      }
      if (job.retry) {
        // The button says what the click approves, and the click sends exactly that.
        act("retry", retryLabel(job.retry), true, job.retry);
      } else if (!job.look_first && ["done_with_errors", "failed", "stopped"].includes(job.state) && (job.counts.failed || job.counts.needs_review)) {
        act("retry", "Retry the failed");
      }
      return create("div", "form-actions", ...buttons);
    }

    // One row, as in the Library: a picture with how far it is, its name, one line, and the bar while it runs.
    function drawCard(job) {
      const found = progressOf(job);
      const label = job.state === "running" ? `${Math.floor((100 * found.value) / found.max)}%`
        : MARKS[job.state] ?? MARKS[{ done_with_errors: "failed", waiting_for_start: "waiting" }[job.state]] ?? "·";
      return listRow({
        picture: labelPicture(label, `job-mark ${job.state}`),
        title: job.name ?? jobName(job.title),
        line: [rowId(job.id ?? `#${job.number}`), " · ", [`#${job.number}`, job.kind_title, jobStateText(job.state), ...(job.state === "running" ? [] : [found.text]),
          new Date(job.created).toLocaleString()].filter(Boolean).join(" · ")],
        below: job.state === "running" && job.total ? [progressBlock(job)] : [],
        onOpen: () => openJob(job.number),
        className: "job",
      });
    }

    // The kinds to choose from, and the form, only for what this version can do.
    async function loadAnalysis() {
      const operations = await analysis.load();
      const there = [...filter.options].some(({ value }) => value === "document_analysis");
      if (operations.length && !there) {
        filter.append(new Option("Analysing documents", "document_analysis"));
      }
    }

    async function loadList(cursor = null, quiet = false) {
      const current = cursor || quiet ? state.more() : state.begin({ mode: "list" });
      // Something else is opening: it draws, and polls again if needed.
      if (current === null) {
        return;
      }
      opened = null;
      details.hidden = true;
      listBox.hidden = false;
      closeDetail(element);
      if (!quiet) {
        message.textContent = cursor ? "" : "Loading the jobs…";
      }
      try {
        const page = await call("jobs", filter.value || null, cursor, false);
        if (!state.isLatest(current)) {
          return;
        }
        const cards = page.jobs.map(drawCard);
        if (cursor) {
          list.append(...cards);
        } else {
          list.replaceChildren(...cards);
        }
        pager.update(page, !cursor);
        message.textContent = page.jobs.length || cursor ? "" : "No jobs. /library add starts one.";
        schedule(!cursor && page.jobs.some((job) => ACTIVE.has(job.state)));
        state.drawn(current, { mode: "list", kind: filter.value || null });
      } catch (error) {
        message.textContent = error.message;
        state.failed(current);
        if (quiet) {
          schedule(true);
        }
      }
    }

    // Before Start: a check box for each format. A change makes a new revision of the overview.
    function formatChoices(job) {
      const box = create("fieldset", "job-formats", create("legend", "model-detail", "Formats to convert"));
      for (const choice of job.overview.formats) {
        const label = create("label", "");
        const input = document.createElement("input");
        input.type = "checkbox";
        input.checked = choice.selected;
        input.addEventListener("change", async () => {
          box.disabled = true;
          try {
            await call("changeJob", "select", job.number, null, null, { formats: { [choice.format]: input.checked } });
          } catch (error) {
            message.textContent = error.message;
          }
          await openJob(job.number);
        });
        label.append(input, ` ${choice.name} (${choice.count.toLocaleString("en")})`);
        box.append(label);
      }
      return box;
    }

    // Before Start, for a job that adds files: the collection that its documents go in. Empty for none.
    function collectionChoice(job) {
      const form = create("form", "job-collection");
      const input = document.createElement("input");
      input.type = "text";
      input.maxLength = 100;
      input.value = job.overview.collection ?? "";
      input.placeholder = "None";
      input.setAttribute("aria-label", "Collection");
      const save = create("button", "secondary", "Change");
      save.type = "submit";
      form.append(create("span", "model-detail", "Collection: "), input, " ", save);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        save.disabled = true;
        try {
          await call("changeJob", "select", job.number, null, null, { collection: input.value.trim() });
        } catch (error) {
          message.textContent = error.message;
        }
        await openJob(job.number);
      });
      return form;
    }

    // One row, as in the Library: the first page once it is converted, else a mark of its state; the name; what
    // differs from file to file, and the state when it is not done; and why it failed, below.
    function drawItem(item, inJob) {
      const name = item.label ?? `Item ${item.ordinal}`;
      const state = { running: inJob.look_first ? "working" : "converting", waiting: "", planned: "", done: "" }[item.state] ?? jobStateText(item.state);
      const failed = item.reason && !["done", "waiting", "planned", "running"].includes(item.state);
      const row = listRow({
        chips: item.session ? [sessionButton(item, () => row.extra)] : [],
        picture: item.asset && item.state === "done"
          ? drawPicture({ reference: item.asset, pages: item.pages }, (item.format ?? "").slice(0, 4).toUpperCase() || "✓")
          : labelPicture(MARKS[item.state] ?? "·", `job-mark ${item.state}`),
        title: name,
        line: [...(item.asset_id ? [rowId(item.asset_id), " · "] : []), [item.detail, state].filter(Boolean).join(" · ")],
        onOpen: item.asset ? () => onOpenItem?.(item) : null,
        note: failed ? create("p", "job-item-reason", item.reason) : null,
        className: `job-item ${item.state}`,
      });
      const shown = openSessions.get(item.session);
      if (shown) {
        row.extra.hidden = false;
        row.extra.append(shown.element);
        shown.load();
      }
      return row;
    }

    // What the model was asked for this document, and what it answered, folded out under its row.
    function sessionButton(item, under) {
      const open = button("Session", "text-button", () => {
        const shown = openSessions.get(item.session);
        if (shown) {
          shown.element.remove();
          openSessions.delete(item.session);
          under().hidden = !under().childNodes.length;
        } else {
          const view = createJobSession({ call, id: item.session });
          openSessions.set(item.session, view);
          under().append(view.element);
          under().hidden = false;
          view.load();
        }
        open.setAttribute("aria-expanded", String(!shown));
      });
      open.setAttribute("aria-expanded", String(openSessions.has(item.session)));
      open.title = `Every request to the model and every answer: ${item.session}`;
      return open;
    }

    async function openJob(number, quiet = false) {
      const current = quiet ? state.more() : state.begin({ mode: "detail" });
      if (current === null) {
        return;
      }
      if (opened !== number) {
        openSessions.clear();
      }
      opened = number;
      try {
        const [job, items] = await Promise.all([
          call("job", number), call("jobItems", number, onlyFailed ? "failed" : null, null),
        ]);
        if (!state.isLatest(current)) {
          return;
        }
        const firstShown = details.hidden;
        listBox.hidden = true;
        details.hidden = false;
        itemCursor = items.next_cursor;
        const overview = job.overview ?? {};
        // Details: the job's number, what it works on, when it ran, and the overview. Before Start the overview is
        // the page, so Details is open; after it, it folds away under the progress, and stays as you left it.
        const waiting = job.state === "waiting_for_start" || job.state === "scanning" || !job.started;
        const time = (value) => (value ? new Date(value).toLocaleString() : null);
        const overviewBox = detailsBox({
          open: waiting || (overviewOpen && opened === shownJob),
          rows: [
            ["ID", idValue(job.id ?? "")],
            ["Number", `#${job.number}`],
            ["Name", job.name],
            ["Kind", job.kind_title],
            ["Asked for", job.title],
            ["State", jobStateText(job.state)],
            ["Created", time(job.created)],
            ["Started", time(job.started)],
            ["Ended", time(job.ended)],
            ["Session", job.session],
            ["Overview", (overview.lines ?? [])],
          ],
        });
        overviewBox.addEventListener("toggle", () => {
          overviewOpen = overviewBox.open;
        });
        shownJob = opened;
        const counts = job.counts ?? {};
        const failures = (counts.failed ?? 0) + (counts.needs_review ?? 0);
        const failedToggle = create("label", "model-detail");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = onlyFailed;
        box.addEventListener("change", () => {
          onlyFailed = box.checked;
          openJob(number);
        });
        failedToggle.append(box, " Only the failed");
        failedToggle.hidden = !failures && !onlyFailed;
        const itemList = create("div", "card-list document-rows job-items", ...items.items.map((item) => drawItem(item, job)));
        const more = button("Show more", "text-button", async () => {
          const next = await call("jobItems", number, onlyFailed ? "failed" : null, itemCursor);
          itemCursor = next.next_cursor;
          itemList.append(...next.items.map((item) => drawItem(item, job)));
          more.hidden = !next.has_more;
        });
        more.hidden = !items.has_more;
        const name = job.name ?? jobName(job.title);
        const bar = detailBar({
          title: name, label: "All jobs", back: () => loadList(),
          origin: `${job.kind_title} · #${job.number} · ${jobStateText(job.state)}${name !== job.title ? ` · ${job.title}` : ""}`,
          tools: [actions(job)],
        });
        const focused = details.contains(document.activeElement);
        results.show(job);
        details.replaceChildren(
          bar,
          ...(job.started ? [progressBlock(job)] : []),
          ...(job.message ? [create("p", "model-detail", job.message)] : []),
          overviewBox,
          ...(job.state === "waiting_for_start" && overview.formats?.length ? [formatChoices(job)] : []),
          ...(job.state === "waiting_for_start" && job.kind === "library_add" ? [collectionChoice(job)] : []),
          results.element,
          create("div", "job-items-head", create("h4", "", plural(job.total ?? 0, job.items_name ?? ["item", "items"])),
            failedToggle),
          itemList, more,
        );
        openDetail(element, () => loadList());
        if (firstShown) {
          bar.back.focus();
        } else if (focused && !details.contains(document.activeElement)) {
          // A refresh drew the page again: keep the focus in it.
          bar.back.focus({ preventScroll: true });
        }
        // Its overview was on screen: /jobs start can start it now.
        noteOverview(job);
        if (!quiet || pollFailed) {
          message.textContent = "";
          pollFailed = false;
        }
        schedule(ACTIVE.has(job.state));
        // The job and the revision of its overview that the user sees. Its items are rows, never a selection.
        state.drawn(current, { mode: "detail", job: job.number, revision: job.revision, items: onlyFailed ? "failed" : "all" });
      } catch (error) {
        message.textContent = error.message;
        state.failed(current);
        if (quiet) {
          pollFailed = true;
          schedule(true);
        }
      }
    }

    filter.addEventListener("change", () => loadList());
    element.querySelector(".clear-jobs").addEventListener("click", async () => {
      try {
        await call("changeJob", "hide", null, null, filter.value || null);
        await loadList();
      } catch (error) {
        message.textContent = error.message;
      }
    });

    return {
      // kind: only the jobs of one kind, such as library_add for /library jobs.
      load(kind = "") {
        filter.value = kind;
        loadAnalysis().catch(() => {});
        return loadList();
      },
      open: (number) => openJob(number),
      stop: () => clearTimeout(timer),
      screen: () => jobScreen(state.now),
    };
  }

  // What the Jobs view shows, for the chat (screen-context.js): the list with its kind, or one job by its number with
  // the revision of the overview on screen and which items are listed. While loading or after an error, only the mode
  // and status.
  function jobScreen({ mode, status, kind, job, revision, items }) {
    if (status !== "ready") {
      return { mode, status };
    }
    if (mode === "list") {
      return { mode, status, ...(kind ? { kind } : {}) };
    }
    if (!Number.isInteger(job)) {
      return null;
    }
    return { mode, status, job, ...(Number.isInteger(revision) ? { revision } : {}), ...(items ? { items } : {}) };
  }

  return { createJobPanel, jobLine, jobStateText, progressOf, progressBlock, jobScreen };
})();

if (typeof module !== "undefined") {
  module.exports = { jobLine, jobStateText, progressOf, jobScreen };
}
