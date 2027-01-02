// What an analysis job found, in the Jobs view: for each document the fields with their value before and after, the
// places in the document that say so, and what the user decides: accept, reject, undo (analysis_results.py).
const { createAnalysisResults, createStatements, resultValue, resultsLine, reviewOf, keptLine, cellsOf, leftOut, levelRows } = (() => {
  const STATES = {
    pending: "To review", saved: "Saved", accepted: "Accepted", kept: "Kept what was there", unchanged: "Unchanged", rejected: "Rejected", undone: "Undone",
    unsavable: "Can't be stored", none_found: "Not found", found: "Found",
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

  // "picture:4" and "table:2" are descriptions, "class:4" is the class of a picture, and "data:4" what was measured in it. They
  // are in the file of the document.
  const describedPart = (field) => /^(picture|table|class|data):(\d+)$/.exec(field);
  const NOTHING = { class: "Not classified", data: "No data" };

  // What was measured in a picture, in short: how many rows, and their columns.
  function dataLine(text) {
    const [header, ...rows] = JSON.parse(text);
    return `${rows.length.toLocaleString("en")} row${rows.length === 1 ? "" : "s"}: ${header.join(", ")}`;
  }
  const fieldName = (field) => {
    const part = describedPart(field);
    return part ? `${part[1] === "table" ? "Table" : "Picture"} ${part[2]}` : METADATA_FIELDS.find(([name]) => name === field)?.[1] ?? field;
  };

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
    if (field.startsWith("class:")) {
      return value.replaceAll("_", " ");
    }
    if (field.startsWith("data:")) {
      return dataLine(value);
    }
    if (Array.isArray(value)) {
      const more = (count ?? value.length) - value.length;
      return `${value.join(field === "references" ? "\n" : "; ")}${more > 0 ? `\nand ${more.toLocaleString("en")} more` : ""}`;
    }
    return String(value);
  }

  // What came out of a document whose results stay in the job: "model · benchmark", "12 rows · 1 left out".
  function keptLine({ labels, results = {} }, what = "row") {
    const rows = results.found ?? 0;
    return [...(labels ?? (rows ? [`${rows.toLocaleString("en")} ${what}${rows === 1 ? "" : "s"}`] : [])),
      ...(results.rejected ? [`${results.rejected.toLocaleString("en")} left out`] : []), ...(results.none_found ? ["nothing found"] : [])].join(" · ");
  }

  // The cells of a row by their column, with what is shown for each: the value, or what is printed when it is no number
  // of its column.
  function cellsOf(change) {
    return new Map(change.found.map(({ value, evidence }) => [value.column, {
      text: value.value === null || value.value === undefined ? value.printed
        : typeof value.value === "boolean" ? (value.value ? "yes" : "no") : String(value.value),
      note: value.note, evidence,
    }]));
  }

  // The rows of the two contents of a document, as it was and as the job has it: for each heading its level before and
  // after, and whether that is new. A change that was rejected or undone counts as before.
  function levelRows(headings) {
    return headings.map((each) => {
      const holds = each.change && !["rejected", "undone", "unsavable"].includes(each.change.state);
      return { ...each, after: holds ? each.change.level : each.level, changed: Boolean(each.change) };
    });
  }

  // The pictures and tables that got no description or class, by their numbers in the document.
  function leftOut(notes) {
    const left = [
      [notes.missing_images, "picture", "without an image in the file"], [notes.unreadable_images, "picture", "with an image that can't be read"],
      [notes.small_images, "picture", "too small to recognise"], [notes.no_class, "picture", "without a class"], [notes.empty_tables, "table", "without any text"],
      [notes.long_tables, "table", "too long to read"],
    ].flatMap(([numbers, kind, why]) => (numbers?.length ? [`${kind}${numbers.length === 1 ? "" : "s"} ${numbers.join(", ")}, ${why}`] : []));
    return left.length ? `Left out: ${left.join("; ")}.` : "";
  }

  // "3 to review · 24 saved · 5 unchanged"
  function resultsLine(results) {
    return Object.entries(results?.states ?? {}).map(([state, count]) => `${count.toLocaleString("en")} ${STATES[state].toLowerCase()}`).join(" · ");
  }

  // A decision about what is on screen: the revision that it shows, and an ID for this click.
  function reviewOf(page, changes) {
    return { action_id: crypto.randomUUID(), revision: page.revision, changes };
  }

  // The words in the document, with what is around them: a link that shows them below, in under. job: its number.
  function placeButton(call, job, evidence, under) {
    let shown = null;
    const open = button(evidence.page ? `p. ${evidence.page}` : "place", "text-button page-link", async () => {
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
        const found = await call("jobEvidence", job, evidence.id);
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

  // The sentences of a document that a job wrote, each with its passages; and those that were left out, with why.
  function createStatements({ call, onOpenDocument, job }) {
    const box = create("div", "written-statements");
    let shown = null;

    function draw(each) {
      const under = create("div", "");
      const sources = new Map();
      for (const evidence of each.evidence) {
        sources.set(evidence.asset, [...(sources.get(evidence.asset) ?? []), evidence]);
      }
      return create("div", `written-statement ${each.verdict}`,
        create("p", "", each.text),
        ...(each.verdict === "supported" ? [] : [create("p", "model-detail", `Left out: ${
          each.verdict === "contradicted" ? "the documents say otherwise" : "the documents don't say all of it"}.${each.reason ? ` ${each.reason}` : ""}`)]),
        create("p", "model-detail", ...[...sources.values()].flatMap((places, place) => [
          ...(place ? [" · "] : []), button(places[0].title, "text-button", () => onOpenDocument(places[0].asset)), " ",
          ...places.map((one) => placeButton(call, job, one, under))])),
        under);
    }

    return {
      element: box,
      // operation: what the job wrote last. The same is not asked for again.
      async show(operation) {
        if (shown === operation) {
          return;
        }
        shown = operation;
        try {
          const { statements } = await call("jobWritten", job);
          box.replaceChildren(...statements.flatMap((each, place) => [
            ...(each.heading !== statements[place - 1]?.heading ? [create("h5", "", each.heading)] : []), draw(each)]));
        } catch (error) {
          shown = null;
          box.replaceChildren(create("p", "form-error", error.message));
        }
      },
    };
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

    const placeOf = (evidence, under) => placeButton(call, job.number, evidence, under);

    function drawChange(change, document_) {
      const name = fieldName(change.field);
      const part = describedPart(change.field);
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
            item.append(...evidence.map((one) => placeOf(one, item)));
            return item;
          }), ...(more > 0 ? [`and ${more.toLocaleString("en")} more`] : []));
          places.replaceChildren();
          return;
        }
        after.textContent = each.state === "none_found" ? "–" : resultValue(each.field, each.after, each.after_count);
        if (part && part[1] !== "table") {
          return; // The picture itself is next to it.
        }
        places.replaceChildren(...each.found.flatMap(({ evidence }) => evidence).filter(({ id }) => !seen.has(id) && seen.add(id))
          .map((evidence) => placeOf(evidence, under)));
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
        create("div", "result-field", ...(reviewable ? [mark, " "] : []), name, ...(part && part[1] !== "table" && document_.available ? [thumbnail(document_, Number(part[2]))] : [])),
        create("div", "", ...(before ? [before] : []), after, ...(change.reason ? [create("p", "model-detail", change.reason)] : []), under),
        create("div", "result-side", create("span", "model-detail", change.state === "saved" && change.before !== null ? "Replaced" : part && change.state === "none_found" ? NOTHING[part[1]] ?? "Not described"
          : part && change.state === "unsavable" ? "Not saved" : STATES[change.state]), places, ...(all ? [all] : []),
          ...(change.state === "kept" && ended ? [button("Use this instead", "text-button", () => decide("accept", [change.id]))] : []),
          ...change.actions.filter((action) => ACTIONS[action] && ended).map((action) =>
            button(ACTIONS[action], "text-button", () => decide(action, [change.id])))));
    }

    // The picture that a description is about, small, from the version that was read.
    function thumbnail(document_, number) {
      const image = Object.assign(create("img", "result-picture"), { alt: `Picture ${number}` });
      call("picture", document_.asset, number).then(({ image: data }) => {
        image.src = data;
      }).catch(() => image.remove());
      return image;
    }

    // What a job left out of a document, and the version that it saved.
    function describedNotes({ notes, asset, available }) {
      const left = leftOut(notes);
      const described = notes.described_before?.length ?? 0;
      const classified = notes.classified_before?.length ?? 0;
      const measured = notes.measured_before?.length ?? 0;
      return [
        ...(notes.saved_version ? [create("p", "model-detail", "Saved in ",
          available ? button(`version ${notes.saved_version}`, "text-button", () => onOpenDocument(asset.replace(/_v\d+$/, `_v${notes.saved_version}`), { exact: true }))
            : `version ${notes.saved_version}`, " of the document.")] : []),
        ...(left ? [create("p", "model-detail", left)] : []),
        ...(described ? [create("p", "model-detail", `${described.toLocaleString("en")} had a description already, which stays.`)] : []),
        ...(classified ? [create("p", "model-detail", `${classified.toLocaleString("en")} had a class already, which stays.`)] : []),
        ...(measured ? [create("p", "model-detail", `${measured.toLocaleString("en")} had data already, which stay.`)] : []),
      ];
    }

    // The headings of a document: the contents as they were, and next to them as they are with the changes of the job.
    function drawHeadings(each) {
      const box = create("div", "", create("p", "model-detail", "Loading…"));
      const ended = job.state !== "running";
      const indented = (text, level) => {
        const cell = create("div", "level-line", create("span", "level-number", String(level)), text);
        cell.style.paddingLeft = `${(level - 1) * 1.1}rem`;
        return cell;
      };
      call("jobHeadings", job.number, each.ordinal).then(({ headings }) => {
        const rows = levelRows(headings);
        const changed = rows.filter((row) => row.changed);
        const undoable = changed.filter(({ change }) => change.actions.includes("undo"));
        const body = create("tbody", "", ...rows.map((row) => {
          const { change } = row;
          const cells = [create("td", "level-mark"), create("td", "", indented(row.text, row.level)), create("td", "", indented(row.text, row.after)),
            create("td", "fold-number", String(row.page)), create("td", "level-side")];
          if (change) {
            if (change.state === "pending" && ended) {
              const mark = document.createElement("input");
              mark.type = "checkbox";
              mark.dataset.change = change.id;
              mark.checked = chosen.has(change.id);
              mark.setAttribute("aria-label", row.text);
              mark.addEventListener("change", () => {
                chosen[mark.checked ? "add" : "delete"](change.id);
                drawActions();
              });
              cells[0].append(mark);
            }
            cells[4].append(create("span", "model-detail", STATES[change.state]),
              ...change.actions.filter((action) => ACTIONS[action] && ended).map((action) => button(ACTIONS[action], "text-button", () => decide(action, [change.id]))),
              ...(change.reason ? [create("p", "model-detail", change.reason)] : []));
          }
          return create("tr", change ? `changed ${change.state}` : "", ...cells);
        }));
        const only = document.createElement("input");
        only.type = "checkbox";
        const table = create("table", "level-rows", create("thead", "", create("tr", "",
          ...["", "Before", "After", "Page", ""].map((name) => create("th", "", name)))), body);
        only.addEventListener("change", () => table.classList.toggle("only-changed", only.checked));
        box.replaceChildren(create("div", "level-head", create("span", "", `${changed.length.toLocaleString("en")} of ${rows.length.toLocaleString("en")} headings get another level`),
          create("label", "", only, " Only these"),
          ...(undoable.length > 1 && ended ? [button("Undo all", "text-button", () => decide("undo", undoable.map(({ change }) => change.id)))] : [])),
          create("div", "table-scroller", table));
        drawActions();
      }).catch((error) => box.replaceChildren(create("p", "model-detail", error.message)));
      return box;
    }

    // What a document says, for a summary.
    function drawNote(change) {
      const under = create("div", "");
      return create("div", "result-note", create("p", "", change.after ?? "", " ",
        ...change.found.flatMap(({ evidence }) => evidence).map((one) => placeOf(one, under))), under);
    }

    // Leaves a label or a row out of the table of the job, or takes it in again. The table gets a new version.
    function leaveOut(change) {
      const action = change.state === "found" ? ["reject", "Leave out"] : change.state === "rejected" ? ["reopen", "Take in again"] : null;
      return action && job.state !== "running" ? button(action[1], "text-button", () => decide(action[0], [change.id])) : "";
    }

    function drawLabels(change) {
      const under = create("div", "");
      const given = change.found.map(({ value, evidence }) => create("p", "", create("strong", "result-label", value.label), ` ${value.why ?? ""} `,
        ...evidence.map((one) => placeOf(one, under))));
      return create("div", `result-labels ${change.state}`, ...(given.length ? given : [create("p", "", create("strong", "result-label unclear", "unclear"))]),
        ...(change.reason ? [create("p", "model-detail", change.reason)] : []), under, leaveOut(change));
    }

    // Rows as a table, in the columns that were asked for. add: puts more rows below them.
    function drawRows(changes) {
      const asked = job.overview?.options?.columns ?? [];
      const names = asked.length ? asked.map(({ name }) => name) : [...new Set(changes.flatMap((change) => [...cellsOf(change).keys()]))];
      const unit = (name) => asked.find((column) => column.name === name)?.unit;
      const table = create("table", "result-rows", create("thead", "", create("tr", "",
        ...names.map((name) => create("th", "", unit(name) ? `${name} (${unit(name)})` : name)), create("th", "", ""))));
      const body = create("tbody", "");
      const add = (change) => {
        const cells = cellsOf(change);
        const place = create("td", "");
        place.colSpan = names.length + 1;
        const below = create("tr", "result-row-place", place);
        below.hidden = true;
        body.append(create("tr", change.state, ...names.map((name) => {
          const cell = cells.get(name);
          const node = create("td", "", ...(cell ? [cell.text, " ", ...cell.evidence.map((one) => {
            const link = placeOf(one, place);
            link.addEventListener("click", () => {
              below.hidden = false;
            });
            return link;
          })] : ["–"]));
          if (cell?.note) {
            node.append(create("p", "model-detail", cell.note));
          }
          return node;
        }), create("td", "", ...(change.reason ? [create("p", "model-detail", change.reason)] : []), leaveOut(change))), below);
      };
      changes.forEach(add);
      table.append(body);
      return { element: create("div", "table-scroller", table), add };
    }

    // The results of a document, and the rest of a long one a page at a time.
    function drawResults(each) {
      const box = create("div", "");
      let rows = null;
      const add = (changes) => {
        const found = changes.filter(({ field }) => field.startsWith("row:"));
        box.append(...changes.filter((change) => !found.includes(change) && !change.field.startsWith("heading:")).map((change) => (change.field === "labels" ? drawLabels(change)
          : change.field.startsWith("note:") ? drawNote(change)
            : ["rows", "notes", "headings"].includes(change.field) ? create("p", "model-detail", change.reason ?? "Nothing was found.") : drawChange(change, each))));
        if (rows) {
          found.forEach(rows.add);
        } else if (found.length) {
          rows = drawRows(found);
          box.append(rows.element);
        }
      };
      add(each.changes);
      // All headings are in the contents above.
      if (!each.next || each.changes.some(({ field }) => field.startsWith("heading:"))) {
        return [box];
      }
      let { next, more } = each;
      const words = () => `Show ${Math.min(more, each.changes.length).toLocaleString("en")} of ${more.toLocaleString("en")} more`;
      const further = button(words(), "text-button", async () => {
        const current = latest;
        further.disabled = true;
        try {
          const [rest] = (await call("jobResults", job.number, state, next, ordinal)).documents;
          if (current !== latest) {
            return;
          }
          add(rest.changes);
          ({ next, more } = rest);
          further.textContent = words();
          further.hidden = !next;
          drawActions();
        } catch (error) {
          if (current === latest) {
            // Such as after a decision about it in another window: it is shown from its start.
            await load();
            say(error.message);
          }
        } finally {
          further.disabled = false;
        }
      });
      return [box, further];
    }

    function drawChanges(each) {
      const rows = each.changes.some(({ field }) => field.startsWith("row:"));
      const levels = each.changes.some(({ field }) => field.startsWith("heading:"));
      return [
        ...(levels ? [drawHeadings(each)] : []),
        ...drawResults(each),
        ...describedNotes(each),
        ...(each.notes.left_out && rows ? [create("p", "model-detail",
          `${each.notes.left_out.toLocaleString("en")} more could not be checked against the document, and ${each.notes.left_out === 1 ? "is" : "are"} left out.`)] : []),
        ...(each.notes.newer_version ? [create("p", "model-detail", `The document has version ${each.notes.newer_version} now. This was read in version ${each.version}.`)] : []),
      ];
    }

    function drawDocument(each) {
      const missing = [...(each.notes.not_verified ?? []).map((field) => `${fieldName(field)} (not in these words)`),
        ...(each.notes.not_found ?? []).map(fieldName)];
      return create("article", "result-document",
        ...(ordinal ? [] : [create("h5", "", button(each.title, "text-button", () => onOpenDocument(each.asset)),
          create("span", "model-detail", ` version ${each.version}${each.available ? "" : " · in the trash"}`))]),
        ...drawChanges(each),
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

  return { createAnalysisResults, createStatements, resultValue, resultsLine, reviewOf, keptLine, cellsOf, leftOut, levelRows };
})();

if (typeof module !== "undefined") {
  module.exports = { createAnalysisResults, createStatements, resultValue, resultsLine, reviewOf, keptLine, cellsOf, leftOut, levelRows };
}
