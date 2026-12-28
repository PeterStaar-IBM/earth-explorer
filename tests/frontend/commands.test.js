const assert = require("node:assert/strict");
const { test } = require("node:test");
const { COMMANDS, parseInput, suggestCommands, helpText } = require("../../src/frontend/renderer/commands");

test("plain text and travel phrases search for a place", () => {
  for (const input of ["Paris", "show me Paris", "GO TO  Paris", " fly to Paris "]) {
    assert.deepEqual(parseInput(input), { name: "go", argument: "Paris", plain: input.trim() });
  }
  for (const input of ["/go Paris", "/GO  Paris"]) {
    assert.deepEqual(parseInput(input), { name: "go", argument: "Paris" });
  }
  assert.equal(parseInput("   "), null);
});

test("slash commands are never searched as places", () => {
  assert.deepEqual(parseInput("/zoom IN"), { name: "zoom", argument: "in" });
  for (const input of ["/bye", "/quit", "/exit"]) {
    assert.equal(parseInput(input).name, "bye");
  }
  assert.deepEqual(parseInput("/model"), { name: "model", argument: "" });
  for (const [input, name] of [["/models", "model"], ["/services", "services"], ["/tools", "tools"]]) {
    assert.deepEqual(parseInput(input), { name, argument: "" });
  }
  assert.deepEqual(parseInput("/model Ollama/qwen"), { name: "model", argument: "Ollama/qwen" });
  for (const input of ["/", "/nope", "/nope Paris", "/new", "/switch"]) {
    assert.match(parseInput(input).error, /Unknown command/);
  }
  for (const input of ["/go", "/zoom", "/zoom sideways", "/bye now"]) {
    assert.match(parseInput(input).error, /^Usage: /);
  }
});

test("a command can have subcommands", () => {
  // Without a subcommand, a command does its default one.
  for (const input of ["/sessions", "/session", "/SESSIONS  "]) {
    assert.deepEqual(parseInput(input), { name: "sessions", subcommand: "list", argument: "" });
  }
  assert.deepEqual(parseInput("/sessions list"), { name: "sessions", subcommand: "list", argument: "" });
  assert.deepEqual(parseInput("/sessions NEW"), { name: "sessions", subcommand: "new", argument: "" });
  assert.deepEqual(parseInput("/sessions switch"), { name: "sessions", subcommand: "switch", argument: "" });
  assert.deepEqual(parseInput("/session switch  Swiss Lakes "), { name: "sessions", subcommand: "switch", argument: "Swiss Lakes" });
  const unknown = parseInput("/sessions delete");
  assert.match(unknown.error, /^Unknown subcommand \/sessions delete\./);
  for (const usage of ["/sessions list", "/sessions new", "/sessions switch [part of its name]"]) {
    assert.ok(unknown.error.includes(usage), usage);
  }
  for (const input of ["/sessions new now", "/sessions list all"]) {
    assert.match(parseInput(input).error, /^Usage: \/sessions (new|list)$/);
  }
  // A command without subcommands still takes its whole argument.
  assert.deepEqual(parseInput("/go New York"), { name: "go", argument: "New York" });
});

test("suggestions match the command being typed", () => {
  assert.equal(suggestCommands("/").length, COMMANDS.length);
  assert.deepEqual(suggestCommands("/h").map(({ text }) => text), ["/home", "/help"]);
  assert.deepEqual(suggestCommands("/go "), []);
  assert.deepEqual(suggestCommands("Paris"), []);
  // A command with subcommands completes with a space, so that its subcommands appear.
  assert.deepEqual(suggestCommands("/sess").map(({ text, usage }) => [text, usage]),
    [["/sessions ", "/sessions [list|new|switch]"]]);
});

test("suggestions show the subcommands after the command", () => {
  for (const input of ["/sessions ", "/session ", "/sessions  "]) {
    assert.deepEqual(suggestCommands(input).map(({ text }) => text),
      ["/sessions list", "/sessions new", "/sessions switch"], input);
  }
  assert.deepEqual(suggestCommands("/sessions s").map(({ text, usage, description }) => [text, usage, description]),
    [["/sessions switch", "/sessions switch [part of its name]", "Switch to another session, or show the menu"]]);
  assert.deepEqual(suggestCommands("/sessions SW").map(({ text }) => text), ["/sessions switch"]);
  for (const input of ["/sessions x", "/sessions switch ", "/sessions switch Swiss", "/go Paris", "/nope "]) {
    assert.deepEqual(suggestCommands(input), [], input);
  }
});

