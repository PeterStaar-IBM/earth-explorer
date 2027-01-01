// The single list of slash commands. It drives parsing, /help and the suggestions.
const COMMANDS = [
  { name: "go", argument: "<place>", description: "Fly to a place" },
  { name: "zoom", argument: "in|out", choices: ["in", "out"], description: "Zoom in or out" },
  { name: "home", description: "Return to the full globe" },
  { name: "clear", description: "Remove everything from the map" },
  { name: "results", description: "Show or hide the list of results" },
  { name: "globe", description: "Show the globe" },
  {
    name: "model",
    aliases: ["models"],
    argument: "[name, number or off]",
    optional: true,
    description: "Show the models, or use one",
  },
  {
    name: "agents",
    aliases: ["agent"],
    argument: "[name or number]",
    optional: true,
    description: "Show the agents, or use one in this session: General, Documents or Geo",
  },
  { name: "services", aliases: ["service"], description: "Show the online services" },
  { name: "tools", aliases: ["tool"], description: "Show what a model can do" },
  { name: "settings", aliases: ["setting"], description: "How much the jobs do at the same time" },
  { name: "assets", aliases: ["asset", "data"], description: "Show the saved tables" },
  {
    name: "library",
    aliases: ["documents", "docs"],
    description: "The saved documents, such as web pages",
    defaultSubcommand: "list",
    subcommands: [
      {
        name: "list",
        argument: "[--model <preset>] [--pipeline standard|vlm|simple|import]",
        optional: true,
        description: "Show the saved documents; or only those whose current version a model or pipeline made",
      },
      {
        name: "add",
        argument: "<files, folders or addresses> [--only pdf,docx] [--skip …] [--flat] [--again] [--dry-run] [--collection <name>] [--model <preset>]",
        description: "Add files, folders and addresses: an overview first, then Start",
      },
      { name: "delete", argument: "<ids> [--version N]", description: "Move documents, or one version, to the trash" },
      { name: "reconvert", argument: "<ids> [--version N] [--via app|service] [--model <preset>] [--again]", description: "Convert the originals again, into new versions" },
      { name: "jobs", description: "Show the jobs that add documents" },
    ],
  },
  {
    name: "collections",
    aliases: ["collection"],
    description: "Named groups of documents and tables",
    defaultSubcommand: "list",
    subcommands: [
      { name: "list", argument: "[topic]", optional: true, description: "Show the collections, or those with a topic" },
      { name: "new", argument: "<name>", description: "Make a collection" },
      { name: "show", argument: "<name>", description: "Show a collection and its members" },
      { name: "add", argument: "<name> <ids>", description: "Put documents or tables in a collection, such as 08ea0d35" },
      { name: "remove", argument: "<name> <ids>", description: "Take documents or tables out of a collection" },
      { name: "describe", argument: "<name> <text> [--topics a,b]", description: "Write the description of a collection" },
      { name: "rename", argument: "<name> <new name>", description: "Give a collection another name" },
      { name: "delete", argument: "<name>", description: "Move a collection to the trash; its members stay" },
    ],
  },
  {
    name: "jobs",
    aliases: ["job"],
    description: "Background work, such as converting documents",
    defaultSubcommand: "list",
    subcommands: [
      { name: "list", description: "Show all jobs" },
      { name: "show", argument: "<number or UUID>", description: "Show one job, item by item" },
      { name: "start", argument: "<number or UUID>", description: "Start a job that waits for Start" },
      { name: "cancel", argument: "<number or UUID>", description: "Cancel a job that has not started" },
      { name: "stop", argument: "<number or UUID>", description: "Stop a job; what is done stays" },
      { name: "resume", argument: "<number or UUID>", description: "Run the stopped items of a job again" },
      { name: "retry", argument: "<number or UUID>", description: "Run the failed items of a job again" },
    ],
  },
  {
    name: "sessions",
    aliases: ["session"],
    description: "Show, start or switch sessions",
    // Without a subcommand, /sessions does this one.
    defaultSubcommand: "list",
    subcommands: [
      { name: "list", description: "Show the saved sessions and their logs" },
      { name: "new", description: "Start a new session" },
      { name: "switch", argument: "[part of its name]", optional: true, description: "Switch to another session, or show the menu" },
    ],
  },
  { name: "diagnostics", description: "Show the log" },
  { name: "help", argument: "[command]", optional: true, description: "List the commands, or the subcommands of one" },
  { name: "bye", aliases: ["quit", "exit"], description: "Close Earth Explorer" },
];

// The usage of a command, or of one of its subcommands: "/sessions [list|new|switch]", "/sessions switch [part of its name]".
function commandUsage(command, subcommand = null) {
  if (subcommand) {
    return [`/${command.name}`, subcommand.name, subcommand.argument].filter(Boolean).join(" ");
  }
  const argument = command.subcommands ? `[${command.subcommands.map(({ name }) => name).join("|")}]` : command.argument;
  return argument ? `/${command.name} ${argument}` : `/${command.name}`;
}

