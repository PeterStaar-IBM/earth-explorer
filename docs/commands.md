# Commands

Type a place name, `show me <place>`, `go to <place>` or `fly to <place>`, or use a command:

| Command | What it does |
| --- | --- |
| `/go <place>` | Fly to a place |
| `/zoom in`, `/zoom out` | Zoom in or out |
| `/home` | Return to the full globe |
| `/clear` | Remove everything from the map |
| `/results` | Show or hide the list of results |
| `/globe` | Show the globe |
| `/model` | Show and manage the [chat models](guide.md#chat-models) |
| `/model <name or number>`, `/model off` | Use a model, or stop using one |
| `/agents` | Show the [agents](guide.md#agents), and change them (also `/agent`) |
| `/agents <name or number>` | Use an agent in this session, from the next question: `/agents geo`, `/agents 2` |
| `/services` | Show the online services, and turn them on or off |
| `/tools` | Show what a model can do, and turn tools on or off |
| `/settings` | How many threads and [concurrent model tasks](guide.md#threads-and-concurrent-model-tasks) the jobs use, and what they do now |
| `/sessions`, `/sessions list` | Show all saved [sessions](guide.md#sessions) and their logs |
| `/sessions new` | Start a new session |
| `/sessions switch [part of its name]` | Switch to another session, or show the menu |
| `/assets` | Show the saved [tables](guide.md#tables) |
| `/library`, `/library list` | Show the saved [documents](guide.md#library), such as web pages |
| `/library add <files, folders or addresses> [options]` | Add [files, folders and addresses](guide.md#add-files-and-folders) to the library: an overview first, then Start |
| `/library delete <ids> [--version N]` | Move documents, or one version, to the [trash](guide.md#delete-and-convert-again), after you confirm in the chat |
| `/library reconvert <ids> [--version N] [--via app]`, or `--via service` | Convert the originals inside documents again, each into a new version |
| `/library jobs` | Show the jobs that add documents |
| `/collections`, `/collections list [topic]` | Show the [collections](guide.md#collections), or those with a topic (also `/collection`) |
| `/collections new <name>` | Make a collection |
| `/collections show <name>` | Show a collection and its members |
| `/collections add <name> <ids>` | Put documents or tables in a collection, such as `/collections add "Tarim Basin" 08ea0d35 3f0c1a2b` |
| `/collections remove <name> <ids>` | Take documents or tables out of a collection. Nothing is deleted |
| `/collections describe <name> <text> [--topics a,b]` | Write the description of a collection, or only its topics. `--topics` comes last and takes the rest of the line, such as `--topics surveys, Tarim Basin` |
| `/collections rename <name> <new name>` | Give a collection another name |
| `/collections delete <name>` | Move a collection to the trash, after you confirm in the chat. Its members stay |
| `/jobs`, `/jobs list` | Show all [jobs](guide.md#jobs): background work, such as converting documents (also `/job`) |
| `/jobs show <number>` | Show one job, item by item |
| `/jobs start <number>` | Start a job that waits for Start. A job that asks a model about documents shows its overview first |
| `/jobs cancel <number>` | Cancel a job that has not started |
| `/jobs stop <number>` | Stop a job; what is done stays |
| `/jobs resume <number>` | Run the stopped items of a job again |
| `/jobs retry <number>` | Run the failed items of a job again. For a job that asks a model, it opens the job, whose button says how many requests that allows |
| `/diagnostics` | Show the log |
| `/help`, `/help <command>` | List the commands, or one command with its subcommands |
| `/bye` | Close the app and its backend (also `/quit`, `/exit`) |

**Options of `/library add`:** `--only pdf,docx` and `--skip pptx,image` choose formats by name (`docx`, `markdown`, `image`…) or extension (`.md`); `--flat` reads only the folder, not its subfolders; `--again` converts also what is unchanged; `--dry-run` shows the overview without Start; `--via app` uses only Docling in the app, and `--via service` only [Docling Serve](services.md#docling-serve); `--collection "Tarim Basin"` puts the documents in a collection, with their paths, and makes it if needed. Paths with spaces go in quotes, such as `/library add "~/Field reports"`, and `--` before a name that starts with `-`.

**Names of collections:** a name of more than one word goes in quotes when more follows, such as `/collections add "Tarim Basin" 08ea0d35`. Case is not counted, and a collection's whole id or its first 8 characters also work. A whole id always means that collection, even when another one is named like it; a name comes before the first 8 characters. A new name can't look like an id (such as `594f977b`); an older collection with such a name keeps it until you rename it.

**Zooming in:** when the visible area is less than about 5 km high, the globe becomes a flat map with north at the top. It then zooms in the same steps as openstreetmap.org, so the map is just as sharp. Zoom out to get the globe back.

Suggestions appear as you type: use the arrow keys to choose and Tab to complete. Some commands have **subcommands**, such as `/sessions new`: complete the command, or type it with a space, and its subcommands appear. Without a subcommand, a command does its first one, so `/sessions` shows the list. Drag the divider to resize the chat, or double-click it to reset.

## Keys

| Keys | What they do |
| --- | --- |
| ⌘N (Ctrl+N) | Start a new session |
| ⌘K (Ctrl+K) | Switch to another session |
| ↑ ↓, Tab | Choose and complete a suggestion |

A test checks that every command of `src/frontend/renderer/commands.js` is in this document (`tests/frontend/docs.test.js`). To add a command, see [development.md](development.md#add-a-command).