test("help lists the commands with their subcommands, or one group", () => {
  const help = helpText();
  for (const { name } of COMMANDS) {
    assert.ok(help.includes(`/${name}`), name);
  }
  for (const usage of ["/sessions list", "/sessions new", "/sessions switch [part of its name]"]) {
    assert.ok(help.includes(`\n\u00a0\u00a0\u00a0\u00a0${usage}: `), usage);
  }
  assert.ok(help.includes("/help [command]"));
  for (const topic of ["sessions", "/sessions", "SESSION"]) {
    const group = helpText(topic);
    assert.match(group, /^\/sessions \[list\|new\|switch\]: /, topic);
    assert.ok(group.includes("/sessions switch [part of its name]"));
    assert.ok(!group.includes("/go"));
  }
  assert.match(helpText("zoom"), /^\/zoom in\|out: Zoom in or out$/);
  assert.match(helpText("nope"), /^Unknown command \/nope\. Type \/help to see the commands\.$/);
  assert.deepEqual(parseInput("/help sessions"), { name: "help", argument: "sessions" });
});

test("/jobs and /library have subcommands", () => {
  for (const input of ["/jobs", "/job", "/jobs list"]) {
    assert.deepEqual(parseInput(input), { name: "jobs", subcommand: "list", argument: "" });
  }
  for (const action of ["show", "start", "cancel", "stop", "resume", "retry"]) {
    assert.deepEqual(parseInput(`/jobs ${action} 12`), { name: "jobs", subcommand: action, argument: "12" });
    assert.match(parseInput(`/jobs ${action}`).error, new RegExp(`^Usage: /jobs ${action} <number or UUID>$`));
  }
  assert.deepEqual(parseInput("/jobs show #7"), { name: "jobs", subcommand: "show", argument: "#7" });
  for (const input of ["/library", "/documents", "/library list"]) {
    assert.deepEqual(parseInput(input), { name: "library", subcommand: "list", argument: "" });
  }
  assert.deepEqual(parseInput("/library jobs"), { name: "library", subcommand: "jobs", argument: "" });
  assert.deepEqual(suggestCommands("/library j").map(({ text }) => text), ["/library jobs"]);
  assert.deepEqual(suggestCommands("/jobs s").map(({ text }) => text), ["/jobs show ", "/jobs start ", "/jobs stop "]);
});