function findCommand(typed) {
  const name = typed.toLowerCase();
  return COMMANDS.find((item) => item.name === name || item.aliases?.includes(name));
}

// Checks the argument of a command or a subcommand. Returns the argument, or null when it is wrong.
function checkedArgument(spec, argument) {
  const value = spec.choices ? argument.toLowerCase() : argument;
  const valid = value ? spec.argument && (!spec.choices || spec.choices.includes(value)) : !spec.argument || spec.optional;
  return valid ? value : null;
}

// Returns { name, argument }, { name, subcommand, argument }, { error }, or null for empty input. Text without a
// slash is a place search that also has its full text in "plain", for when a chat model is in use.
function parseInput(raw) {
  const input = raw.trim();
  if (!input) {
    return null;
  }

  if (!input.startsWith("/")) {
    const match = input.match(/^(?:show me|go to|fly to)\s+(.+)$/i);
    return { name: "go", argument: match ? match[1].trim() : input, plain: input };
  }

  const [, typed, argument] = input.match(/^\/(\S*)\s*(.*)$/s);
  const command = findCommand(typed);
  if (!command) {
    return { error: `Unknown command /${typed}. Type /help to see the commands.` };
  }

  if (command.subcommands) {
    let [, word = "", rest = ""] = argument.match(/^(\S*)\s*(.*)$/s) ?? [];
    // Options right after the command are for its default subcommand: /library --model granite_docling_v2_2b.
    if (word.startsWith("--") && command.defaultSubcommand) {
      [word, rest] = [command.defaultSubcommand, argument];
    }
    const subcommand = command.subcommands.find(({ name }) => name === (word.toLowerCase() || command.defaultSubcommand));
    if (!subcommand) {
      const usages = command.subcommands.map((item) => commandUsage(command, item));
      return { error: `Unknown subcommand /${command.name} ${word}. Use ${usages.slice(0, -1).join(", ")} or ${usages.at(-1)}.` };
    }
    const value = checkedArgument(subcommand, rest);
    return value === null
      ? { error: `Usage: ${commandUsage(command, subcommand)}` }
      : { name: command.name, subcommand: subcommand.name, argument: value };
  }

  const value = checkedArgument(command, argument);
  return value === null ? { error: `Usage: ${commandUsage(command)}` } : { name: command.name, argument: value };
}

// The library commands whose --model takes one of Docling's presets.
const MODEL_COMMANDS = /^\/(?:library|documents|docs)\s+(?:(?:add|reconvert|list)\s+(?:.*\s)?)?--model(?:\s+|=)(\S*)$/i;

// Returns the commands, or the subcommands, that match the input, with the text to fill in. presets: what --model
// can use on this computer, from the backend ({ preset, engine, install }), suggested after --model.
function suggestCommands(raw, presets = []) {
  const model = raw.match(MODEL_COMMANDS);
  if (model) {
    const typed = model[1].toLowerCase().replaceAll("-", "_");
    const start = raw.length - model[1].length;
    return presets.filter(({ preset }) => preset.startsWith(typed)).map(({ preset, engine, install }) => ({
      text: `${raw.slice(0, start)}${preset} `,
      usage: preset,
      description: engine === "mlx" ? `MLX${install ? ": the job installs mlx-vlm first" : ""}` : "transformers",
    }));
  }
  const typing = raw.match(/^\/(\S*)$/);
  if (typing) {
    return COMMANDS.filter(({ name }) => name.startsWith(typing[1].toLowerCase())).map((command) => ({
      // A space after a command with subcommands shows them, and one after a command that needs an argument.
      text: `/${command.name}${command.subcommands || (command.argument && !command.optional) ? " " : ""}`,
      usage: commandUsage(command),
      description: command.description,
    }));
  }
  const after = raw.match(/^\/(\S+)\s+(\S*)$/);
  const command = after && findCommand(after[1]);
  if (!command?.subcommands) {
    return [];
  }
  return command.subcommands.filter(({ name }) => name.startsWith(after[2].toLowerCase())).map((subcommand) => ({
    text: `/${command.name} ${subcommand.name}${subcommand.argument && !subcommand.optional ? " " : ""}`,
    usage: commandUsage(command, subcommand),
    description: subcommand.description,
  }));
}

// One command, with its subcommands below it.
function commandHelp(command) {
  return [
    `${commandUsage(command)}: ${command.description}`,
    // Non-breaking spaces: the chat collapses ordinary ones.
    ...(command.subcommands ?? []).map((subcommand) => `\u00a0\u00a0\u00a0\u00a0${commandUsage(command, subcommand)}: ${subcommand.description}`),
  ];
}

