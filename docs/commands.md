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
| `/services` | Show the online services, and turn them on or off |
| `/tools` | Show what a model can do, and turn tools on or off |
| `/new` | Start a new [session](guide.md#sessions) |
| `/switch [part of its name]` | Switch to another session, or show the menu |
| `/sessions` | Show all saved sessions and their logs |
| `/assets` | Show the saved [tables](guide.md#tables) |
| `/library` | Show the saved [documents](guide.md#library), such as web pages |
| `/diagnostics` | Show the log |
| `/help` | List the commands |
| `/bye` | Close the app and its backend (also `/quit`, `/exit`) |

**Zooming in:** when the visible area is less than about 5 km high, the globe becomes a flat map with north at the top. It then zooms in the same steps as openstreetmap.org, so the map is just as sharp. Zoom out to get the globe back.

Suggestions appear as you type: use the arrow keys to choose and Tab to complete. Drag the divider to resize the chat, or double-click it to reset.

## Keys

| Keys | What they do |
| --- | --- |
| ⌘N (Ctrl+N) | Start a new session |
| ⌘K (Ctrl+K) | Switch to another session |
| ↑ ↓, Tab | Choose and complete a suggestion |

A test checks that every command of `src/frontend/renderer/commands.js` is in this document (`tests/frontend/docs.test.js`). To add a command, see [development.md](development.md#add-a-command).
