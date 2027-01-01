// The Jobs view: background work of all kinds. A job shows its overview and waits for Start; then its progress.
// The view asks the backend again once a second while it is open and a job is active, and never when it is hidden.
const { createJobPanel, jobLine, jobStateText, progressOf, progressBlock, jobScreen, countsByState } = (() => {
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
    // A step that waits for a decision did not fail.
    const failed = (counts.failed ?? 0) + (progress.makes ? 0 : counts.needs_review ?? 0);
    const parts = [
      ...(progress.run_revision > 1 ? [`Run ${progress.run_revision}`] : []),
      ...(job.state === "running" && stage && stage.stage !== "finish"
        // Not "2 of 6 documents · 2 of 6 documents", for a stage with one step in each document.
        ? [stage.title, ...(stage.done === documents.done && stage.total === documents.total && stage.unit[1] === "documents"
          ? [] : [`${stage.done.toLocaleString("en")} of ${plural(stage.total, stage.unit)}`])] : []),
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
    skipped: "–", retry_wait: "○" };

  // How many items are in each state, in the colours of their marks: "● 4 done ● 2 in progress ● 21 queued".
  const STATE_GROUPS = [["done", "done", ["done"]], ["running", "in progress", ["running"]],
    ["waiting", "queued", ["planned", "waiting", "retry_wait"]], ["failed", "failed", ["failed"]],
    ["needs_review", "to review", ["needs_review"]], ["stopped", "stopped", ["stopped"]], ["skipped", "skipped", ["skipped"]]];

  function countsByState(counts) {
    return STATE_GROUPS.map(([mark, name, states]) => [mark, name, states.reduce((sum, state) => sum + (counts[state] ?? 0), 0)])
      .filter(([, , count]) => count);
  }

  // makes: a job with steps after its documents, which wait for a decision when a document failed.
  function stateCounts(counts, makes = false) {
    return create("p", "job-states", ...countsByState(counts).map(([mark, name, count]) =>
      create("span", `job-state ${mark}`, `${count.toLocaleString("en")} ${makes && mark === "needs_review" ? "waiting for you" : name}`)));
  }

  function createJobPanel({ element, call, onOpenItem, onOpenDocument, onOpenTable, onShowTable, onDecided, onChange }) {
    const list = element.querySelector(".card-list");
    const message = element.querySelector(".page-message");
    const filter = element.querySelector(".job-kind");
    const stateFilter = element.querySelector(".job-state-filter");
    const analysis = createAnalysisForm({ element, call, onPrepared: (number) => openJob(number) });
    const tasks = createTaskForm({ element, call, onPrepared: (number) => openJob(number) });
    // Every result that waits, of a job that was asked to wait for a review: folded above its documents.
    const review = createAnalysisResults({ call, onOpenDocument, onDecided: () => decided() });
    const reviewTitle = create("summary", "", "");
    const reviewFold = create("details", "job-review", reviewTitle, review.element);
    let reviewJob = null;
    reviewFold.addEventListener("toggle", () => {
      if (reviewFold.open && reviewJob) {
        review.show(reviewJob);
      }
    });
    const details = element.querySelector(".job-details");
    const listBox = element.querySelector(".job-list");
    const pager = createListPager(list, { onMore: (cursor) => loadList(cursor), onRefresh: () => loadList() });
    // What is folded under the documents of the open job (foldOf).
    const folds = new Map();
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
        // Start would be refused (stale: the overview no longer holds; blocked: the work can't fit in the model).
        if (!job.overview?.stale && !job.overview?.blocked) {
          act("start", "Start", true);
        }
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
      if (job.progress?.gap) {
        act("write_without", gapLabel(job.progress.gap), false, job.progress.gap);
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
      const [operations] = await Promise.all([analysis.load(), tasks.load()]);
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
        // As asked: a filter that changes meanwhile loads the list again.
        const [kind, jobState] = [filter.value || null, stateFilter.value || null];
        const page = await call("jobs", kind, cursor, false, jobState);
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
        message.textContent = page.jobs.length || cursor ? ""
          : kind || jobState ? "No jobs match these filters." : "No jobs. /library add starts one.";
        // A list of only running jobs can get one that this list doesn't show yet.
        schedule(!cursor && (ACTIVE.has(jobState) || page.jobs.some((job) => ACTIVE.has(job.state))));
        state.drawn(current, { mode: "list", kind, state: jobState });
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
      const state = { running: inJob.look_first ? "working" : "converting", waiting: inJob.look_first ? "queued" : "", planned: "", done: "", ...(inJob.progress?.makes ? { needs_review: "waits for you" } : {}) }[item.state] ?? jobStateText(item.state);
      const failed = item.reason && !["done", "waiting", "planned", "running"].includes(item.state);
      const row = listRow({
        // A job that reads documents shows the state of each: their pages say nothing about it.
        picture: item.asset && item.state === "done" && !inJob.look_first
          ? drawPicture({ reference: item.asset, pages: item.pages }, (item.format ?? "").slice(0, 4).toUpperCase() || "✓")
          : labelPicture(MARKS[item.state] ?? "·", `job-mark ${item.state}`),
        title: name,
        line: [...(item.asset_id ? [rowId(item.asset_id), " · "] : []), [item.detail, state].filter(Boolean).join(" · ")],
        onOpen: item.asset ? () => onOpenItem?.(item) : null,
        note: failed ? create("p", "job-item-reason", item.reason) : null,
        className: `job-item ${item.state}`,
      });
      const under = foldsOf(item, inJob);
      if (under.length) {
        row.extra.hidden = false;
        row.extra.append(create("div", "job-folds", ...under));
      }
      return row;
    }

    // One fold under a document. make: its content, an element with load(), which is called when it opens and when the
    // job is drawn again. The fold stays the same node, so that what is open stays open.
    function foldOf(key, title, about, make, refresh) {
      let fold = folds.get(key);
      if (!fold) {
        const node = create("details", "job-fold");
        const line = create("span", "model-detail", "");
        node.append(create("summary", "", title, " ", line));
        fold = { node, line, view: null, refresh };
        node.addEventListener("toggle", () => {
          if (node.open) {
            if (!fold.view) {
              fold.view = make();
              node.append(fold.view.element);
            }
            fold.refresh(fold.view);
          }
        });
        folds.set(key, fold);
      }
      fold.refresh = refresh;
      fold.line.textContent = about;
      if (fold.node.open && fold.view) {
        refresh(fold.view);
      }
      return fold.node;
    }

    // Under a document of an analysis: what came out of it, and what the model was asked and answered.
    function foldsOf(item, job) {
      const running = job.state === "running";
      return [
        ...(item.results ? [foldOf(`result:${item.ordinal}`, "Result",
          keeps(job) ? keptLine(item, job.overview?.operation === "summarize" ? "note" : "row") : resultsLine({ states: item.results }),
          () => createAnalysisResults({ call, onOpenDocument, onDecided: decided, ordinal: item.ordinal }),
          // While the job runs, the results of the other documents change nothing here.
          (view) => view.show(job, running ? JSON.stringify(item.results) : `ended ${job.progress?.results?.revision}`))] : []),
        ...(item.session ? [foldOf(`session:${item.ordinal}`, "Session", "",
          () => createJobSession({ call, id: item.session }), (view) => view.load())] : []),
      ];
    }

    // Whether the results of a job stay in it, such as labels and rows, next to the table or document that it makes.
    const keeps = (job) => job.progress?.makes || ["classify", "extract"].includes(job.overview?.operation);

    // What the job made of its documents, with the sentences and their places folded under it; or what it waits for.
    function outputLine(job) {
      const made = job.overview?.made;
      if (made) {
        // A task of an agent. The table opens when somebody clicks: nothing moves by itself.
        return [create("p", "job-output", ...(made.table ? ["Made: ", made.available
          ? button(made.title, "text-button", () => onOpenTable(made.table)) : made.title, ` ${regionsText(made)}${made.available ? "" : " · in the trash"}`,
          ...(made.available && onShowTable ? [" ", button("Show on the globe", "text-button", () => onShowTable(made.table))] : [])]
          : ["Nothing was found, so no table was made."])),
        ...countedLines(made).map((line) => create("p", "model-detail", line)),
        ...(made.note ? [create("p", "model-detail", made.note)] : [])];
      }
      const text = madeText(job.progress ?? {});
      if (!text) {
        return [];
      }
      const { output } = job.progress;
      const open = output?.title && output.available
        ? button(output.title, "text-button", () => (output.kind === "table" ? onOpenTable : onOpenDocument)(output.reference)) : output?.title;
      return [
        create("p", "job-output", ...(open ? ["Made: ", open, ` ${text}${output.available ? "" : " · in the trash"}`] : [text])),
        ...(output?.notes.statements !== undefined ? [create("div", "job-folds", foldOf("written", "Sentences and their sources", "",
          () => createStatements({ call, onOpenDocument, job: job.number }), (view) => view.show(output.operation)))] : []),
      ];
    }

    // For a job that made no table by itself, as it was stopped or is from before jobs did: a button that makes it, and
    // the tables that were made that way. One click makes one table, also when it is sent twice.
    function tableLine(job) {
      const { can_save: canSave, results } = job.progress ?? {};
      if (ACTIVE.has(job.state) || !keeps(job) || (!canSave && !results?.tables?.length)) {
        return null;
      }
      const actionId = crypto.randomUUID();
      const save = button("Make the table", "secondary", async () => {
        save.disabled = true;
        try {
          const { saved } = await call("changeJob", "save_table", job.number, null, null, null, null, { action_id: actionId, revision: results.revision });
          onDecided();
          await openJob(job.number, true);
          onOpenTable(saved.table);
        } catch (error) {
          message.textContent = error.message;
          save.disabled = false;
        }
      });
      return create("div", "job-tables", ...(canSave ? [save] : []), ...(results?.tables?.length ? [create("span", "model-detail", "Made: "),
        ...results.tables.map(({ table, title }) => button(title, "text-button", () => onOpenTable(table)))] : []));
    }

    function decided() {
      onDecided();
      openJob(opened, true);
    }

    async function openJob(number, quiet = false) {
      const current = quiet ? state.more() : state.begin({ mode: "detail" });
      if (current === null) {
        return;
      }
      if (opened !== number) {
        folds.clear();
        reviewFold.open = false;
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
        const waits = ACTIVE.has(job.state) ? 0 : job.progress?.results?.states.pending ?? 0;
        reviewJob = job;
        reviewFold.hidden = !waits;
        reviewTitle.textContent = `${plural(waits, ["result waits", "results wait"])} for your review`;
        if (waits && reviewFold.open) {
          review.show(job);
        }
        details.replaceChildren(
          bar,
          ...(job.started ? [progressBlock(job)] : []),
          ...(job.message ? [create("p", "model-detail", job.message)] : []),
          ...(job.overview?.stale ?? job.overview?.blocked ? [create("p", "form-error", job.overview.stale ?? job.overview.blocked)] : []),
          overviewBox,
          ...(job.state === "waiting_for_start" && overview.formats?.length ? [formatChoices(job)] : []),
          ...(job.state === "waiting_for_start" && job.kind === "library_add" ? [collectionChoice(job)] : []),
          reviewFold, ...outputLine(job), tableLine(job) ?? "",
          create("div", "job-items-head", create("h4", "", job.progress?.makes
            ? `${plural(job.progress.documents.total, ["document", "documents"])}, and the steps after them` : plural(job.total ?? 0, job.items_name ?? ["item", "items"])),
            stateCounts(counts, job.progress?.makes), failedToggle),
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
    stateFilter.addEventListener("change", () => loadList());
    element.querySelector(".clear-jobs").addEventListener("click", async () => {
      try {
        await call("changeJob", "hide", null, null, filter.value || null);
        await loadList();
      } catch (error) {
        message.textContent = error.message;
      }
    });

    return {
      // kind: only the jobs of one kind, such as library_add for /library jobs. state: only those in it, such as
      // running. Without them, the list has every job again.
      load(kind = "", state = "") {
        filter.value = kind;
        stateFilter.value = state;
        loadAnalysis().catch(() => {});
        return loadList();
      },
      open: (number) => openJob(number),
      stop: () => clearTimeout(timer),
      screen: () => jobScreen(state.now),
    };
  }

  // What the Jobs view shows, for the chat (screen-context.js): the list with its filters, or one job by its number with
  // the revision of the overview on screen and which items are listed. While loading or after an error, only the mode
  // and status.
  function jobScreen({ mode, status, kind, state, job, revision, items }) {
    if (status !== "ready") {
      return { mode, status };
    }
    if (mode === "list") {
      return { mode, status, ...(kind ? { kind } : {}), ...(state ? { state } : {}) };
    }
    if (!Number.isInteger(job)) {
      return null;
    }
    return { mode, status, job, ...(Number.isInteger(revision) ? { revision } : {}), ...(items ? { items } : {}) };
  }

  return { createJobPanel, jobLine, jobStateText, progressOf, progressBlock, jobScreen, countsByState };
})();

if (typeof module !== "undefined") {
  module.exports = { jobLine, jobStateText, progressOf, jobScreen, countsByState };
}