// All commands, or the one that topic names ("sessions" or "/sessions").
function helpText(topic = "") {
  if (topic) {
    const command = findCommand(topic.replace(/^\//, ""));
    return command ? commandHelp(command).join("\n") : `Unknown command /${topic.replace(/^\//, "")}. Type /help to see the commands.`;
  }
  return [
    ...COMMANDS.flatMap(commandHelp),
    "",
    "Type /help <command> to see one command. You can also type a place name, or “show me Paris”. "
      + "With a chat model, plain text goes to the model.",
  ].join("\n");
}

// Splits the argument of a command into words: "quoted words" and 'quoted words' stay one word.
function splitWords(text) {
  const words = [];
  let word = null;
  let quote = null;
  for (const character of text) {
    if (quote) {
      if (character === quote) {
        quote = null;
      } else {
        word += character;
      }
    } else if (character === '"' || character === "'") {
      quote = character;
      word ??= "";
    } else if (/\s/.test(character)) {
      if (word !== null) {
        words.push(word);
        word = null;
      }
    } else {
      word = (word ?? "") + character;
    }
  }
  if (quote) {
    throw new Error(`A quote ${quote} is not closed.`);
  }
  if (word !== null) {
    words.push(word);
  }
  return words;
}

const LIBRARY_FLAGS = { "--flat": "flat", "--again": "again", "--dry-run": "dry_run" };
const LIBRARY_VALUES = ["--only", "--skip", "--via", "--collection", "--model"];
// For example: --model granite-docling-v2-2b. The backend knows Docling's presets.
const MODEL_EXAMPLE = "--model granite_docling_v2_500m";

// The request of /library add: the files, folders and options. -- ends the options, for a name that starts with -.
function libraryRequest(text) {
  const request = { sources: [] };
  const words = splitWords(text);
  let options = true;
  for (let index = 0; index < words.length; index += 1) {
    const word = words[index];
    if (options && word === "--") {
      options = false;
    } else if (options && word.startsWith("--")) {
      const [name, inline] = word.split(/=(.*)/s);
      if (LIBRARY_FLAGS[name] && inline === undefined) {
        request[LIBRARY_FLAGS[name]] = true;
        continue;
      }
      if (!LIBRARY_VALUES.includes(name)) {
        throw new Error(`Unknown option ${name}. Use --only, --skip, --flat, --via, --again, --collection, --model or --dry-run.`);
      }
      const value = inline ?? words[(index += 1)];
      if (value === undefined || value === "") {
        const example = { "--via": "--via app", "--collection": '--collection "Tarim Basin"', "--model": MODEL_EXAMPLE }[name];
        throw new Error(`${name} needs a value, such as ${example ?? `${name} pdf,docx`}.`);
      }
      const key = name.slice(2);
      request[key] = key === "only" || key === "skip"
        ? [...(request[key] ?? []), ...value.split(",").map((part) => part.trim()).filter(Boolean)] : value;
    } else {
      request.sources.push(word);
    }
  }
  if (!request.sources.length) {
    throw new Error("Give a file or folder, such as /library add ~/papers.");
  }
  return request;
}

// The filters of /library list: --model <preset> and --pipeline <name>, which the backend checks.
function listRequest(text) {
  const request = {};
  const words = splitWords(text);
  for (let index = 0; index < words.length; index += 1) {
    const [name, inline] = words[index].split(/=(.*)/s);
    if (name !== "--model" && name !== "--pipeline") {
      throw new Error(`Unknown option ${words[index]}. Use --model or --pipeline.`);
    }
    const value = inline ?? words[(index += 1)];
    if (!value || value.startsWith("--")) {
      throw new Error(`${name} needs a value, such as ${name === "--model" ? MODEL_EXAMPLE : "--pipeline vlm"}.`);
    }
    request[name.slice(2)] = value;
  }
  return request;
}

// The request of /library delete and /library reconvert: ids such as 08ea0d35 or 08ea0d35_v2, --version N, and
// for reconvert --via app|service, --model <preset> and --again.
function documentRequest(text, withVia = false) {
  const request = { ids: [] };
  const words = splitWords(text);
  for (let index = 0; index < words.length; index += 1) {
    const [name, inline] = words[index].split(/=(.*)/s);
    if (withVia && name === "--again" && inline === undefined) {
      request.again = true;
    } else if (withVia && name === "--model") {
      const value = inline ?? words[(index += 1)];
      if (!value || value.startsWith("--")) {
        throw new Error(`--model needs a value, such as ${MODEL_EXAMPLE}.`);
      }
      request.model = value;
    } else if (name === "--version" || (withVia && name === "--via")) {
      const value = inline ?? words[(index += 1)];
      if (name === "--version") {
        if (!/^\d{1,6}$/.test(value ?? "")) {
          throw new Error("--version needs the number of a version, such as --version 2.");
        }
        request.version = Number(value);
      } else {
        if (!["app", "service"].includes(value)) {
          throw new Error("--via is app or service.");
        }
        request.via = value;
      }
    } else if (name.startsWith("--")) {
      throw new Error(`Unknown option ${name}. Use --version${withVia ? ", --via, --model or --again" : ""}.`);
    } else {
      request.ids.push(words[index]);
    }
  }
  if (!request.ids.length) {
    throw new Error("Give the id of a document, such as 08ea0d35. A card in the Library shows it.");
  }
  return request;
}

// The words of a /collections subcommand: the name first, then the rest. A name of more than one word is quoted:
// /collections add "Tarim Basin" 08ea0d35. Returns { name, rest, topics } for describe, and { name, words } else.
function collectionRequest(subcommand, text) {
  const words = splitWords(text);
  const usage = COMMANDS.find(({ name }) => name === "collections").subcommands.find(({ name }) => name === subcommand);
  const example = `/collections ${subcommand} ${usage.argument.replace("<name>", '"Tarim Basin"')}`;
  if (["new", "show", "delete"].includes(subcommand)) {
    // One name: the quotes are not needed.
    const name = words.join(" ");
    if (!name) {
      throw new Error(`Usage: ${example}`);
    }
    return { name, words: [] };
  }
  const [name, ...rest] = words;
  if (subcommand === "describe") {
    let topics = null;
    const index = rest.findIndex((word) => word === "--topics" || word.startsWith("--topics="));
    if (index >= 0) {
      // The topics are last, so a topic can have spaces: --topics basins, Tarim Basin.
      const [, inline] = rest[index].split(/=(.*)/s);
      const value = [...(inline === undefined ? [] : [inline]), ...rest.slice(index + 1)].join(" ");
      if (inline === undefined && index === rest.length - 1) {
        throw new Error("--topics needs topics, such as --topics basins, Tarim Basin.");
      }
      topics = value.split(",").map((topic) => topic.trim()).filter(Boolean);
      rest.splice(index);
    }
    if (!name || (!rest.length && topics === null)) {
      throw new Error(`Usage: ${example}`);
    }
    return { name, description: rest.length ? rest.join(" ") : null, topics };
  }
  if (!name || !rest.length) {
    throw new Error(`Usage: ${example}`);
  }
  return { name, words: rest };
}

// The commands that only open a view, with the name of the view. The chat shows them as one quiet line.
const VIEW_COMMANDS = {
  agents: "Agents", services: "Services", tools: "Tools", settings: "Settings", assets: "Assets", globe: "Globe", diagnostics: "Diagnostics",
  "library list": "Library", "library jobs": "Jobs", "collections list": "Collections", "jobs list": "Jobs",
  "sessions list": "Sessions",
};

// The view that a command only opens, such as "Library" for /library. Null for every other text.
function openedView(raw) {
  const command = typeof raw === "string" && raw.trim().startsWith("/") ? parseInput(raw) : null;
  if (!command || command.error || command.argument) {
    return null;
  }
  return VIEW_COMMANDS[command.subcommand ? `${command.name} ${command.subcommand}` : command.name] ?? null;
}

// A path as the chat shows it: ~ for the home folder, and only the last three folders of a long one, such as
// ~/…/GeoArabia/1996/Vol_1.
function shortPath(path, home) {
  const shown = home && (path === home || path.startsWith(`${home}/`)) ? `~${path.slice(home.length)}` : path;
  if (!/^~?\//.test(shown)) {
    return path;
  }
  const parts = shown.split("/");
  return parts.length > 5 ? [parts[0], "…", ...parts.slice(-3)].join("/") : shown;
}

// A command with its paths made short. Quoted paths keep their quotes.
function shortCommand(text, home) {
  return text.replace(/"[^"]*"|'[^']*'|\S+/g, (word) => {
    const quote = word.length > 1 && (word[0] === '"' || word[0] === "'") && word.at(-1) === word[0] ? word[0] : "";
    return `${quote}${shortPath(quote ? word.slice(1, -1) : word, home)}${quote}`;
  });
}

// A path for the message box, such as from a drop: in quotes if it has a space or a quote, as splitWords reads it.
function quotePath(path) {
  if (!/[\s"']/.test(path)) {
    return path;
  }
  return path.includes('"') ? `'${path}'` : `"${path}"`;
}

if (typeof module !== "undefined") {
  module.exports = {
    COMMANDS, parseInput, suggestCommands, helpText, splitWords, libraryRequest, collectionRequest, documentRequest,
    listRequest,
    openedView, shortPath, shortCommand, quotePath,
  };
}
