// The Settings view: how much the jobs do at the same time, and what they do now.
const { createSettingsPanel, activityLines, settingValue } = (() => {
  const POLL_MS = 2000;

  // What runs now, one line each: "Model tasks: 12 of 16", then why something waits.
  function activityLines(activity) {
    const { agents, threads, conversions, servers, waiting } = activity;
    return [
      `Model tasks: ${agents.active} of ${agents.limit}${agents.active > agents.limit ? ", fewer as they finish" : ""}`,
      `Threads: ${threads.active} of ${threads.limit}${threads.active > threads.limit ? ", fewer as they finish" : ""}`,
      ...(conversions ? [`Conversions: ${conversions}`] : []),
      ...servers.map(({ name, active, limit }) => `${name}: ${active} of ${limit} at the same time`),
      ...waiting.map(({ job, reason }) => `Job #${job} has work that waits. ${reason}`),
    ];
  }

  // The number in a field, or null for the default when it is empty. The backend checks it.
  function settingValue(text) {
    const typed = text.trim();
    return typed ? Number(typed) : null;
  }

  function createSettingsPanel({ element, call }) {
    const form = element.querySelector("form");
    const message = element.querySelector(".page-message");
    const file = element.querySelector(".page-file");
    const now = element.querySelector(".settings-now");
    const error = form.querySelector(".form-error");
    const submit = form.querySelector("[type=submit]");
    const names = ["threads", "agents"];
    let timer = null;
    let latest = 0;

    const visible = () => !element.classList.contains("hidden-view");

    function draw(data, fill) {
      for (const name of names) {
        const input = form.elements[name];
        [input.min, input.max] = data.ranges[name];
        input.placeholder = `${data.default[name]} (default)`;
        if (fill) {
          input.value = data.settings[name];
        }
      }
      message.textContent = data.problem ? `${data.problem} Until that is corrected, the jobs keep the values below.` : "";
      now.replaceChildren(...activityLines(data.activity).map((line) => {
        const node = document.createElement("p");
        node.className = "model-detail";
        node.textContent = line;
        return node;
      }));
      file.textContent = `Changes are saved in ${data.file}`;
    }

    // Reads what runs now, again and again while the view is open. It never changes what is being typed.
    async function refresh(fill = false) {
      clearTimeout(timer);
      const current = ++latest;
      try {
        const data = await call("settings");
        if (current === latest) {
          draw(data, fill);
        }
      } catch (problem) {
        if (current === latest) {
          message.textContent = problem.message;
        }
      } finally {
        if (current === latest && visible()) {
          timer = setTimeout(refresh, POLL_MS);
        }
      }
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      submit.disabled = true;
      error.textContent = "";
      try {
        const data = await call("saveSettings", Object.fromEntries(
          names.map((name) => [name, settingValue(form.elements[name].value)])));
        latest += 1;
        draw(data, true);
      } catch (problem) {
        error.textContent = problem.message;
      } finally {
        submit.disabled = false;
        refresh();
      }
    });

    return { load: () => refresh(true), screen: () => ({ mode: "list", status: "ready" }) };
  }

  return { createSettingsPanel, activityLines, settingValue };
})();

if (typeof module !== "undefined") {
  module.exports = { activityLines, settingValue };
}
