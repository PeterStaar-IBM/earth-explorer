// The Agents view: who answers in this session, and the instructions, model and tools of each agent.
const { createAgentPanel, agentLabel, choiceState, editedSettings, findAgent, toolState } = (() => {
  // The agent that a name or a number means: its number in the list, its ID or title, or else a part of one that
  // only it has. Returns { agent } or { problem }.
  function findAgent(agents, wanted) {
    const text = wanted.trim().toLowerCase();
    if (/^\d+$/.test(text)) {
      const agent = agents[Number(text) - 1];
      return agent ? { agent } : { problem: `There is no agent ${text}. Choose one from the list.` };
    }
    const names = ({ id, title }) => [id.toLowerCase(), title.toLowerCase()];
    const exact = agents.filter((agent) => names(agent).includes(text));
    const found = exact.length ? exact : agents.filter((agent) => names(agent).some((name) => name.includes(text)));
    return found.length === 1 ? { agent: found[0] }
      : { problem: `${found.length ? "Several agents match" : "No agent matches"} '${wanted}'. Choose one from the list.` };
  }

  // The model that an agent answers with, for the line below the session: its own, or the one of the chat.
  function agentLabel(agent, chatModel) {
    const own = agent?.settings.model;
    return own && own !== "chat" ? own : chatModel;
  }

  // What the form changes: only settings that differ from what the agent has now. One that is the same as what is
  // built in is null, so that a later version of the app can improve it.
  function editedSettings(values, { settings, built_in: builtIn }) {
    const same = (one, other) => JSON.stringify(one) === JSON.stringify(other);
    return Object.fromEntries(Object.entries(values).filter(([name, value]) => !same(value, settings[name]))
      .map(([name, value]) => [name, same(value, builtIn[name]) ? null : value]));
  }

  // The settings of agents.yaml, as the card names them.
  const CHANGES = {
    title: "name", about: "description", instructions: "instructions", model: "model", thinking: "thinking", max_steps: "steps", max_tokens: "tokens", tool_groups: "tools",
    tools: "tools", exclude_tools: "tools", grants: "saving", operations: "background jobs", may_ask: "agents to ask",
  };

  // What an agent has of a group of tools: on, some, off, or blocked when it has them and none works now. The note says
  // what is missing, and why something that it has doesn't work.
  function toolState(names, tools) {
    const all = tools.filter(({ name }) => names.includes(name));
    const mine = all.filter(({ granted }) => granted);
    if (!mine.length) {
      return { state: "off", note: "" };
    }
    const working = mine.filter(({ reason }) => !reason);
    const list = (some) => some.map(({ title }) => title).join(", ");
    const without = all.filter(({ granted }) => !granted);
    const reasons = [...new Set(mine.map(({ reason }) => reason).filter(Boolean))].map((reason) => {
      const stopped = mine.filter((tool) => tool.reason === reason);
      return stopped.length === all.length ? reason : `${list(stopped)}: ${reason}`;
    });
    return {
      state: working.length === all.length ? "on" : working.length ? "some" : "blocked",
      note: [...(without.length ? [`Without ${list(without)}.`] : []), ...reasons].join(" "),
    };
  }

  // What an agent may save, or which job it may prepare: it is chosen, and a tool that does it works. chosen: null for all.
  function choiceState({ id, tools: names }, chosen, tools) {
    if (chosen && !chosen.includes(id)) {
      return { state: "off", note: "" };
    }
    const { state, note } = toolState(names, tools);
    return state === "some" ? { state: "on", note: "" } : { state, note };
  }

  // onUse: the user chose an agent for this session. getModels: the names of the models that can chat. onChange: the
  // agents were loaded or changed.
  function createAgentPanel({ element, call, getActive, getModel, getModels, onUse, onChange }) {
    const list = element.querySelector(".card-list");
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    const details = document.createElement("div");
    details.className = "row-details";
    details.hidden = true;
    list.classList.add("document-rows");
    list.after(details);
    const add = element.querySelector("#add-agent");
    let data = { agents: [], default: "general" };
    let opened = null;
    let latest = 0;

    function create(tag, className, text) {
      const node = document.createElement(tag);
      node.className = className;
      node.textContent = text ?? "";
      return node;
    }

    function button(text, className, onClick) {
      const node = create("button", className, text);
      node.type = "button";
      node.addEventListener("click", onClick);
      return node;
    }

    const modelOf = (agent) => agentLabel(agent, getModel());
    const describedModel = (agent) => `${modelOf(agent) ?? "no model"}${agent.settings.model === "chat" ? " (of the chat)" : ""}`;
    const usable = (agent) => agent.tools.filter(({ reason }) => !reason);

    function problems(agent) {
      return !getModel() ? ["A chat model is needed before an agent can answer: type /model."] : agent.problems;
    }

    function close() {
      opened = null;
      details.hidden = true;
      details.replaceChildren();
      list.hidden = false;
      file.hidden = false;
      closeDetail(element);
    }

    function useButton(agent) {
      const active = agent.id === getActive();
      const node = button(active ? "In use" : "Use in this session", active ? "secondary" : "", () => onUse(agent));
      node.disabled = active;
      return node;
    }

    function drawRow(agent, index) {
      const active = agent.id === getActive();
      const line = [active ? "In use" : null, data.default === agent.id ? "For new sessions" : null, agent.about].filter(Boolean).join(" · ");
      const [problem] = problems(agent);
      const row = listRow({
        picture: labelPicture(String(index + 1), `model-number${active ? " active" : ""}`),
        title: agent.title, line: [rowId(agent.id), " · ", line], chips: [useButton(agent)], onOpen: () => open(agent.id),
        note: problem ? create("p", "form-error", problem) : null, className: `model-row${active ? " active" : ""}`,
      });
      row.setAttribute("aria-current", String(active));
      return row;
    }

    function open(id, editing = false) {
      const agent = data.agents.find((each) => each.id === id);
      if (!agent) {
        close();
        return;
      }
      opened = id;
      const standard = data.default === id;
      const bar = detailBar({
        title: agent.title, label: "All agents", back,
        tools: editing ? [] : [
          useButton(agent),
          ...(standard ? [] : [button("Use for new sessions", "secondary", () => change("saveDefaultAgent", id, getModel()))]),
          button("Edit", "secondary", () => open(id, true)),
          ...(agent.changed.length ? [button("Reset", "secondary", () => reset(agent))] : []),
          ...(agent.based_on ? [button("Remove", "secondary", () => remove(agent))] : []),
        ],
      });
      showDetails(bar, ...(editing ? [editor(agent)] : drawAgent(agent)));
    }

    function back() {
      close();
      draw();
      list.querySelector(".document-title")?.focus();
    }

    function showDetails(...parts) {
      details.replaceChildren(...parts);
      list.hidden = true;
      file.hidden = true;
      details.hidden = false;
      openDetail(element, back);
    }

    const titleOf = (id) => data.agents.find((agent) => agent.id === id)?.title ?? id;

    // The form of a new agent. It starts with what is built in for another one. typed: what stays when the user
    // chooses another start.
    function openNew(basedOn = "general", typed = {}, asks = []) {
      const base = data.agents.find(({ id }) => id === basedOn);
      if (!base) {
        return;
      }
      opened = null;
      const draft = { id: null, title: "", about: "", based_on: basedOn, settings: { ...base.built_in, title: "", about: "" }, built_in: { ...base.built_in, title: "", about: "" }, tools: base.tools };
      const form = editor(draft);
      for (const [name, value] of Object.entries(typed)) {
        form.elements[name].value = value;
      }
      for (const box of form.querySelectorAll('input[name="may_ask"]')) {
        box.checked = asks.includes(box.value);
      }
      form.elements.instructions.dispatchEvent(new Event("input"));
      showDetails(detailBar({ title: "Add an agent", label: "All agents", back, tools: [] }), form);
      form.elements[Object.keys(typed).length ? "based_on" : "title"].focus();
    }

    // One thing that an agent has or not. It is no checkbox, as nothing can be changed here.
    function marked({ title, state, note }) {
      const item = create("li", `agent-mark ${state}`);
      const sign = create("span", "agent-sign", { on: "✓", some: "✓", blocked: "!", off: "–" }[state]);
      sign.setAttribute("role", "img");
      sign.setAttribute("aria-label", { on: "Yes", some: "In part", blocked: "Not now", off: "No" }[state]);
      const text = create("span", "", title);
      if (note) {
        text.append(create("span", "agent-note", note));
      }
      item.append(sign, text);
      return item;
    }

    // none: what it says instead of a list in which nothing is on.
    function marks(title, items, none = "None.") {
      const box = create("fieldset", "agent-checks");
      if (items.every(({ state }) => state === "off")) {
        box.append(create("legend", "", title), create("p", "agent-none", none));
        return box;
      }
      const all = create("ul", "agent-marks");
      all.append(...items.map(marked));
      box.append(create("legend", "", title), all);
      return box;
    }

    function fact(title, value, source) {
      const box = create("div", "agent-fact");
      box.append(create("dt", "", title), create("dd", "", value), create("dd", "model-detail", source));
      return box;
    }

    // Where the questions to another agent go, when that is not where the questions to this one go.
    function elsewhere(other, agent) {
      const there = other?.server;
      return there && !there.local && there.name !== agent.server?.name ? `Questions to it go to ${there.name}.` : "";
    }

    // The card of an agent: in the order of its form, so that Edit changes what is at the same place.
    function drawAgent(agent) {
      const { settings, now } = agent;
      const card = create("div", "server-form agent-card");
      const labels = create("p", "agent-labels");
      labels.append(...[
        agent.id === getActive() && "Answers in this session", data.default === agent.id && "Answers in new sessions",
        agent.based_on && `Based on ${titleOf(agent.based_on)}`,
        agent.changed.length && `Changed: ${[...new Set(agent.changed.map((name) => CHANGES[name] ?? name))].join(", ")}`,
      ].filter(Boolean).map((text) => create("span", "agent-label", text)));
      const written = (title, value, none) => {
        const box = create("section", "agent-instructions");
        box.append(create("h4", "", title), create("p", value ? "" : "empty", value || none));
        return box;
      };
      const askers = data.agents.filter((other) => other.settings.may_ask.includes(agent.id)).map(({ title }) => title);
      const asks = marks("May ask these agents", settings.may_ask.map((id) => ({
        title: titleOf(id), state: agent.cannot_ask ? "blocked" : "on", note: agent.cannot_ask ?? elsewhere(data.agents.find((other) => other.id === id), agent),
      })), "None: it does everything itself.");
      if (askers.length) {
        asks.append(create("p", "agent-none", `May be asked by ${askers.join(", ")}.`));
      }
      const facts = create("dl", "agent-facts");
      const own = settings.model !== "chat";
      const steps = now.max_steps ?? settings.max_steps;
      const tokens = now.max_tokens ?? settings.max_tokens;
      facts.append(
        fact("Model", modelOf(agent) ?? "none", own ? "its own" : "the model of the chat"),
        fact("Thinking", settings.thinking ?? now.thinking ?? "default", settings.thinking ? "set for this agent" : "as the model is set"),
        fact("Most steps with tools", steps?.toLocaleString("en-US") ?? "default", steps && steps === settings.max_steps ? "set for this agent" : "as in models.yaml"),
        fact("Most tokens of one reply", tokens?.toLocaleString("en-US") ?? "no limit set", tokens && tokens === settings.max_tokens ? "set for this agent" : "as the model is set"),
      );
      const single = document.createElement("details");
      single.append(create("summary", "", `Single tools: ${usable(agent).length} of ${agent.tools.length}`),
        Object.assign(create("ul", "agent-marks"), { ariaLabel: "Single tools" }));
      single.lastChild.append(...agent.tools.map((tool) => marked({ title: tool.title, ...toolState([tool.name], [tool]) })));
      card.append(
        ...problems(agent).map((text) => create("p", "form-error", text)), ...(labels.childElementCount ? [labels] : []),
        written("Description", agent.about, "None."), written("Your instructions", settings.instructions, "None: it has only what is built in."), facts, asks,
        marks("Tools", data.groups.map(({ title, tools }) => ({ title, ...toolState(tools, agent.tools) }))),
        marks("Saving", data.grants.map((grant) => ({ title: grant.title, ...choiceState(grant, settings.grants, agent.tools) }))),
        marks("Background jobs it may prepare", data.operations.map((job) => ({ title: job.title, ...choiceState(job, settings.operations, agent.tools) })),
          agent.tools.some(({ name, granted }) => name === "prepare_analysis_job" && granted) ? "None." : "None: that needs the tools to analyze documents."),
        single,
      );
      return [card];
    }

    function checks(title, name, choices, chosen) {
      const box = create("fieldset", "agent-checks");
      box.append(create("legend", "", title), ...choices.map(({ id, title: text, note }) => {
        const label = create("label", "checkbox");
        const input = document.createElement("input");
        input.type = "checkbox";
        input.name = name;
        input.value = id;
        input.checked = chosen.includes(id);
        const words = create("span", "", text);
        if (note) {
          words.append(create("span", "agent-note", note));
        }
        label.append(input, words);
        return label;
      }));
      return box;
    }

    function field(text, input, help) {
      const label = create("label", "", text);
      label.append(input);
      if (help) {
        label.append(create("span", "model-detail", help));
      }
      return label;
    }

    function select(name, options, value) {
      const node = document.createElement("select");
      node.name = name;
      node.append(...options.map(([key, text]) => new Option(text, key)));
      // A choice from the file that is not there now stays visible.
      if (![...node.options].some(({ value: key }) => key === value)) {
        node.append(new Option(`${value} (not available)`, value));
      }
      node.value = value;
      return node;
    }

    // The form of an agent. A mistake keeps what was typed, and nothing typed here goes to a model before it is saved.
    function editor(agent) {
      const { settings } = agent;
      const adding = !agent.id;
      // Of the file that the user sees now.
      const { revision } = data;
      const form = create("form", "server-form agent-form");
      form.autocomplete = "off";
      const text = document.createElement("textarea");
      text.name = "instructions";
      text.rows = 6;
      text.maxLength = data.most_instructions;
      text.value = settings.instructions;
      const counter = create("span", "model-detail");
      const count = () => {
        counter.textContent = `${text.value.length.toLocaleString("en-US")} of ${data.most_instructions.toLocaleString("en-US")} characters. They come after the built-in instructions${agent.based_on ? ` of ${titleOf(agent.based_on)}` : ""}.`;
      };
      text.addEventListener("input", count);
      count();
      const instructions = field("Your instructions", text);
      instructions.append(counter);
      const steps = document.createElement("input");
      Object.assign(steps, { name: "max_steps", type: "number", min: 1, max: data.most_steps, step: 1, placeholder: "as in models.yaml", value: settings.max_steps ?? "" });
      const tokens = document.createElement("input");
      Object.assign(tokens, { name: "max_tokens", type: "number", min: 1, step: 1, placeholder: "as the model is set", value: settings.max_tokens ?? "" });
      const all = settings.tool_groups.includes("*");
      const groups = checks("Tools", "tool_groups", data.groups, all ? data.groups.map(({ id }) => id) : settings.tool_groups);
      const grants = checks("Saving", "grants", data.grants, settings.grants);
      const operations = checks("Background jobs it may prepare", "operations", data.operations, settings.operations ?? data.operations.map(({ id }) => id));
      const others = data.agents.filter(({ id }) => id !== agent.id);
      const asks = checks("May ask these agents", "may_ask", others.map((other) => ({ id: other.id, title: other.title, note: elsewhere(other, agent) })), settings.may_ask);
      const asksHelp = create("p", "model-detail agent-none", "It can give them a question while it answers, and gets their answer. They use their own tools and "
        + "model, so through them it can do more than by itself.");
      asks.append(asksHelp);
      const single = document.createElement("details");
      single.append(create("summary", "", "Single tools"), create("p", "model-detail", "For each tool: as its groups say, always, or never."),
        ...agent.tools.map(({ name, title }) => field(title, select(`tool:${name}`, [["", "as its groups"], ["tools", "always"], ["exclude_tools", "never"]],
          settings.exclude_tools.includes(name) ? "exclude_tools" : settings.tools.includes(name) ? "tools" : ""))));
      const error = create("p", "form-error");
      error.setAttribute("role", "alert");
      const preview = create("p", "model-detail");
      preview.setAttribute("role", "status");
      const save = create("button", "", adding ? "Add" : "Save");
      save.type = "submit";
      const actions = create("div", "form-actions");
      actions.append(button("Cancel", "secondary", () => (adding ? back() : open(agent.id))), button("Check", "secondary", () => send(true)), save);
      const line = (name, most, placeholder) => Object.assign(document.createElement("input"),
        { name, type: "text", maxLength: most, placeholder, value: settings[name] });
      const about = Object.assign(document.createElement("textarea"), { name: "about", rows: 3, maxLength: data.most_about, value: settings.about });
      const names = [
        field("Name", Object.assign(line("title", data.most_title, "such as Volcanoes"), { required: true })),
        field("Description", about, "What it is for, and when to use it. You see it in the list, and the agents that may ask it read it too."),
      ];
      if (adding) {
        const start = select("based_on", data.agents.filter((each) => !each.based_on).map(({ id, title }) => [id, title]), agent.based_on);
        start.addEventListener("change", () => openNew(start.value, Object.fromEntries(
          ["title", "about", "instructions", "model", "thinking", "max_steps", "max_tokens"].map((name) => [name, form.elements[name].value])),
          [...form.querySelectorAll('input[name="may_ask"]:checked')].map(({ value }) => value)));
        names.push(field("Start from", start, "It gets the built-in instructions and tools of this agent. Another choice sets the tools below again."));
      }
      form.append(
        create("p", "model-detail", adding ? "A new agent can be used in every session. Adding it doesn't change which agent a session uses."
          : `This changes ${agent.title} in all sessions, from the next question. It doesn't change which agent a session uses.`),
        ...names, instructions,
        field("Model", select("model", [["chat", "the model of the chat"], ...getModels().map((name) => [name, name])], settings.model)),
        field("Thinking", select("thinking", [["", "as the model is set"], ...data.thinking.map((level) => [level, level])], settings.thinking ?? "")),
        field("Most steps with tools", steps), field("Most tokens of one reply", tokens, "It can only lower what the model may write."), asks, groups, grants, operations, single, preview, error, actions,
      );

      function values() {
        const chosen = (name) => [...form.querySelectorAll(`input[name="${name}"]:checked`)].map(({ value }) => value);
        // The same choices in another order are no change.
        const kept = (now, before) => ([...now].sort().join() === [...before].sort().join() ? before : now);
        const tools = (kind) => agent.tools.map(({ name }) => name).filter((name) => form.elements[`tool:${name}`].value === kind);
        const picked = chosen("tool_groups");
        const jobs = chosen("operations");
        return {
          title: form.elements.title.value.trim(), about: form.elements.about.value.trim(),
          instructions: text.value.trim(), model: form.elements.model.value, thinking: form.elements.thinking.value || null,
          max_steps: steps.value ? Number(steps.value) : null, max_tokens: tokens.value ? Number(tokens.value) : null,
          // All of them stays "all", also of those that a later version adds.
          tool_groups: all && picked.length === data.groups.length ? settings.tool_groups : kept(picked, settings.tool_groups),
          tools: kept(tools("tools"), settings.tools), exclude_tools: kept(tools("exclude_tools"), settings.exclude_tools),
          grants: kept(chosen("grants"), settings.grants), may_ask: kept(chosen("may_ask"), settings.may_ask),
          operations: settings.operations === null && jobs.length === data.operations.length ? null : kept(jobs, settings.operations ?? []),
        };
      }

      async function send(check) {
        error.textContent = "";
        preview.textContent = "";
        save.disabled = true;
        try {
          const changes = editedSettings(values(), agent);
          const result = adding ? await call("addAgent", { ...changes, based_on: agent.based_on }, revision, getModel(), check)
            : await call("saveAgent", agent.id, changes, revision, getModel(), check);
          if (check) {
            preview.textContent = `${result.agent.title} would have: ${usable(result.agent).map(({ title }) => title).join(", ") || "no tools"}. `
              + `${result.agent.problems.join(" ")}`;
          } else {
            take(result);
            open(agent.id ?? result.added);
          }
        } catch (problem) {
          error.textContent = problem.message;
        } finally {
          save.disabled = false;
        }
      }

      form.addEventListener("submit", (event) => {
        event.preventDefault();
        send(false);
      });
      return form;
    }

    function reset(agent) {
      const line = create("p", "model-detail", `Reset ${agent.title} to what is built in? Your instructions and choices for it are lost. `);
      line.append(button("Reset", "text-button", () => change("saveAgent", agent.id, null, data.revision, getModel(), false)), " · ",
        button("Keep", "text-button", () => line.remove()));
      details.querySelector(".detail-bar").after(line);
    }

    function remove(agent) {
      const line = create("p", "model-detail", `Remove ${agent.title}? Its instructions and choices are lost. Sessions that use it stay, and need another agent for their next question. `);
      line.append(button("Remove", "text-button", () => change("removeAgent", agent.id, data.revision, getModel())), " · ",
        button("Keep", "text-button", () => line.remove()));
      details.querySelector(".detail-bar").after(line);
    }

    add.addEventListener("click", () => openNew());

    function draw() {
      list.replaceChildren(...data.agents.map(drawRow));
      file.textContent = `Changes are saved in ${data.file}`;
    }

    function take(result) {
      data = result;
      latest += 1;
      draw();
      onChange(data);
    }

    async function change(method, ...args) {
      try {
        take(await call(method, ...args));
        message.textContent = "";
        if (opened) {
          open(opened);
        }
      } catch (error) {
        message.textContent = error.message;
      }
    }

    // Loads the agents, without changing what is open: also for the line below the session, and before a choice.
    async function refresh() {
      const current = ++latest;
      const result = await call("agents", getModel());
      if (current === latest) {
        data = result;
        draw();
        onChange(data);
      }
    }

    return {
      async load() {
        close();
        try {
          await refresh();
          message.textContent = "";
        } catch (error) {
          message.textContent = error.message;
        }
      },
      refresh,
      // Another agent or model was chosen: the marks change, and an open form stays as it is.
      redraw() {
        draw();
        if (opened && !details.querySelector("form")) {
          open(opened);
        }
      },
      agents: () => data.agents,
      standard: () => data.default,
      // For the chat: the agent whose page is open by its ID, never what is typed in its form.
      screen: () => settingsScreen(opened),
    };
  }

  return { createAgentPanel, agentLabel, choiceState, editedSettings, findAgent, toolState };
})();

if (typeof module !== "undefined") {
  module.exports = { agentLabel, choiceState, editedSettings, findAgent, toolState };
}