test("/library add takes quoted paths and options", () => {
  const { libraryRequest, splitWords } = require("../../src/frontend/renderer/commands.js");
  assert.deepEqual(parseInput('/library add ~/a "b c"'), { name: "library", subcommand: "add", argument: '~/a "b c"' });
  assert.match(parseInput("/library add").error, /^Usage: \/library add <files, folders or addresses>/);
  assert.deepEqual(splitWords(`~/a "Field reports/2019 survey.docx" 'x y'z`), ["~/a", "Field reports/2019 survey.docx", "x yz"]);
  assert.throws(() => splitWords('"open'), /A quote " is not closed/);
  assert.deepEqual(
    libraryRequest('~/a "b c" --only pdf,docx --skip=.md --skip image --flat --via app --again --dry-run --collection "T B"'),
    { sources: ["~/a", "b c"], only: ["pdf", "docx"], skip: [".md", "image"], flat: true, via: "app", again: true, dry_run: true, collection: "T B" },
  );
  assert.deepEqual(libraryRequest("~/a -- --odd-name.md"), { sources: ["~/a", "--odd-name.md"] });
  assert.throws(() => libraryRequest("~/a --fast"), /Unknown option --fast/);
  assert.throws(() => libraryRequest("~/a --only"), /--only needs a value/);
  assert.throws(() => libraryRequest("--flat"), /Give a file or folder/);
  // The model of Docling for PDFs and images: the backend checks the name.
  assert.deepEqual(libraryRequest("~/a --model granite-docling-v2-2b"), { sources: ["~/a"], model: "granite-docling-v2-2b" });
  assert.deepEqual(libraryRequest("~/a --model=granite_docling_v2_500m").model, "granite_docling_v2_500m");
  assert.throws(() => libraryRequest("~/a --model"), /--model needs a value, such as --model granite_docling_v2_500m/);
});

test("/collections has subcommands, and takes a quoted name first", () => {
  const { collectionRequest } = require("../../src/frontend/renderer/commands.js");
  const { collectionLine, topicList } = require("../../src/frontend/renderer/panels/collection-panel.js");
  for (const input of ["/collections", "/collection", "/collections list"]) {
    assert.deepEqual(parseInput(input), { name: "collections", subcommand: "list", argument: "" });
  }
  assert.deepEqual(parseInput("/collections list basins"), { name: "collections", subcommand: "list", argument: "basins" });
  assert.match(parseInput("/collections add").error, /^Usage: \/collections add <name> <ids>$/);
  assert.deepEqual(suggestCommands("/collections d").map(({ text }) => text), ["/collections describe ", "/collections delete "]);
  assert.deepEqual(collectionRequest("new", "Tarim Basin"), { name: "Tarim Basin", words: [] });
  assert.deepEqual(collectionRequest("add", '"Tarim Basin" 08ea0d35 3f0c1a2b_v2'), { name: "Tarim Basin", words: ["08ea0d35", "3f0c1a2b_v2"] });
  assert.deepEqual(collectionRequest("rename", "Tarim 'Tarim Basin'"), { name: "Tarim", words: ["Tarim Basin"] });
  assert.deepEqual(collectionRequest("describe", '"Tarim Basin" Papers on the basin. --topics basins,Xinjiang'),
    { name: "Tarim Basin", description: "Papers on the basin.", topics: ["basins", "Xinjiang"] });
  assert.deepEqual(collectionRequest("describe", "Tarim --topics="), { name: "Tarim", description: null, topics: [] });
  assert.deepEqual(collectionRequest("describe", "Tarim Surveys. --topics surveys, Tarim Basin"),
    { name: "Tarim", description: "Surveys.", topics: ["surveys", "Tarim Basin"] });
  assert.throws(() => collectionRequest("add", "Tarim"), /Usage: \/collections add "Tarim Basin" <ids>/);
  assert.throws(() => collectionRequest("describe", "Tarim"), /Usage: /);
  assert.throws(() => collectionRequest("describe", "Tarim text --topics"), /--topics needs topics/);
  assert.equal(collectionLine({ documents: 3, tables: 1, in_trash: 1 }), "3 documents · 1 table · 1 in the trash");
  assert.deepEqual(topicList(" basins, ,Xinjiang "), ["basins", "Xinjiang"]);
});

test("/library delete and /library reconvert take ids, --version and --via", () => {
  const { documentRequest } = require("../../src/frontend/renderer/commands.js");
  assert.deepEqual(parseInput("/library delete 08ea0d35"), { name: "library", subcommand: "delete", argument: "08ea0d35" });
  assert.match(parseInput("/library reconvert").error, /^Usage: \/library reconvert <ids>/);
  assert.deepEqual(documentRequest("08ea0d35 3f0c1a2b_v2 --version 2"), { ids: ["08ea0d35", "3f0c1a2b_v2"], version: 2 });
  assert.deepEqual(documentRequest("08ea0d35 --via=app", true), { ids: ["08ea0d35"], via: "app" });
  assert.throws(() => documentRequest("08ea0d35 --via app"), /Unknown option --via/);
  assert.throws(() => documentRequest("08ea0d35 --via cloud", true), /--via is app or service/);
  assert.deepEqual(documentRequest("08ea0d35 --model granite-docling-v2-2b --again", true),
    { ids: ["08ea0d35"], model: "granite-docling-v2-2b", again: true });
  assert.throws(() => documentRequest("08ea0d35 --model --again", true), /--model needs a value/);
  // Delete takes neither.
  assert.throws(() => documentRequest("08ea0d35 --model x"), /Unknown option --model/);
  assert.throws(() => documentRequest("08ea0d35 --version two"), /--version needs the number/);
  assert.throws(() => documentRequest("--version 2"), /Give the id of a document/);
});

test("the chat shows a command that only opens a view as one quiet line, and other commands with short paths", () => {
  const { openedView, shortCommand, shortPath } = require("../../src/frontend/renderer/commands.js");
  assert.equal(openedView("/library"), "Library");
  assert.equal(openedView("  /docs  "), "Library");
  assert.equal(openedView("/library jobs"), "Jobs");
  assert.equal(openedView("/collections"), "Collections");
  for (const text of ["/library add ~/x", "/collections Tarim", "/jobs show 3", "/go Paris", "Paris", "/nothing", "/model"]) {
    assert.equal(openedView(text), null, text);
  }
  const home = "/Users/ann";
  assert.equal(shortCommand("/library add /Users/ann/data/curated/GeoArabia/1996/Vol_1 --only pdf", home),
    "/library add ~/…/GeoArabia/1996/Vol_1 --only pdf");
  assert.equal(shortCommand('/library add "/Users/ann/a b/c/d/e/f g" /tmp/x https://x.org/a/b/c/d/e', home),
    '/library add "~/…/d/e/f g" /tmp/x https://x.org/a/b/c/d/e');
  // Another user's folder is not the home folder, and a short path stays whole.
  assert.equal(shortPath("/Users/anna/papers", home), "/Users/anna/papers");
  assert.equal(shortPath("/Users/ann/papers/1996", home), "~/papers/1996");
  assert.equal(shortPath("/Users/ann/papers/1996", ""), "/Users/ann/papers/1996");
});

test("a dropped path goes in quotes when it has a space, so that /library add reads it as one", () => {
  const { quotePath, libraryRequest } = require("../../src/frontend/renderer/commands.js");
  const paths = ["/data/1996", "/data/Geo96 Abstracts.pdf", `/data/it's here`, `/data/"quoted" name`];
  assert.deepEqual(paths.map(quotePath),
    ["/data/1996", '"/data/Geo96 Abstracts.pdf"', `"/data/it's here"`, `'/data/"quoted" name'`]);
  assert.deepEqual(libraryRequest(paths.map(quotePath).join(" ")).sources, paths);
});

test("--model completes with the presets of this computer, and /library list filters", () => {
  const { listRequest } = require("../../src/frontend/renderer/commands.js");
  const presets = [
    { preset: "granite_docling_v2_500m", engine: "mlx", install: true },
    { preset: "granite_docling_v2_2b", engine: "mlx", install: false },
    { preset: "smoldocling", engine: "transformers", install: false },
  ];
  assert.deepEqual(suggestCommands("/library add ~/a --model ", presets).map(({ text }) => text),
    ["/library add ~/a --model granite_docling_v2_500m ", "/library add ~/a --model granite_docling_v2_2b ",
      "/library add ~/a --model smoldocling "]);
  // The CLI's spelling, and the descriptions.
  assert.deepEqual(suggestCommands("/library reconvert 08ea0d35 --model granite-docling-v2-2", presets)
    .map(({ text, description }) => [text, description]),
  [["/library reconvert 08ea0d35 --model granite_docling_v2_2b ", "MLX"]]);
  assert.equal(suggestCommands("/library add ~/a --model=s", presets)[0].description, "transformers");
  assert.equal(suggestCommands("/library add ~/a --model g", presets)[0].description,
    "MLX: the job installs mlx-vlm first");
  assert.deepEqual(suggestCommands("/library --model gr", presets).length, 2);
  // Not after another option, nor without presets.
  assert.deepEqual(suggestCommands("/library add ~/a --only ", presets), []);
  assert.deepEqual(suggestCommands("/library add ~/a --model "), []);
  // /library list, and options right after /library.
  assert.deepEqual(parseInput("/library --model granite_docling_v2_2b"),
    { name: "library", subcommand: "list", argument: "--model granite_docling_v2_2b" });
  assert.deepEqual(parseInput("/library list --pipeline vlm"), { name: "library", subcommand: "list", argument: "--pipeline vlm" });
  assert.deepEqual(parseInput("/library"), { name: "library", subcommand: "list", argument: "" });
  assert.deepEqual(listRequest("--model granite-docling-v2-2b --pipeline=vlm"), { model: "granite-docling-v2-2b", pipeline: "vlm" });
  assert.deepEqual(listRequest(""), {});
  assert.throws(() => listRequest("--model"), /--model needs a value/);
  assert.throws(() => listRequest("--flat"), /Unknown option --flat. Use --model or --pipeline/);
});
