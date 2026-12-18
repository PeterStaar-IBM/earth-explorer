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
  { name: "services", aliases: ["service"], description: "Show the online services" },
  { name: "tools", aliases: ["tool"], description: "Show what a model can do" },
  { name: "assets", aliases: ["asset", "data"], description: "Show the saved tables" },
  { name: "library", aliases: ["documents", "docs"], description: "Show the saved documents, such as web pages" },
  { name: "new", description: "Start a new session" },
  {
    name: "switch", argument: "[part of its name]", optional: true,
    description: "Switch to another session",
  },
  { name: "sessions", aliases: ["session"], description: "Show the saved sessions" },
  { name: "diagnostics", description: "Show the log" },
  { name: "help", description: "List the commands" },
  { name: "bye", aliases: ["quit", "exit"], description: "Close Earth Explorer" },
];

function commandUsage({ name, argument }) {
  return argument ? `/${name} ${argument}` : `/${name}`;
}

// Returns { name, argument }, { error }, or null for empty input. Text without a slash is
// a place search that also has its full text in "plain", for when a chat model is in use.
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
  const name = typed.toLowerCase();
  const command = COMMANDS.find((item) => item.name === name || item.aliases?.includes(name));
  if (!command) {
    return { error: `Unknown command /${typed}. Type /help to see the commands.` };
  }

  const value = command.choices ? argument.toLowerCase() : argument;
  const valid = value
    ? command.argument && (!command.choices || command.choices.includes(value))
    : !command.argument || command.optional;
  if (!valid) {
    return { error: `Usage: ${commandUsage(command)}` };
  }
  return { name: command.name, argument: value };
}

// Returns the commands that match the input, with the text to fill in.
function suggestCommands(raw) {
  const match = raw.match(/^\/(\S*)$/);
  const commands = match ? COMMANDS.filter(({ name }) => name.startsWith(match[1].toLowerCase())) : [];
  return commands.map((command) => ({
    text: `/${command.name}${command.argument && !command.optional ? " " : ""}`,
    usage: commandUsage(command),
    description: command.description,
  }));
}

function helpText() {
  return [
    ...COMMANDS.map((command) => `${commandUsage(command)}: ${command.description}`),
    "",
    "You can also type a place name, or “show me Paris”. With a chat model, plain text goes to the model.",
  ].join("\n");
}

if (typeof module !== "undefined") {
  module.exports = { COMMANDS, parseInput, suggestCommands, helpText };
}
