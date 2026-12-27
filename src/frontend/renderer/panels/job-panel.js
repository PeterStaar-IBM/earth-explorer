// The Jobs view: background work of all kinds. A job shows its overview and waits for Start; then its progress.
// The view asks the backend again once a second while it is open and a job is active, and never when it is hidden.
const { createJobPanel, jobLine, jobStateText, progressOf, progressBlock } = (() => {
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

  // One line for a job, for the list and the chat: "#12 · ~/papers · 34 of 166 · 2 failed · 3 min left".
  function jobLine(job) {
    const counts = job.counts ?? {};
    const finished = (counts.done ?? 0) + (counts.failed ?? 0) + (counts.needs_review ?? 0) + (counts.stopped ?? 0);
    const parts = [`#${job.number}`, job.title];
    if (job.state === "running") {
      parts.push(`${finished.toLocaleString("en")} of ${plural(job.total, job.items_name)}`);
    } else if (job.state === "waiting_for_start") {
      parts.push(`waiting for Start · ${plural(job.total, job.items_name)}`);
    } else {
      parts.push(jobStateText(job.state));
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

  function createJobPanel({ element, call, onOpenItem, onChange }) {
    const list = element.querySelector(".card-list");
    const message = element.querySelector(".page-message");
    const filter = element.querySelector(".job-kind");
    const details = element.querySelector(".job-details");
    const listBox = element.querySelector(".job-list");
    const pager = createListPager(list, { onMore: (cursor) => loadList(cursor), onRefresh: () => loadList() });
    let opened = null;
    let itemCursor = null;
    let onlyFailed = false;
    let timer = null;
    let drawing = 0;

    const visible = () => !element.classList.contains("hidden-view");

    function schedule(active) {
      clearTimeout(timer);
      timer = active && visible() ? setTimeout(() => (opened ? openJob(opened, true) : loadList(null, true)), POLL_MS) : null;
    }

    function actions(job) {
      const buttons = [];
      const act = (action, label, primary = false) => buttons.push(button(label, primary ? "" : "secondary", async () => {
        try {
          const changed = await call("changeJob", action, job.number, job.revision);
          onChange?.(changed);
          await openJob(job.number);
        } catch (error) {
          message.textContent = error.message;
        }
      }));
      if (job.state === "waiting_for_start") {
        act("cancel", "Cancel");
        act("start", "Start", true);
      } else if (job.state === "running") {
        act("stop", "Stop");
      }
      if (job.state === "stopped" && job.counts.stopped) {
        act("resume", "Resume", true);
      }
      if (["done_with_errors", "failed", "stopped"].includes(job.state) && (job.counts.failed || job.counts.needs_review)) {
        act("retry", "Retry the failed");
      }
      return create("div", "form-actions", ...buttons);
    }

    function drawCard(job) {
      const card = create("section", "server job");
      const open = button(jobLine(job), "text-button job-title", () => openJob(job.number));
      card.append(create("header", "server-title", open, create("span", `model-status${job.state === "done" ? " ready" : ""}`,
        jobStateText(job.state))));
      card.append(create("p", "model-detail", `${job.kind_title} · ${new Date(job.created).toLocaleString()}`));
      if (job.message) {
        card.append(create("p", "model-detail", job.message));
      }
      if (job.state === "running" && job.total) {
        card.append(progressBlock(job));
      }
      return card;
    }

    async function loadList(cursor = null, quiet = false) {
      const current = ++drawing;
      opened = null;
      details.hidden = true;
      listBox.hidden = false;
      if (!quiet) {
        message.textContent = cursor ? "" : "Loading the jobs…";
      }
      try {
        const page = await call("jobs", filter.value || null, cursor, false);
        if (current !== drawing) {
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
      } catch (error) {
        message.textContent = error.message;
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

    // One quiet row: a mark, the name, what differs from file to file, and the state when it is not done.
    function drawItem(item) {
      const row = create("li", `job-item ${item.state}`);
      const name = item.label ?? `Item ${item.ordinal}`;
      const label = item.asset ? button(name, "text-button job-item-name", () => onOpenItem?.(item))
        : create("span", "job-item-name", name);
      const state = { running: "converting", waiting: "", planned: "", done: "" }[item.state] ?? jobStateText(item.state);
      row.append(create("span", "job-mark", MARKS[item.state] ?? "·"), label,
        create("span", "model-detail", [item.detail, state].filter(Boolean).join(" · ")));
      if (item.reason && !["done", "waiting", "planned", "running"].includes(item.state)) {
        row.append(create("p", "job-item-reason", item.reason));
      }
      return row;
    }

    async function openJob(number, quiet = false) {
      const current = ++drawing;
      opened = number;
      try {
        const [job, items] = await Promise.all([
          call("job", number), call("jobItems", number, onlyFailed ? "failed" : null, null),
        ]);
        if (current !== drawing) {
          return;
        }
        listBox.hidden = true;
        details.hidden = false;
        itemCursor = items.next_cursor;
        const overview = job.overview ?? {};
        const lines = (overview.lines ?? []).map((line) => create("p", "", line));
        // Before Start the overview is the page; after it, it folds away under the progress.
        const waiting = job.state === "waiting_for_start" || job.state === "scanning" || !job.started;
        const overviewBox = waiting ? create("div", "job-overview", ...lines)
          : create("details", "job-overview", create("summary", "", "Overview"), ...lines);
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
        const itemList = create("ol", "job-items", ...items.items.map(drawItem));
        const more = button("Show more", "text-button", async () => {
          const next = await call("jobItems", number, onlyFailed ? "failed" : null, itemCursor);
          itemCursor = next.next_cursor;
          itemList.append(...next.items.map(drawItem));
          more.hidden = !next.has_more;
        });
        more.hidden = !items.has_more;
        const name = typeof jobName === "function" ? jobName(job.title) : job.title;
        details.replaceChildren(
          button("← All jobs", "text-button", () => loadList()),
          create("header", "job-head", create("h3", "", name),
            create("span", `model-status${job.state === "done" ? " ready" : ""}`, jobStateText(job.state))),
          create("p", "model-detail source-path", `${job.kind_title} · #${job.number}${name !== job.title ? ` · ${job.title}` : ""}`),
          ...(job.started ? [progressBlock(job)] : []),
          ...(job.message ? [create("p", "model-detail", job.message)] : []),
          overviewBox,
          ...(job.state === "waiting_for_start" && overview.formats?.length ? [formatChoices(job)] : []),
          ...(job.state === "waiting_for_start" && job.kind === "library_add" ? [collectionChoice(job)] : []),
          actions(job),
          create("div", "job-items-head", create("h4", "", plural(job.total ?? 0, job.items_name ?? ["item", "items"])),
            failedToggle),
          itemList, more,
        );
        if (!quiet) {
          message.textContent = "";
        }
        schedule(ACTIVE.has(job.state));
      } catch (error) {
        message.textContent = error.message;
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
        return loadList();
      },
      open: (number) => openJob(number),
      stop: () => clearTimeout(timer),
    };
  }

  return { createJobPanel, jobLine, jobStateText, progressOf, progressBlock };
})();

if (typeof module !== "undefined") {
  module.exports = { jobLine, jobStateText, progressOf };
}
