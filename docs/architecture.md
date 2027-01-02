# Architecture

Earth Explorer is an Electron app with a Python backend. Three parts run on your computer:

```mermaid
flowchart LR
    UI["Window: globe and chat<br/>(CesiumJS)"] -->|IPC| Main["Electron main process"]
    UI -->|"frame, postMessage"| Viewer["DocLang viewer<br/>doclang-viewer://"]
    Main -->|"HTTP on 127.0.0.1 + token"| API["Backend<br/>(FastAPI)"]
    API --> Store[(".local/<br/>catalogue, assets, sessions")]
    API --> Nominatim
    API -.->|fallback| OpenMeteo["Open-Meteo"]
    API --> Overpass
    API --> Wikidata
    API --> Materials["PubChem, Open Materials Database,<br/>Materials Project, OQMD"]
    API -.->|optional| Web["Web search, web pages"]
    API -.->|optional| LLM["Your chat models"]
    UI --> Tiles["OpenStreetMap tiles"]
```

| Part | Code | What it does |
| --- | --- | --- |
| **Window** (renderer) | `src/frontend/renderer/` | The globe, the chat and the views. It has no Node.js, and reaches only the map tiles and its own files (Content-Security-Policy in `index.html`). It asks the main process for everything else |
| **Main process** | `src/frontend/main/` | Opens the window, starts and stops the backend, answers the IPC calls of the window, serves the DocLang viewer, and sends the entries of each session to the backend |
| **Backend** | `src/backend/earth_explorer/` | Calls the online services and the chat models, runs the tools, and owns all data in the data home |

## How they talk

- **Window → main process: IPC.** `preload.js` gives the window `window.earthExplorer` with one function for each channel. `main.js` answers only the app's own page in its top frame. See [api.md](api.md#ipc).
- **Main process → backend: HTTP.** The main process starts the backend on a random port of `127.0.0.1`, with a token that is new at each start. Every request needs that token. Answers of a chat model come as a stream of JSON lines. See [api.md](api.md#http).
- **Window → DocLang viewer: `postMessage`.** The viewer runs in a frame from `doclang-viewer://viewer/`, a protocol of the main process that serves only `vendor/doclang-viewer/`. It has a Content-Security-Policy of its own and reaches nothing outside that folder.

## Starting and stopping

1. `launch.sh` (or `npm start`) starts Electron.
2. The main process starts the backend with `uv run` and waits for `GET /health`. The backend takes the lock of the data home, applies the migrations of the catalogue, finishes or sets aside what a crash stopped, and indexes the session logs that changed (see [data.md](data.md)).
3. If the backend stops, the window shows why: for example, that another Earth Explorer uses the same data.
4. At quit (`/bye`, or closing the window), the main process waits for the writes of all sessions, for at most 3 seconds, then stops the backend.

## Where the data is

Only the backend reads and writes the data home (`.local/`). The main process doesn't know the folders in it; it only tells the backend which home to use.

## The storage decision

The data of a table or document is kept in files, and what is known of them in one SQLite catalogue:

- **Files for data.** A table is a Parquet file, which Python, R and DuckDB read directly; a document is a DocLang archive. A version never changes, so the files can be copied, backed up and checked with their SHA-256.
- **SQLite for metadata.** The lists, the lookup by reference and "which sessions use this table" are queries on indexes. With 20,000 assets, a page of a list takes less than 20 ms, and nothing reads all assets.
- **One writer.** The backend is the only writer, in one thread, so there are no write conflicts. A version is saved in steps, each in a transaction, so a crash never leaves half a version (see [data.md](data.md#how-a-version-is-saved)).
- **Session logs stay files.** A session is appended line by line, and stays readable as text. The catalogue has an index of the logs, which can always be made again from them.
- **Old data is moved aside, not converted.** Data from before December 2026 goes to `.local/_legacy/`.

The reasons in full, and the options that were not chosen, are in `.plans/completed/2026-12-25-clean-layout.md`.
