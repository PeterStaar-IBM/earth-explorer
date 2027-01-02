// One session: its chat, what the model remembers, and what is on its map.
// Sessions that aren't on screen keep working, and are up to date when they are shown again.
function createConversation({
  id, title = null, started = false, call, debug, onChange, onMap, onTable, onDocument, onChart, onCollection,
  onLibraryChanged, onContinue, onJobCard, onShowJob, onNavigate, home = () => "", screen = () => null, agent = null,
}) {
  const element = document.createElement("section");
  element.className = "chat-log";
  element.setAttribute("aria-label", "Messages");
  element.setAttribute("aria-live", "polite");
  element.hidden = true;

  // Each question with its answer, as the backend made them (session-restore.js).
  let turns = [];
  let latestAnswer = 0;
  let latestSearch = 0;
  let visible = false;
  let scrolled = { atEnd: true, top: 0 };

  const conversation = {
    id, title, element, started,
    updated: Date.now(),
    // What the user is waiting for, and since when.
    status: "",
    statusSince: 0,
    answering: false,
    // Something new arrived while another session was on screen.
    unread: false,
    map: EMPTY_MAP,
    // Where the globe was when this session was last on screen. Null after the map changed.
    camera: null,
    draft: "",
    // Who answers the next question: general, documents or geo.
    agent: agent ?? GENERAL_AGENT,
    // Whether the earlier questions may go to another server, by its destination: true, or false for never.
    forward: new Map(),
    setAgent, askToForward, offer,
    // Where each earlier question was answered, or null when that is not known.
    destinations: () => turns.map(({ destination }) => destination ?? null),
    addBubble, addMessage, ask, stop, beginSearch, setStatus, changeMap, record, restore,
    show() {
      element.hidden = false;
      visible = true;
      conversation.unread = false;
      element.scrollTop = scrolled.atEnd ? element.scrollHeight : scrolled.top;
    },
    hide() {
      scrolled = { atEnd: isAtEnd(), top: element.scrollTop };
      visible = false;
      element.hidden = true;
    },
  };

  function isAtEnd() {
    return element.scrollHeight - element.scrollTop - element.clientHeight < 40;
  }

  // Adds an entry to this session's log file. Problems only show up in the diagnostics.
  // Commands that only open a panel don't start a file by themselves. Returns when the entry is saved, or not.
  function record(entry, data) {
    conversation.updated = Date.now();
    const saved = conversation.started ? call("logEntry", id, entry, data) : call("holdEntry", id, entry);
    return saved.catch((error) => debug(`Could not save to the session log: ${error.message}`, "error"));
  }

  // The choice is saved at once, also when no question follows.
  function setAgent(chosen) {
    conversation.agent = chosen;
    record({ type: "agent", agent: chosen });
    onChange(conversation);
  }

  function setStatus(text) {
    if (text !== conversation.status) {
      conversation.status = text;
      conversation.statusSince = performance.now();
    }
    onChange(conversation);
  }

  // Follows new content, unless the user scrolled up to read.
  function updateChat(change) {
    const following = visible && isAtEnd();
    change();
    if (following) {
      element.scrollTop = element.scrollHeight;
    }
  }

  // A command that only opens a view is one quiet line. Other commands show their paths short; the tooltip has
  // the whole command.
  function addBubble(text, role) {
    const bubble = document.createElement("div");
    const view = role === "user" ? openedView(text) : null;
    if (view && element.lastElementChild?.matches(".msg.quiet") && element.lastElementChild.textContent === `Opened ${view}`) {
      // The same view again, right after: one line is enough.
      return element.lastElementChild;
    }
    if (view) {
      bubble.className = "msg quiet";
      bubble.textContent = `Opened ${view}`;
      bubble.title = text;
    } else if (role === "user" && text.trim().startsWith("/")) {
      bubble.className = "msg user command";
      bubble.textContent = shortCommand(text, home());
      if (bubble.textContent !== text) {
        bubble.title = text;
      }
    } else {
      bubble.className = `msg ${role}`;
      bubble.textContent = text;
    }
    element.append(bubble);
    return bubble;
  }

  // What a tool wanted to open, while the user was elsewhere or editing: a button, which opens it once it is clicked.
  // One for the same thing that is still there is enough. It is not shown again with a saved session.
  function offer(text, action) {
    updateChat(() => {
      [...element.querySelectorAll(".offer-view")].filter(({ textContent }) => textContent === text).forEach((node) => node.remove());
      const note = document.createElement("div");
      note.className = "msg continue-answer offer-view";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "text-button";
      button.textContent = text;
      button.addEventListener("click", () => Promise.resolve(action()).catch((error) => addMessage(error.message)));
      note.append(button);
      element.append(note);
    });
  }

  // An answer stopped at the most steps with tools: a button lets it go on, with as many steps again.
  // It belongs to its own agent and question, whatever was chosen or asked since.
  function addContinue(steps, by, asked) {
    const note = document.createElement("div");
    note.className = "msg continue-answer";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "text-button";
    button.textContent = "Continue";
    button.title = `Let the model go on, with up to ${steps} more steps with tools`;
    button.addEventListener("click", () => {
      button.disabled = true;
      onContinue?.({ agent: by, text: turns.length && turns.at(-1).question !== asked ? continueText(asked) : continueText() });
    });
    note.append(button);
    element.append(note);
  }

  // Before the first question to another server: what would go along, and the choice. then asks the question.
  function askToForward({ destination, server, model, elsewhere }, then) {
    stop();
    const current = latestAnswer;
    const box = document.createElement("div");
    box.className = "msg bot forward-question";
    const several = elsewhere === 1 ? "1 earlier question of this session, its answer and what it saved" : `${elsewhere} earlier questions of this session, their answers and what they saved`;
    const text = `${model} runs at ${server} (${destination}). Should it get ${several}? They were answered elsewhere.`;
    const actions = document.createElement("p");
    box.append(text, actions);
    for (const [label, forward, done] of [["Send them along", true, "They go along."], ["Ask without them", false, "They stay where they are."]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.className = forward ? "" : "secondary";
      button.addEventListener("click", () => {
        conversation.forward.set(destination, forward);
        actions.replaceChildren(done);
        record({ type: "app", text: `${text} ${done}` });
        // A newer question took the place of this one.
        if (current === latestAnswer) {
          then();
        }
      });
      actions.append(button, " ");
    }
    element.append(box);
    element.scrollTop = element.scrollHeight;
  }

  function addMessage(text, role = "bot") {
    addBubble(text, role);
    element.scrollTop = element.scrollHeight;
    record({ type: role === "user" ? "user" : "app", text });
  }

  // A block with the model's thinking. It stays open until the user closes it.
  function addThinking() {
    const begin = performance.now();
    const block = document.createElement("details");
    block.className = "msg thinking-block";
    block.open = true;
    const heading = document.createElement("summary");
    heading.textContent = "Thinking…";
    const content = document.createElement("div");
    content.className = "thinking-text";
    block.append(heading, content);
    element.append(block);
    return {
      add(text) {
        content.append(text);
        content.scrollTop = content.scrollHeight;
      },
      finish(summary) {
        const seconds = Math.max(1, Math.round((performance.now() - begin) / 1000));
        heading.textContent = summary ?? `Thought for ${seconds} ${seconds === 1 ? "second" : "seconds"}`;
      },
    };
  }

  // A line that shows which tool the model uses, and what came out.
  function addStep({ title: name, details }) {
    const step = document.createElement("div");
    step.className = "msg tool-step";
    const heading = document.createElement("strong");
    heading.textContent = name;
    const outcome = document.createElement("div");
    outcome.className = "tool-outcome";
    outcome.textContent = "Working…";
    step.append(heading, details ? ` ${details}` : "", outcome);
    element.append(step);
    let chartBox = null;
    return {
      update(text) {
        outcome.textContent = text;
      },
      // A chart that the tool made. Clicking a bar shows its rows on the globe.
      addChart(chart) {
        step.classList.add("with-chart");
        chartBox ??= step.appendChild(document.createElement("div"));
        const view = drawChart(chartBox, chart, {
          onSelect: (selection) => onChart(conversation, chart, selection, view),
          onLarger: () => onTable(chart.asset, chart),
        });
      },
      // The output of some tools is a table. A restored step shows a proposal without its buttons. shown: the
      // model saw a picture of a document, which the step shows too.
      finish(text, ok, output, restored = false, shown = false) {
        outcome.textContent = text;
        step.classList.toggle("failed", !ok);
        if (shown && typeof output?.document_id === "string" && Number.isInteger(output.picture)) {
          step.append(drawPicture(output));
        }
        if (typeof output?.asset_id === "string") {
          const open = document.createElement("button");
          open.type = "button";
          open.textContent = "Open table";
          open.addEventListener("click", () => onTable(output.asset_id));
          step.append(open);
        } else if (typeof output?.document_id === "string" && !output.passages && !output.text) {
          // A web page that was read: it is in the library.
          const open = document.createElement("button");
          open.type = "button";
          open.textContent = "Open document";
          open.addEventListener("click", () => onDocument?.(output.document_id));
          step.append(open);
        } else if (Number.isInteger(output?.prepared_job?.job)) {
          // A job that the model prepared: its overview, with Start and Cancel. A restored step finds the job again,
          // and prepares and starts nothing.
          const card = document.createElement("div");
          step.append(card);
          onJobCard?.(conversation, card, output.prepared_job.job, restored);
        } else if (output?.job_proposal && Number.isInteger(output.job_proposal.job)) {
          step.append(drawJobProposal(output.job_proposal, restored));
        } else if (Array.isArray(output?.proposal?.members)) {
          step.append(drawMembersProposal(output.proposal, restored));
        } else if (output?.proposal && typeof output.proposal.collection === "string") {
          step.append(drawProposal(output.proposal, restored));
        }
      },
    };
  }

  // A picture of a document that the model looked at. The log keeps only its number, so it is read from the
  // library, also in a restored session. Its size keeps its place in the chat while it loads.
  function drawPicture({ document_id: reference, picture, page, caption, width, height }) {
    const figure = document.createElement("figure");
    figure.className = "tool-picture";
    const image = document.createElement("img");
    image.alt = caption || `Picture ${picture}`;
    if (width && height) {
      image.width = width;
      image.height = height;
    }
    image.title = "Open the document";
    image.addEventListener("click", () => onDocument?.(reference));
    const text = document.createElement("figcaption");
    text.textContent = `Picture ${picture}${page ? `, page ${page}` : ""}${caption ? `: ${caption}` : ""}`;
    figure.append(image, text);
    call("picture", reference, picture).then(({ image: data }) => {
      image.src = data;
    }).catch(() => {
      image.remove();
      text.textContent = `Picture ${picture} is no longer in the library.`;
    });
    return figure;
  }

  // A description of a collection that a model drafted: nothing is saved until Save is clicked.
  function drawProposal({ collection, name, description, topics }, restored) {
    const box = document.createElement("div");
    box.className = "collection-proposal";
    const text = document.createElement("p");
    text.textContent = description;
    const topicLine = document.createElement("p");
    topicLine.className = "model-detail";
    topicLine.textContent = topics.length ? `Topics: ${topics.join(", ")}` : "No topics";
    const actions = document.createElement("p");
    box.append(text, topicLine, actions);
    if (restored) {
      actions.className = "model-detail";
      actions.textContent = `A proposed description of “${name}”.`;
      return box;
    }
    const save = document.createElement("button");
    save.type = "button";
    save.textContent = `Save as the description of “${name}”`;
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "text-button";
    cancel.textContent = "Cancel";
    actions.append(save, " · ", cancel);
    cancel.addEventListener("click", () => {
      actions.replaceChildren("Not saved.");
    });
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        const saved = await call("changeCollection", { action: "describe", collection, description, topics });
        const open = document.createElement("button");
        open.type = "button";
        open.className = "text-button";
        open.textContent = "Open the collection";
        open.addEventListener("click", () => onCollection?.(saved.id));
        actions.replaceChildren(`Saved, version ${saved.description_version}. `, open);
        record({ type: "app", text: `Saved the description of “${saved.name}”, version ${saved.description_version}.` });
      } catch (error) {
        save.disabled = false;
        actions.append(` ${error.message}`);
      }
    });
    return box;
  }

  // An action on a job that a model proposed: nothing changes until the button is clicked. Start sends the revision
  // of the overview that the model read, so a job whose overview changed since then is not started.
  // look_first: the user must see the whole overview, or what Retry sends, so the button opens the job instead.
  function drawJobProposal({ job, name, action, verb, revision, detail, look_first: lookFirst }, restored) {
    const box = document.createElement("div");
    box.className = "collection-proposal";
    const label = `${verb} job #${job} “${name}”${detail ? ` (${detail})` : ""}`;
    const actions = document.createElement("p");
    box.append(actions);
    if (restored) {
      actions.className = "model-detail";
      actions.textContent = `Proposed: ${label}.`;
      return box;
    }
    if (lookFirst) {
      const look = document.createElement("button");
      look.type = "button";
      look.textContent = `Look at job #${job} “${name}”`;
      look.addEventListener("click", () => onShowJob?.(job));
      actions.append(look, ` ${verb} is there.`);
      return box;
    }
    const apply = document.createElement("button");
    apply.type = "button";
    apply.textContent = label;
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "text-button";
    cancel.textContent = "Cancel";
    actions.append(apply, " · ", cancel);
    cancel.addEventListener("click", () => {
      actions.replaceChildren("Nothing changed.");
    });
    apply.addEventListener("click", async () => {
      apply.disabled = true;
      cancel.disabled = true;
      try {
        const changed = await call("changeJob", action, job, action === "start" ? revision : undefined);
        const done = `Job #${job} is ${String(changed.state).replaceAll("_", " ")}.`;
        actions.replaceChildren(done);
        record({ type: "app", text: done });
      } catch (error) {
        apply.disabled = false;
        cancel.disabled = false;
        actions.append(` ${error.message}`);
      }
    });
    return box;
  }

  // Documents and tables that a model proposed to add to a collection, or to take out: nothing changes until the
  // button is clicked. A collection that doesn't exist yet is made first.
  function drawMembersProposal({ collection, name, create, action, members, what: counted }, restored) {
    const box = document.createElement("div");
    box.className = "collection-proposal";
    const list = document.createElement("ul");
    list.className = "model-detail proposal-members";
    for (const { title } of members.slice(0, 12)) {
      const item = document.createElement("li");
      item.textContent = title;
      list.append(item);
    }
    if (members.length > 12) {
      const item = document.createElement("li");
      item.textContent = `and ${members.length - 12} more`;
      list.append(item);
    }
    const what = counted || `${members.length} ${members.length === 1 ? "document or table" : "documents and tables"}`;
    const actions = document.createElement("p");
    box.append(list, actions);
    const verb = action === "remove" ? `Remove ${what} from “${name}”` : `Add ${what} to ${create ? "a new collection " : ""}“${name}”`;
    if (restored) {
      actions.className = "model-detail";
      actions.textContent = `Proposed: ${verb}.`;
      return box;
    }
    const apply = document.createElement("button");
    apply.type = "button";
    apply.textContent = verb;
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "text-button";
    cancel.textContent = "Cancel";
    actions.append(apply, " · ", cancel);
    cancel.addEventListener("click", () => {
      actions.replaceChildren("Nothing changed.");
    });
    apply.addEventListener("click", async () => {
      apply.disabled = true;
      cancel.disabled = true;
      try {
        let target = collection;
        if (create && !target) {
          target = (await call("changeCollection", { action: "new", name })).id;
        }
        let changed = null;
        const ids = members.map(({ id }) => id);
        // At most 500 at a time, as the backend takes them.
        for (let start = 0; start < ids.length; start += 500) {
          changed = await call("changeCollection", { action, collection: target, ids: ids.slice(start, start + 500) });
        }
        const open = document.createElement("button");
        open.type = "button";
        open.className = "text-button";
        open.textContent = "Open the collection";
        open.addEventListener("click", () => onCollection?.(changed.id));
        const done = `${action === "remove" ? "Removed" : "Added"} ${what}. “${changed.name}” now has `
          + `${changed.documents} document${changed.documents === 1 ? "" : "s"} and ${changed.tables} table${changed.tables === 1 ? "" : "s"}.`;
        actions.replaceChildren(`${done} `, open);
        record({ type: "app", text: done });
      } catch (error) {
        apply.disabled = false;
        cancel.disabled = false;
        actions.append(` ${error.message}`);
      }
    });
    return box;
  }

  // Returns a function that tells whether this search is still wanted.
  function beginSearch() {
    const search = ++latestSearch;
    return () => search === latestSearch;
  }

  // Stops what the previous message started, including a reply that is being written.
  function stop() {
    latestSearch += 1;
    latestAnswer += 1;
    if (conversation.answering) {
      conversation.answering = false;
      call("stopChat", id).catch((error) => debug(error.message, "error"));
    }
    setStatus("");
  }

  // asked: for a tool, the moves of the user when the question was asked (navigator.js). Without it, the user did it.
  function changeMap(event, asked = null) {
    conversation.map = changedMap(conversation.map, event);
    conversation.camera = null;
    onMap(conversation, event, asked);
  }

  // destination: where the question goes, from the backend, to know whether earlier ones may go along.
  async function ask(text, model, loading, { agent: by = conversation.agent, destination = null, screen: seen = screen(), moves = 0 } = {}) {
    stop();
    const current = latestAnswer;
    const question = { role: "user", content: text };
    const steps = new Map();
    let bubble = null;
    let thinking = null;
    // What the tool is doing, such as "Looking up area 2 of 5".
    let work = "";

    function showWork(text) {
      setStatus(text);
      updateChat(() => [...steps.values()].at(-1)?.update(text));
    }

    function finishThinking() {
      updateChat(() => thinking?.finish());
      thinking = null;
    }

    function finishStep(stepId, summary, ok, output, shown = false) {
      const step = steps.get(stepId);
      steps.delete(stepId);
      updateChat(() => step.finish(summary, ok, output, false, shown));
    }

    function handle(event) {
      if (event.thinking) {
        if (!thinking) {
          setStatus(`${model} is thinking…`);
        }
        updateChat(() => {
          thinking ??= addThinking();
          thinking.add(event.thinking);
        });
        return;
      }
      finishThinking();
      if (event.text) {
        if (!bubble) {
          setStatus(`${model} is writing…`);
        }
        updateChat(() => {
          bubble ??= addBubble("", "bot");
          bubble.textContent += event.text;
        });
      } else if (event.tool) {
        // Text after a tool belongs below it.
        bubble = null;
        work = event.tool.title;
        setStatus(`${work}…`);
        updateChat(() => steps.set(event.tool.id, addStep(event.tool)));
      } else if (event.status) {
        work = event.status.replace(/…$/, "");
        showWork(event.status);
      } else if (event.service) {
        const { name, waiting } = event.service;
        showWork(waiting ? `${work} · waiting for ${name}…` : `${work} · reading the response from ${name}…`);
      } else if (event.tool_result) {
        const { id: stepId, summary, ok, content, shown } = event.tool_result;
        finishStep(stepId, summary, ok, JSON.parse(content), shown);
        setStatus(`Waiting for ${model}…`);
      } else if (event.chart) {
        updateChat(() => [...steps.values()].at(-1)?.addChart(event.chart));
      } else if (event.library) {
        // The titles and metadata that the model changed are saved now: an open document shows them.
        onLibraryChanged?.();
      } else if (event.stopped) {
        updateChat(() => addContinue(event.stopped.steps, by, text));
      } else if (event.navigation) {
        const { id: request, ...destination } = event.navigation;
        const isCurrent = () => current === latestAnswer;
        onNavigate?.(conversation, destination, { asked: moves, isCurrent }).then((result) => {
          record({ type: "navigation_result", id: request, ...result });
        });
      } else if (event.place || event.markers || event.circle || event.shapes || event.clear) {
        // The main process saves this in the session log.
        changeMap(event, moves);
      }
      // Anything else is from a newer backend, and changes nothing.
    }

    conversation.answering = true;
    setStatus(loading ? `Loading ${model} into memory…` : `Waiting for ${model}…`);
    try {
      const about = { agent: by, turns, forward: conversation.forward.get(destination) === true };
      const { messages, status = "complete", turn } = await call("chat", id, model, [question], seen, (event) => {
        if (current === latestAnswer) {
          handle(event);
        }
      }, about);
      // The model does not remember an answer that broke off: the chat says so below it.
      if (current === latestAnswer && status === "complete") {
        turns = [...turns, { ...turn, question: text, messages }].slice(-MAX_TURNS);
      }
    } catch (error) {
      if (current === latestAnswer) {
        addMessage(`${model} could not finish. ${error.message}`);
      }
    } finally {
      finishThinking();
      for (const stepId of [...steps.keys()]) {
        finishStep(stepId, "Stopped", false);
      }
      if (current === latestAnswer) {
        conversation.answering = false;
        conversation.unread = !visible;
        conversation.updated = Date.now();
        setStatus("");
      }
    }
  }

  // Shows a saved session again, without asking the model or searching.
  function restore(entries) {
    turns = restoreTurns(entries);
    conversation.agent = restoreAgent(entries);
    const steps = new Map();
    // Who gave the answer that an entry is part of, and what was asked.
    let asked = "";
    const answeredBy = (index) => entries.slice(index).find(({ type }) => type === "finished")?.agent ?? GENERAL_AGENT;
    // An answer is saved in parts if something was typed meanwhile.
    let bubble = null;
    for (const [index, entry] of entries.entries()) {
      if (entry.type === "user" && !entry.text.startsWith("/")) {
        asked = entry.text;
      }
      if (entry.type === "model_request" || entry.type === "tool_call") {
        bubble = null;
      }
      if (entry.type === "user" || entry.type === "app") {
        addBubble(entry.text, entry.type === "user" ? "user" : "bot");
      } else if (entry.type === "thinking" || (entry.type === "model" && entry.thinking)) {
        const thinking = addThinking();
        thinking.add(entry.text && entry.type === "thinking" ? entry.text : entry.thinking);
        thinking.finish("Thinking");
      } else if (entry.type === "tool_call") {
        steps.set(entry.id, addStep(entry));
      } else if (entry.type === "chart") {
        steps.get(entry.id)?.addChart(entry.chart);
      } else if (entry.type === "stopped") {
        bubble = null;
        addContinue(entry.steps, answeredBy(index), asked);
      } else if (entry.type === "tool_result") {
        steps.get(entry.id)?.finish(entry.summary, entry.ok, entry.output, true, entry.shown);
      } else if (entry.type === "tool") {
        // This and "model" are from before every step was saved.
        addStep({ title: entry.title ?? entry.name, details: entry.details }).finish(entry.result, entry.ok);
      }
      if (entry.type === "answer") {
        bubble ??= addBubble("", "bot");
        bubble.textContent += entry.text;
      } else if (entry.type === "model" && entry.text) {
        addBubble(entry.text, "bot");
      }
    }
  }

  return conversation;
}

if (typeof module !== "undefined") {
  module.exports = { createConversation };
}
