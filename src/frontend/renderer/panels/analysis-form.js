// The form in Jobs that prepares an analysis job: what to do, for which documents, and the choices of the operation.
// It asks for the same as a model does with prepare_analysis_job, and makes a job that waits for Start.
const { createAnalysisForm, analysisRequest } = (() => {
  const LIBRARY = "library";
  const DOCUMENTS = "documents";
  const RESULTS = "results";

  function create(tag, className, ...content) {
    const node = document.createElement(tag);
    node.className = className;
    node.append(...content);
    return node;
  }

  // The request of the form: { operation, scope, options, dry_run }. scope: a collection's ID, "documents", "library" or
  // "results", for what an earlier job found. documents: what the user names, documents or that job. parts: the kind of
  // element that the operation can choose, such as picture; numbers: which of them, in one document, or empty for all.
  function analysisRequest({ operation, scope, documents = "", options = {}, dryRun = false, parts = null, numbers = "" }) {
    const named = documents.split(/[\s,]+/).filter(Boolean);
    if (scope === DOCUMENTS && !named.length) {
      throw new Error("Give the documents, such as 3f0c1a2b_v1.");
    }
    const number = Number(documents.trim().replace(/^#/, ""));
    if (scope === RESULTS && !(Number.isInteger(number) && number > 0)) {
      throw new Error("Give the number of the job, such as #12.");
    }
    if (!scope) {
      throw new Error("Choose a collection, or documents.");
    }
    const chosen = parts && scope === DOCUMENTS ? numbers.split(/[\s,]+/).filter(Boolean).map(Number) : [];
    if (chosen.some((each) => !Number.isInteger(each) || each < 1)) {
      throw new Error(`Give the numbers of the ${parts}s, such as 1, 4.`);
    }
    if (chosen.length && named.length !== 1) {
      throw new Error(`Numbers of ${parts}s belong to one document: name one.`);
    }
    return {
      operation, ...(chosen.length ? { parts: { kind: parts, numbers: [...new Set(chosen)] } } : {}),
      scope: scope === LIBRARY ? { library: true } : scope === DOCUMENTS ? { documents: named }
        : scope === RESULTS ? { results: { job: number } } : { collection_id: scope },
      options, ...(dryRun ? { dry_run: true } : {}),
    };
  }

  function createAnalysisForm({ element, call, onPrepared }) {
    const open = element.querySelector(".new-analysis");
    const form = element.querySelector(".analysis-form");
    let operations = [];
    // One use of the form: sending it twice makes one job.
    let requestId = null;

    function labelled(text, input) {
      return create("label", "", `${text} `, input);
    }

    function choice(name, choices) {
      const select = document.createElement("select");
      select.name = name;
      select.append(...choices.map(([value, text]) => new Option(text, value)));
      return select;
    }

    // Lists that are written one on each line. The backend reads the lines (analysis_operations.py).
    const LINES = {
      labels: ["model: Introduces a new model\nbenchmark: Introduces a dataset or a metric", "One label on each line, with what it means"],
      columns: ["Model*: The name of the model\nDataset: What it was measured on\nScore, number (%): As printed",
        "One column on each line: its name, then number, whole number or yes/no if it isn't text, a unit in brackets, and what belongs in it. "
        + "A * is for a value that every row needs"],
    };

    function optionInput(option) {
      if (LINES[option.kind]) {
        const [example, help] = LINES[option.kind];
        const lines = document.createElement("textarea");
        lines.name = `option-${option.name}`;
        lines.rows = 5;
        lines.placeholder = example;
        return create("div", "analysis-lines", labelled(option.title, lines), create("p", "model-detail", `${help}.`));
      }
      const input = option.kind === "choice" ? choice(option.name, option.choices.map((each, place) => [each, option.labels[place] ?? each]))
        : document.createElement("input");
      input.name = `option-${option.name}`;
      if (option.kind === "flag") {
        input.type = "checkbox";
        input.checked = Boolean(option.default);
      } else {
        input.value = option.default ?? "";
        if (option.kind === "names") {
          input.title = `all, none, or some of these: ${option.choices.join(", ")}`;
        }
        if (option.kind === "words") {
          input.placeholder = "Separate them with commas";
        }
      }
      return labelled(option.title, input);
    }

    async function collections() {
      const found = [];
      let cursor = null;
      do {
        const page = await call("collections", cursor);
        found.push(...page.collections);
        cursor = page.has_more ? page.next_cursor : null;
      } while (cursor);
      return found;
    }

    async function show() {
      const chosen = () => operations.find(({ name }) => name === what.value);
      const what = choice("operation", operations.map(({ name, title }) => [name, title]));
      const about = create("p", "model-detail");
      const scopeBox = create("div", "");
      const optionBox = create("div", "analysis-options");
      const dry = document.createElement("input");
      dry.type = "checkbox";
      const problem = create("p", "form-error");
      const prepare = create("button", "", "Show the overview");
      prepare.type = "submit";
      const cancel = create("button", "secondary", "Cancel");
      cancel.type = "button";
      cancel.addEventListener("click", close);
      const known = await collections();

      function draw() {
        const operation = chosen();
        about.textContent = `${operation.about}. ${operation.writes}`;
        const scope = choice("scope", [
          ...(operation.scopes.includes("collection_id") ? known.map(({ id, name, documents }) =>
            [id, `“${name}”, ${documents.toLocaleString("en")} ${documents === 1 ? "document" : "documents"}`]) : []),
          ...(operation.scopes.includes(DOCUMENTS) ? [[DOCUMENTS, "Documents that I name"]] : []),
          ...(operation.scopes.includes(LIBRARY) ? [[LIBRARY, "The whole library"]] : []),
          ...(operation.scopes.includes(RESULTS) ? [[RESULTS, "What an earlier job found"]] : []),
        ]);
        const documents = document.createElement("input");
        documents.name = "documents";
        const which = create("span", "", "IDs");
        const named = create("label", "", which, " ", documents);
        const numbers = document.createElement("input");
        numbers.name = "numbers";
        numbers.placeholder = "all, or numbers such as 1, 4";
        const partsBox = labelled(operation.parts === "table" ? "Tables" : "Pictures", numbers);
        const toggle = () => {
          partsBox.hidden = !operation.parts || scope.value !== DOCUMENTS;
          named.hidden = ![DOCUMENTS, RESULTS].includes(scope.value);
          which.textContent = scope.value === RESULTS ? "Number of the job" : "IDs";
          documents.placeholder = scope.value === RESULTS ? "#12" : "3f0c1a2b_v1, 9ab4c2d1";
        };
        scope.addEventListener("change", toggle);
        toggle();
        scopeBox.replaceChildren(labelled("For", scope), named, partsBox);
        optionBox.replaceChildren(...operation.options.map(optionInput));
      }

      what.addEventListener("change", draw);
      draw();
      form.replaceChildren(create("h3", "", "Analyse documents"), labelled("Do", what), about, scopeBox, optionBox,
        labelled("Only the overview, without Start", dry), problem, create("div", "form-actions", cancel, prepare));
      requestId = crypto.randomUUID();
      form.onsubmit = async (event) => {
        event.preventDefault();
        prepare.disabled = true;
        problem.textContent = "";
        try {
          const operation = chosen();
          const options = Object.fromEntries(operation.options.map((option) => {
            const input = form.elements[`option-${option.name}`];
            return [option.name, option.kind === "flag" ? input.checked : input.value || null];
          }));
          const { job } = await call("prepareAnalysis", {
            request_id: requestId,
            request: analysisRequest({ operation: operation.name, scope: form.elements.scope.value,
              documents: form.elements.documents.value, options, dryRun: dry.checked, parts: operation.parts, numbers: form.elements.numbers.value }),
          });
          close();
          onPrepared(job);
        } catch (error) {
          problem.textContent = error.message;
          prepare.disabled = false;
        }
      };
      form.hidden = false;
      what.focus();
    }

    function close() {
      form.hidden = true;
      open.hidden = !operations.length;
    }

    open.addEventListener("click", () => {
      open.hidden = true;
      show().catch((error) => {
        close();
        form.replaceChildren(create("p", "form-error", error.message));
        form.hidden = false;
      });
    });

    return {
      // Asks what this version can do. Without anything, there is no form.
      async load() {
        ({ operations } = await call("analysisOperations"));
        if (form.hidden) {
          open.hidden = !operations.length;
        }
        return operations;
      },
    };
  }

  return { createAnalysisForm, analysisRequest };
})();

if (typeof module !== "undefined") {
  module.exports = { analysisRequest };
}
