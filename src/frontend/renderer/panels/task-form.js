// The form in Jobs for what an agent does by itself (agent_tasks.py), such as a comparison of regions.
// It asks for the same as a model does with prepare_agent_task, and makes a job that waits for Start.
const { createTaskForm, taskRequest, agentsFor } = (() => {
  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  // The agents that can do a task with these choices, the default first. The backend checks it again.
  function agentsFor(task, { table, noLookups }) {
    return task.agents.filter((each) => !each.problem && !(each.needs_table && !table) && !(noLookups && each.looks_up.length));
  }

  // The request of the form. regions: one on each line, as a region can have a comma in its name.
  function taskRequest(task, { subject = "", regions = "", table = "", title = "", noLookups = false, agent = "", dryRun = false }) {
    const [fewest, most] = task.regions;
    const named = regions.split("\n").map((each) => each.trim()).filter(Boolean);
    if (!subject.trim()) {
      throw new Error("Say what to compare, such as geothermal power plants.");
    }
    if (named.length < fewest || named.length > most) {
      throw new Error(`Give ${fewest} to ${most} regions, one on each line.`);
    }
    // A choice that was made before the table was taken out is no choice any more.
    const able = agentsFor(task, { table: table.trim(), noLookups });
    return {
      task: task.name, subject: subject.trim(), regions: named, ...(table.trim() ? { table: table.trim() } : {}), ...(title.trim() ? { title: title.trim() } : {}),
      ...(noLookups ? { no_lookups: true } : {}), ...(able.length > 1 && able.some(({ id }) => id === agent) ? { agent } : {}), ...(dryRun ? { dry_run: true } : {}),
    };
  }

  function createTaskForm({ element, call, onPrepared }) {
    const open = element.querySelector(".new-task");
    const form = element.querySelector(".task-form");
    let tasks = [];

    const labelled = (text, input) => create("label", "", `${text} `, input);

    function input(name, placeholder = "", tag = "input") {
      const made = document.createElement(tag);
      made.name = name;
      made.placeholder = placeholder;
      return made;
    }

    function check(name) {
      const made = input(name);
      made.type = "checkbox";
      return made;
    }

    async function show() {
      // What is on can be different since the view was opened.
      await load();
      const [task] = tasks;
      // One use of the form: sending it twice makes one job.
      const requestId = crypto.randomUUID();
      const fields = {
        subject: input("subject", "geothermal power plants"), regions: input("regions", "Iceland\nTuscany, Italy", "textarea"),
        table: input("table", "none, or 3f0c1a2b_v1"), title: input("title"), noLookups: check("no_lookups"), dryRun: check("dry_run"),
      };
      fields.regions.rows = 3;
      const who = document.createElement("select");
      who.name = "agent";
      const choice = labelled("Done by", who);
      const about = create("p", "model-detail");
      const problem = create("p", "form-error");
      const prepare = create("button", "", "Show the overview");
      prepare.type = "submit";
      const cancel = create("button", "secondary", "Cancel");
      cancel.type = "button";
      cancel.addEventListener("click", close);

      const values = () => ({ ...Object.fromEntries(Object.entries(fields).map(([name, field]) => [name, field.type === "checkbox" ? field.checked : field.value])), agent: who.value });

      // Who can do it follows from the table and from what may be looked up. With one agent there is nothing to choose.
      function draw() {
        const { table, noLookups, agent } = values();
        const able = agentsFor(task, { table: table.trim(), noLookups });
        who.replaceChildren(...able.map(({ id, title }, place) => new Option(place ? title : `${title} (default)`, id)));
        who.value = able.some(({ id }) => id === agent) ? agent : able[0]?.id ?? "";
        choice.hidden = able.length < 2;
        const chosen = able.find(({ id }) => id === who.value);
        about.textContent = chosen ? `${chosen.title}: ${chosen.about}` : `No agent can do this now. ${task.agents.map(({ title, problem: reason, needs_table: needs }) =>
          `${title}: ${reason ?? (needs && !table.trim() ? "It needs a saved table." : "It looks things up elsewhere.")}`).join(" ")}`;
      }
      fields.table.addEventListener("input", draw);
      fields.noLookups.addEventListener("change", draw);
      who.addEventListener("change", draw);

      form.replaceChildren(create("h3", "", task.title), create("p", "model-detail", `${task.about}.`), labelled("Places", fields.subject),
        labelled("Regions, one on each line", fields.regions), labelled("Saved table with such places", fields.table), labelled("Look nothing up", fields.noLookups),
        choice, about, labelled("Name of the new table", fields.title), labelled("Only the overview, without Start", fields.dryRun), problem,
        create("div", "form-actions", cancel, prepare));
      draw();
      form.onsubmit = async (event) => {
        event.preventDefault();
        prepare.disabled = true;
        problem.textContent = "";
        try {
          const { job } = await call("prepareTask", { request_id: requestId, request: taskRequest(task, values()) });
          close();
          onPrepared(job);
        } catch (error) {
          problem.textContent = error.message;
          prepare.disabled = false;
        }
      };
      form.hidden = false;
      fields.subject.focus();
    }

    function close() {
      form.hidden = true;
      open.hidden = !tasks.length;
    }

    async function load() {
      ({ tasks } = await call("agentTasks"));
      if (form.hidden) {
        open.hidden = !tasks.length;
      }
    }

    open.addEventListener("click", () => {
      open.hidden = true;
      show().catch((error) => {
        close();
        form.replaceChildren(create("p", "form-error", error.message));
        form.hidden = false;
      });
    });

    return { load };
  }

  return { createTaskForm, taskRequest, agentsFor };
})();

if (typeof module !== "undefined") {
  module.exports = { taskRequest, agentsFor };
}
