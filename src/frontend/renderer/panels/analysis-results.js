// What an analysis job found, in the Jobs view: for each document the fields with their value before and after, the
// places in the document that say so, and what the user decides: accept, reject, undo (analysis_results.py).
const { createAnalysisResults, resultValue, resultsLine, reviewOf } = (() => {
  const STATES = {
    pending: "To review", saved: "Saved", accepted: "Accepted", kept: "Kept what was there", unchanged: "Unchanged", rejected: "Rejected", undone: "Undone",
    unsavable: "Can't be stored", none_found: "Not found",
  };
  const ACTIONS = { undo: "Undo", reopen: "Review again" };

  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  function button(label, className, onClick) {
    const node = create("button", className, label);
    node.type = "button";
    node.addEventListener("click", onClick);
    return node;
  }

  const fieldName = (field) => METADATA_FIELDS.find(([name]) => name === field)?.[1] ?? field;

  // A value in one text. count: how many items it has, when only the first are here.
  function resultValue(field, value, count = null) {
    if (value === null || value === undefined) {
      return "nothing";
    }
    if (field === "authors") {
      return value.map((author) => {
        const more = [...(author.affiliations ?? []), author.orcid, author.corresponding ? "corresponding" : null].filter(Boolean);
        return `${authorName(author)}${more.length ? ` (${more.join("; ")})` : ""}`;
      }).join(", ");
    }
    if (Array.isArray(value)) {
      const more = (count ?? value.length) - value.length;
      return `${value.join(field === "references" ? "\n" : "; ")}${more > 0 ? `\nand ${more.toLocaleString("en")} more` : ""}`;
    }
    return String(value);
  }

  // "3 to review · 24 saved · 5 unchanged"
  function resultsLine(results) {
    return Object.entries(results?.states ?? {}).map(([state, count]) => `${count.toLocaleString("en")} ${STATES[state].toLowerCase()}`).join(" · ");
  }

  // A decision about what is on screen: the revision that it shows, and an ID for this click.
  function reviewOf(page, changes) {
    return { action_id: crypto.randomUUID(), revision: page.revision, changes };
  }

  // ordinal: only one document of the job, under its row, so without its title and without a filter.
  function createAnalysisResults({ call, onOpenDocument, onDecided, ordinal = null }) {
    const box = create("section", "analysis-results");
    let job = null;
    let state = null;
    let page = null;
    let chosen = new Set();
    let latest = 0;
    let shownKey = null;

    const say = (text) => {
      box.querySelector(".result-message").textContent = text;
    };

    async function decide(action, changes) {
      const buttons = [...box.querySelectorAll("button, input, select")];
      buttons.forEach((each) => {
        each.disabled = true;
      });
      let text = "";
      try {
        const { review } = await call("changeJob", action, job.number, null, null, null, null, reviewOf(page, changes));
        text = review.changed.length
          ? `${review.changed.length.toLocaleString("en")} not done. ${[...new Set(review.changed.map(({ reason }) => reason))].join(" ")}` : "";
        onDecided();
      } catch (error) {
        text = error.message;
      }
      await load();
      say(text);
    }

    // The words in the document, with what is around them.
    function placeButton(evidence, under) {
      let shown = null;
      const open = button(`p. ${evidence.page}`, "text-button page-link", async () => {
        if (shown) {
          shown.remove();
          shown = null;
          open.setAttribute("aria-expanded", "false");
          return;
        }
        shown = create("blockquote", "result-place", "Loading…");
        under.append(shown);
        open.setAttribute("aria-expanded", "true");
        try {
          const found = await call("jobEvidence", job.number, evidence.id);
          const section = [...(found.section ?? []), ...(found.headers ?? [])].join(" › ");
          shown.replaceChildren(...(section ? [create("span", "model-detail", section), document.createElement("br")] : []),
            found.before ?? "", create("mark", "", found.excerpt ?? ""), found.after ?? "");
        } catch (error) {
          shown.replaceChildren(error.message);
        }
      });
      open.setAttribute("aria-expanded", "false");
      open.title = "Show it in the document";
      return open;
    }

    function drawChange(change, document_) {
      const name = fieldName(change.field);
      const places = create("div", "result-places");
      const after = create("div", "result-value");
      const under = create("div", "");
      const draw = (each) => {
        const seen = new Set();
        if (Array.isArray(each.after) && each.field !== "authors") {
          // Each entry with the place that says it.
          const more = (each.after_count ?? 0) - each.found.length;
          after.replaceChildren(...each.found.map(({ value, evidence }) => {
            const item = create("div", "result-item", value, " ");
            item.append(...evidence.map((one) => placeButton(one, item)));
            return item;
          }), ...(more > 0 ? [`and ${more.toLocaleString("en")} more`] : []));
          places.replaceChildren();
          return;
        }
        after.textContent = each.state === "none_found" ? "–" : resultValue(each.field, each.after, each.after_count);
        places.replaceChildren(...each.found.flatMap(({ evidence }) => evidence).filter(({ id }) => !seen.has(id) && seen.add(id))
          .map((evidence) => placeButton(evidence, under)));
      };
      draw(change);
      const long = change.after_count || change.before_count;
      const before = ["pending", "saved", "accepted", "rejected", "kept"].includes(change.state) && change.before !== null
        ? create("div", `result-before${change.state === "kept" ? " kept" : ""}`, resultValue(change.field, change.before, change.before_count)) : null;
      const all = long ? button("Show all", "text-button", async () => {
        try {
          const whole = await call("jobResult", job.number, change.id);
          draw(whole);
          if (before) {
            before.textContent = resultValue(whole.field, whole.before);
          }
          all.remove();
        } catch (error) {
          say(error.message);
        }
      }) : null;
      const mark = document.createElement("input");
      mark.type = "checkbox";
      mark.checked = chosen.has(change.id);
      mark.setAttribute("aria-label", `${name} of ${document_.title}`);
      mark.addEventListener("change", () => {
        chosen[mark.checked ? "add" : "delete"](change.id);
        drawActions();
      });
      // What was kept is replaced one at a time, so that Select all never takes away what somebody wrote.
      const ended = job.state !== "running";
      const reviewable = change.state === "pending" && ended;
      if (reviewable) {
        mark.dataset.change = change.id;
      }
      return create("div", `result-change ${change.state}`,
        create("div", "result-field", ...(reviewable ? [mark, " "] : []), name),
        create("div", "", ...(before ? [before] : []), after, ...(change.reason ? [create("p", "model-detail", change.reason)] : []), under),
        create("div", "result-side", create("span", "model-detail", change.state === "saved" && change.before !== null ? "Replaced" : STATES[change.state]), places, ...(all ? [all] : []),
          ...(change.state === "kept" && ended ? [button("Use this instead", "text-button", () => decide("accept", [change.id]))] : []),
          ...change.actions.filter((action) => ACTIONS[action] && ended).map((action) =>
            button(ACTIONS[action], "text-button", () => decide(action, [change.id])))));
    }

    function drawDocument(each) {
      const missing = [...(each.notes.not_verified ?? []).map((field) => `${fieldName(field)} (not in these words)`),
        ...(each.notes.not_found ?? []).map(fieldName)];
      return create("article", "result-document",
        ...(ordinal ? [] : [create("h5", "", button(each.title, "text-button", () => onOpenDocument(each.asset)),
          create("span", "model-detail", ` version ${each.version}${each.available ? "" : " · in the trash"}`))]),
        ...each.changes.map((change) => drawChange(change, each)),
        ...(missing.length && !state ? [create("p", "model-detail", `Not found: ${missing.join(", ")}.`)] : []));
    }

    function drawActions() {
      const marks = [...box.querySelectorAll("input[data-change]")];
      const actions = box.querySelector(".result-actions");
      actions.hidden = !marks.length;
      const every = marks.length > 0 && marks.every((mark) => mark.checked);
      actions.replaceChildren(
        button(every ? "Select none" : "Select all shown", "text-button", () => {
          chosen = new Set(every ? [] : marks.map((mark) => mark.dataset.change));
          marks.forEach((mark) => {
            mark.checked = !every;
          });
          drawActions();
        }),
        ...[["reject", "Reject", "secondary"], ["accept", "Accept", ""]].map(([action, label, style]) => {
          const node = button(`${label}${chosen.size ? ` ${chosen.size.toLocaleString("en")}` : " selected"}`, style, () => decide(action, [...chosen]));
          node.disabled = !chosen.size;
          return node;
        }));
    }

    // cursor: more documents of the same revision, below those that are shown.
    async function load(cursor = null) {
      latest += 1;
      const current = latest;
      let next;
      try {
        next = await call("jobResults", job.number, state, cursor, ordinal);
      } catch (error) {
        if (current === latest) {
          say(error.message);
        }
        return;
      }
      if (current !== latest) {
        return;
      }
      if (!cursor) {
        chosen = new Set();
      }
      page = next;
      const states = page.counts?.states ?? {};
      const filter = document.createElement("select");
      filter.setAttribute("aria-label", "Results to show");
      filter.append(new Option("All results", ""), ...Object.entries(states).map(([name, count]) => new Option(`${STATES[name]} (${count})`, name)));
      if (state && !states[state]) {
        // The last one was decided: everything is shown again.
        state = null;
        load();
        return;
      }
      filter.value = state ?? "";
      filter.addEventListener("change", () => {
        state = filter.value || null;
        load();
      });
      const list = cursor ? box.querySelector(".result-list") : create("div", "result-list");
      list.append(...page.documents.map(drawDocument));
      const more = button("Show more", "text-button", () => load(page.next_cursor));
      more.hidden = !page.has_more;
      box.replaceChildren(...(ordinal ? [] : [create("div", "job-items-head", create("h4", "", "Results"), filter)]),
        create("p", "form-error result-message"), list, more, create("div", "form-actions result-actions"));
      drawActions();
    }

    return {
      element: box,
      // The results of a job once it has ended, or of one document as soon as it is done. key: what is shown changes
      // with it, and is else not drawn again.
      show(next, key = next.progress?.results?.revision) {
        const results = next.progress?.results;
        const ready = results && (ordinal !== null || !["running", "scanning"].includes(next.state));
        box.hidden = !ready;
        if (!ready) {
          job = null;
          return;
        }
        const same = job?.number === next.number && shownKey === key;
        shownKey = key;
        if (job?.number !== next.number) {
          state = results.states.pending && !ordinal ? "pending" : null;
          box.replaceChildren(create("p", "form-error result-message"));
        }
        job = next;
        if (!same) {
          load();
        }
      },
    };
  }

  return { createAnalysisResults, resultValue, resultsLine, reviewOf };
})();

if (typeof module !== "undefined") {
  module.exports = { createAnalysisResults, resultValue, resultsLine, reviewOf };
}
