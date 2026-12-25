# 🌍 Earth Explorer

**Type a place name and fly there.** Earth Explorer is a desktop 3D globe that takes you from orbit to street level, and highlights countries, cities and rivers along the way.

![Earth Explorer after searching for Switzerland, with the country highlighted](docs/switzerland.jpg)

- **Fly by typing:** `show me Paris`, `go to Mount Everest`, or just `Switzerland`
- **Use commands:** type `/` to see them all
- **See shapes, not just pins:** borders and rivers are drawn on the globe when OpenStreetMap has them
- **Zoom all the way in:** OpenStreetMap detail from the whole planet down to single streets
- **No API keys needed:** maps and search use free, public services
- **Chat with your own model:** optionally connect Ollama, LM Studio or any OpenAI-compatible API
- **Ask for many places at once:** with a model, try `show the airports in Switzerland`
- **Mine PDFs for places:** optional command-line tools extract location names from documents

## Quick start

You need [Node.js](https://nodejs.org/) 26.14 or a later 26.x release, and [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.13.13 or later. uv takes care of Python for you.

```bash
git clone https://github.com/PeterStaar-IBM/earth-explorer.git
cd earth-explorer
npm run setup
npm start
```

Maps and search need an internet connection.

**Your data** is in `.local/` in this folder: settings (`config/`), the catalogue of all datasets and documents (`db/catalogue.sqlite`), their files (`assets/`), sessions (`sessions/`), caches (`db/cache.sqlite`) and what you deleted (`trash/`). Git ignores it, and only you can read it. To keep it elsewhere, set `EARTH_EXPLORER_HOME` to an absolute path. Only one Earth Explorer at a time can use the same data.

If you used Earth Explorer before 25 December 2026, your data is in `assets/`, `sessions/`, `models.yaml` and `services.yaml` at the top of this folder, and the app no longer reads it. Close the app and run `src/scripts/move-legacy-data.sh`: it moves your settings to `.local/config/`, and the old datasets and sessions to `.local/_legacy/<date>/`. Nothing is deleted.

## Commands

Type a place name, `show me <place>`, `go to <place>` or `fly to <place>`, or use a command:

| Command | What it does |
| --- | --- |
| `/go <place>` | Fly to a place |
| `/zoom in`, `/zoom out` | Zoom in or out |
| `/home` | Return to the full globe |
| `/clear` | Remove everything from the map |
| `/results` | Show or hide the list of results |
| `/globe` | Show the globe |
| `/model` | Show and manage the [chat models](#chat-models) |
| `/model <name or number>`, `/model off` | Use a model, or stop using one |
| `/services` | Show the online services, and turn them on or off |
| `/tools` | Show what a model can do, and turn tools on or off |
| `/new` | Start a new [session](#sessions) |
| `/switch [part of its name]` | Switch to another session, or show the menu |
| `/sessions` | Show all saved sessions and their logs |
| `/assets` | Show the saved [datasets](#assets) |
| `/library` | Show the saved [documents](#library), such as web pages |
| `/diagnostics` | Show the log |
| `/help` | List the commands |
| `/bye` | Close the app and its backend (also `/quit`, `/exit`) |

**Zooming in:** when the visible area is less than about 5 km high, the globe becomes a flat map with north at the top. It then zooms in the same steps as openstreetmap.org, so the map is just as sharp. Zoom out to get the globe back.

Suggestions appear as you type: use the arrow keys to choose and Tab to complete. Drag the divider to resize the chat, or double-click it to reset.

## Chat models

Connect a model to ask questions such as *"What is the highest mountain in Switzerland? Show it to me."* The model answers, and can use [tools](#services-and-tools) to search and to change the map.

Type `/model` to open the Models panel:

- **Choose a model** by clicking it, or type `/model` with its number or part of its name. Ollama and LM Studio appear by themselves when they are running.
- **Add any other OpenAI-compatible API** with **Add server**. You can edit and remove servers there too.
- **See what each model can do,** such as using tools or reading images, and **set how much it thinks**. Less thinking gives faster answers.

Good to know:

- Choose a model with **Tools**, or it can't search or use the globe.
- **A faster first answer with Ollama:** when the app starts or you choose a model, it loads the model and lets it read the system prompt. You can already ask questions while the chat says "getting ready". The model stays in memory for 30 minutes after its last use. To free memory sooner, add for example `keep_loaded_minutes: 10` to `models.yaml`.
- Ollama and LM Studio report what their models can do. For other servers, the panel says that this isn't known.
- While a model is in use, plain text goes to the model. `/go <place>` still searches directly.
- The line above the input shows what the app is waiting for and how long: loading the model, the model's reply, or a service such as Overpass.
- You can follow the model's thinking as it happens. It stays open afterwards; click its title to fold it away.
- A new message stops the reply that is being written.
- Your conversation is sent to the server you choose.

<details>
<summary><b>Edit the settings file by hand</b></summary>

The app saves servers, thinking levels and the model in use in `.local/config/models.yaml`. Git ignores `.local/`. It can contain API keys, so to keep them out of it, refer to an environment variable instead. See [`docs/config/models.example.yaml`](docs/config/models.example.yaml).

```yaml
default: Gateway                  # the model in use

models:
  - name: Gateway
    url: https://gateway.example.com/v1
    model: my-model               # leave out to list every model on the server
    api_key: ${GATEWAY_API_KEY}   # read from an environment variable

thinking:                         # off, on, minimal, low, medium, high, xhigh or max
  Gateway: low
```

Type `/model` again after changing the file.

</details>

## Services and tools

A **service** is an online source that the app uses. A **tool** is something a chat model can do, often with a service. You can turn each of them on or off, and a model only gets the tools that are on.

Type `/services` to see whether each service works, or to use another URL:

| Service | Used for |
| --- | --- |
| OpenStreetMap tiles | The map. Always on |
| Nominatim | Finding places, borders and rivers by name |
| Open-Meteo | Finding places when Nominatim can't |
| Overpass | Finding everything of one kind in an area |
| Wikidata | Finding notable things of one kind, regions that Nominatim doesn't know, and SPARQL queries |
| Web search | Searching the web. See [web search](#web-search) |
| Web pages | Reading the pages that you or a model ask for |

Type `/tools` to see what a model can do:

| Tool | What it does |
| --- | --- |
| `search_places` | Compares the places that match a name |
| `show_place` | Moves the globe to a place |
| `find_features` | Finds things on the map, such as airports or oil wells, in areas or within a distance of a place |
| `search_wikidata` | Finds things with an article, such as oil fields or volcanoes |
| `show_markers` | Shows results on the globe, with a list beside it |
| `measure_distance` | Calculates the distance between places, in a straight line |
| `draw_circle` | Draws a circle with a radius around a place |
| `create_table` | Makes a new table from values that you give |
| `edit_table` | Adds, changes and deletes rows and columns of a table |
| `query_tables` | Filters, calculates and combines tables, and can save the result |
| `make_chart` | Draws a histogram, bar, line or scatter chart of a table |
| `query_wikidata` | Runs a SPARQL query on Wikidata and saves the rows as a table, or looks up ids of items and properties |
| `search_web` | Searches the web |
| `read_webpage` | Reads a web page, converts it with Docling, and saves it in the library |
| `read_document` | Reads more of a document, finds words in it, or saves one of its tables as a table |
| `list_assets` | Finds tables and documents, also from other sessions |
| `clear_map` | Removes everything from the map |

Good to know:

- A model can take up to 10 steps for one question. The chat shows each tool it uses and what came out.
- Click a result to fly to it, or **Source** to open its page in your browser.
- More than 300 results are grouped into hexagons: the darker, the more results. Zoom in or click a hexagon to see single dots.
- **Results are often incomplete.** Volunteers edit OpenStreetMap and Wikidata, and a search loads at most 100,000 results from OpenStreetMap or 2,000 from Wikidata.
- The public Overpass server is often busy. The app waits and tries again up to three times.

Changes are saved in `.local/config/services.yaml`, which Git ignores. See [`docs/config/services.example.yaml`](docs/config/services.example.yaml).

### Web search

Searching the whole web needs a key or a server of your own. Choose one in `/services` with **Change URL**:

| Search | URL | Key |
| --- | --- | --- |
| Wikipedia (default) | `https://en.wikipedia.org/w/api.php` | None. Searches only Wikipedia |
| [Brave Search API](https://brave.com/search/api/) | `https://api.search.brave.com/res/v1/web/search` | Yes, with **Add key**. It has a free plan |
| [SearXNG](https://docs.searxng.org/) | Your server, such as `http://localhost:8888/search` | No. JSON must be turned on in its settings |

The key is saved in `.local/config/services.yaml` and never shown. You can also write `api_key: ${MY_VARIABLE}` there, or set `EARTH_EXPLORER_WEB_SEARCH_KEY`.

### Wikidata queries

A model can write SPARQL for anything in Wikidata, also things without a place, such as "a table of all geological ages with their start and end". You can also give it a query. It looks up the ids it needs, and the rows become a table: items become ids with a link, numbers stay numbers, and coordinates become `latitude` and `longitude`.

## Assets

Each search with `find_features` or `search_wikidata` is saved as a dataset in `.local/assets/`. The lists of datasets and documents show 50 at a time, the latest first; **Show more** shows the next 50. Type `/assets` to see them, and the sessions that use them.

- **Open table** shows the rows, also from the chat. Click a column to sort by it.
- **Ask for new tables in the chat,** such as "make a table of these hospitals with their distance to Livigno", or "create a table of properties with name, date, address, coordinate, price, type: apartment|house|ground and url". A table with the columns `latitude` and `longitude`, or a `coordinate` column, can be shown on the globe.
- **Make your own tables with New table,** then add columns and rows. Columns can hold text, numbers, whole numbers, yes or no, dates, dates with a time, links, coordinates such as `46.54, 10.13`, or a choice of fixed options such as `rent, buy`. Values that don't fit are refused when you save, with the row and the column.
- **Edit** changes the cells, adds and deletes rows, and renames, adds, deletes or changes columns. **Save** makes a new version; **Cancel** throws the changes away. In the app you can edit tables of up to 5,000 rows; in the chat ("raise the price of Casa Rossa to 450,000", "delete the rentals") up to 50,000.
- **Search results don't change.** **Edit a copy** makes a table of them that you can change. Older versions can be copied the same way.
- **How it was made** shows the SQL of a calculated table, and the tables it came from.
- **Ask for charts in the chat,** such as "make a histogram of their distances" or "a bar chart of how many are in each town". The chart appears in the chat, with how many rows have no value. Point at a bar to see its numbers. **Open larger** shows it above its table.
- **Click a bar or column of a chart to see its rows on the globe.** Click it again to see all rows. This works for histograms and bar charts of tables with a position.

- **The same search is instant for a day.** The chat then shows how old the results are. Ask the model for the latest data to search again.
- **A new search adds a version.** Sessions keep the version they used. Versions stay until you delete them.
- **Delete moves a version to `.local/trash/`.** The app never empties this folder. To put a version back, close the app, list the trash with `uv run --project src/backend python -m earth_explorer.store trash`, and restore one with `… restore <id>`. Moving a folder back by hand does not restore it: the catalogue doesn't know it then.
- **Any session can use a dataset:** click **Show on the globe**.
- **If a new search fails,** the model gets the older results, and is told so.

Each dataset is a folder with an `asset.json` and a `data.parquet` for each version. Python, R and DuckDB can read Parquet files. Each result has its position, area and link. OpenStreetMap results also have all their tags, with a column for each common one.

Git ignores this folder. OpenStreetMap data has a [license](https://www.openstreetmap.org/copyright) that also applies when you share a dataset.

## Library

Web pages that you or a model read are saved as documents. Type `/library` to see them.

- **Add web page** reads a page by its address. A model does the same with `read_webpage`, such as "read https://en.wikipedia.org/wiki/Geologic_time_scale and make a table of its periods".
- [Docling](https://github.com/docling-project/docling) converts the page. Menus, sidebars and footers are left out.
- **Open** shows the document in the [DocLang viewer](https://github.com/doclang-project/viewer). A document with page images, such as a converted PDF, opens beside its pages; one without, such as a web page, opens for reading. The viewer remembers it when you change its panes.
- Above the viewer are the tables of the document. **Save as table** makes one of them a table, which you can query, chart, edit and show on the globe.
- **The same page is read again after a day,** as a new version. Ask the model to read it again sooner.
- Only public web pages are read: not pages on your computer or local network, and not PDFs yet.

Each document is a folder in `.local/assets/` with a `document.dclx` for each version: a DocLang archive with the converted document and the original page.

## Sessions

Each session has its own chat, memory and map. The name above the chat is the first question.

- **Start one** with **+**, `/new` or ⌘N (Ctrl+N).
- **Switch** by clicking the name, with `/switch`, or with ⌘K (Ctrl+K). The map returns to where you left it. What you were typing stays too.
- **Sessions keep working in the background.** The header shows how many are answering or have a new answer.
- **Saved sessions continue where they stopped,** also after a restart. The model remembers the last 10 questions. Results that it found before the restart are still on the map, and it can use them again.
- All sessions use the same model. Local servers such as Ollama often write one answer at a time, so another session may have to wait for its turn. Searches do run at the same time.

### Session logs

Each session is saved as its own file in `.local/sessions/`, for example `.local/sessions/2026-12-17_06-11-31.jsonl`. Type `/sessions` to see them, latest first and 50 at a time, and click one to see what happened, step by step. Click a step to read it as JSON. **Continue** opens the session again, without repeating its searches. Each step is on the disk before the app goes on. The catalogue has an index of the logs, for the list and for the sessions that use a dataset; at start it reads what it doesn't have yet. If the app stopped in the middle of a step, that last line is kept in a file such as `2026-12-17_06-11-31.jsonl.damaged-1`.

Each line in a file is a JSON entry with the time and a type:

| Type | Contents |
| --- | --- |
| `session` | The session's UUID. Always the first entry |
| `user` | What you typed |
| `system` | The system prompt and the tools that the model gets. Saved when a model is chosen or the app starts, and again only when they change |
| `model_load`, `warm_up` | Ollama loaded the model, and the model read the prompt before the first question |
| `model_request` | A request to the model. The complete request is in `data` |
| `thinking`, `answer` | What the model thought and wrote, as separate entries in the order they arrived |
| `model_response` | The end of the model's reply: the reason, the duration and, if the server says so, the tokens used |
| `tool_call` | A tool that the model used, with its parameters |
| `api_request`, `api_response` | A request to a service such as Overpass, and the response exactly as it arrived, also for failed attempts |
| `api_cached` | A place that was already looked up, so no request was needed |
| `tool_result` | The result that the model got from the tool |
| `finished` | The end of the answer: complete, stopped or failed, with the duration |
| `place` | A place shown on the globe, with its coordinates |
| `asset` | A [dataset](#assets) that was created, updated, reused or shown, with its ID and version |
| `circle` | A circle drawn on the globe |
| `markers` | Results shown on the globe, with their source and number, and the datasets they are in |
| `clear` | The map was cleared |
| `app` | Other messages from the app |

A question can take several steps, so `model_request` to `tool_result` can repeat. `model` and `tool` entries are from older sessions, which have less detail.

Large data is saved next to the file, in a folder such as `.local/sessions/2026-12-17_06-11-31.data/`: complete model requests, API responses over 10,000 bytes and highlighted places. The `data` field of an entry has the file name. The map of a saved session needs this folder, and the datasets in `assets/`. A search with many results can take several megabytes.

API keys are not saved. Tiles for the map and the status checks in `/services` are not logged.

The files stay on your computer, and Git ignores them. They aren't deleted automatically. A session without a question or a place doesn't get a file.

## How it works

```mermaid
flowchart LR
    UI["Globe and chat<br/>(CesiumJS)"] -->|IPC| Main["Electron main process"]
    Main -->|"localhost + token"| API["Backend<br/>(FastAPI)"]
    API --> Nominatim
    API -.->|fallback| OpenMeteo["Open-Meteo"]
    API --> Overpass
    API --> Wikidata
    API -.->|optional| LLM["Your chat models"]
    UI --> Tiles["OpenStreetMap tiles"]
```

Electron starts the Python service on a random local port, protected by a token that changes on every launch. The service limits Nominatim to one request per second and remembers places for 30 days in `.local/db/cache.sqlite`.

## Find places in PDFs

These tools run separately from the app. The first run installs large machine-learning libraries and downloads models.

**1. Convert a PDF to JSON** with [Docling](https://github.com/docling-project/docling):

```bash
uv run --project src/backend --locked --group documents \
  python src/backend/scripts/process_pdf_docling.py --input /path/to/report.pdf
```

This writes `src/backend/output/report.docling.json`.

**2. Extract the locations to CSV** with one of three scripts:

| Script | Model | Needs |
| --- | --- | --- |
| `extract_locations_gliner2.py` | `fastino/gliner2-base-v1` | Nothing extra |
| `extract_locations_nuextract2.py` | `numind/NuExtract-2.0-2B` | Nothing extra; runs code from the model repository |
| `extract_locations_gpt_oss_lmstudio.py` | `openai/gpt-oss-20b` | [LM Studio](https://lmstudio.ai/) server running with the model loaded |

```bash
uv run --project src/backend --locked --group documents \
  python src/backend/scripts/extract_locations_gliner2.py \
  --input-json src/backend/output/report.docling.json
```

The CSV is saved next to the input file. Run any script with `--help` for its options.

## Configuration

Set these environment variables before starting the app:

| Variable | Purpose |
| --- | --- |
| `EARTH_EXPLORER_NOMINATIM_URL` | Use another Nominatim search endpoint |
| `EARTH_EXPLORER_OPEN_METEO_URL` | Use another Open-Meteo geocoding endpoint |
| `EARTH_EXPLORER_OVERPASS_URL`, `EARTH_EXPLORER_WIKIDATA_URL` | Use another Overpass or Wikidata endpoint |
| `EARTH_EXPLORER_WEB_SEARCH_URL`, `EARTH_EXPLORER_WEB_SEARCH_KEY` | Use another web search, and its key |
| `EARTH_EXPLORER_USER_AGENT` | Identify your app to the online services |
| `EARTH_EXPLORER_HOME` | Keep all data (settings, datasets, documents, sessions) in another folder instead of `.local/`. An absolute path |
| `EARTH_EXPLORER_OLLAMA_URL`, `EARTH_EXPLORER_LM_STUDIO_URL` | Look for Ollama or LM Studio at another URL. Leave empty to turn detection off |

## Development

```bash
npm test
```

The tests start the real backend against local stand-ins for the map services and chat models, so they need no internet connection.

<details>
<summary><b>Run the backend on its own</b></summary>

```bash
cd src/backend
uv run --locked uvicorn earth_explorer.main:app --host 127.0.0.1 --port 8000

curl -X POST http://127.0.0.1:8000/api/query \
  -H 'Content-Type: application/json' \
  -d '{"action": "geocode", "q": "France"}'
```

The response holds the coordinates, the display name and, when available, a GeoJSON shape.

</details>

<details>
<summary><b>Project layout</b></summary>

| Path | Contents |
| --- | --- |
| `src/frontend/main/main.js`, `src/frontend/main/preload.js` | Electron window, security rules and IPC |
| `src/frontend/main/backend-process.js` | Starts, monitors and calls the Python service |
| `src/frontend/renderer/index.html`, `src/frontend/renderer/boot.js`, `src/frontend/renderer/app.js`, `src/frontend/renderer/styles.css` | Globe and chat interface |
| `src/frontend/renderer/commands.js` | The list of chat commands and the input parser |
| `src/frontend/renderer/layout.js` | The views and the chat divider |
| `src/frontend/renderer/panels/model-panel.js` | The Models view |
| `src/frontend/renderer/panels/service-panel.js` | The Services and Tools views |
| `src/frontend/renderer/panels/asset-panel.js`, `src/frontend/renderer/table-view.js` | The Assets view and its tables |
| `src/frontend/renderer/panels/library-panel.js` | The Library view, and the DocLang viewer in it |
| `src/frontend/main/viewer-protocol.js` | Serves the DocLang viewer to the app, from `vendor/doclang-viewer/` only |
| `src/frontend/renderer/viewer/doclang-viewer-config.js`, `src/scripts/fetch-doclang-viewer.sh` | The viewer's settings, and the script that fetches it at a fixed commit |
| `src/frontend/renderer/chart-view.js` | Draws charts |
| `src/frontend/renderer/list-pager.js` | "Show more" below a list, and "New items · Refresh" when it changed |
| `src/frontend/renderer/results.js` | The results on the globe and the list beside it |
| `src/frontend/renderer/hexagons.js` | Groups many results into hexagons |
| `src/backend/earth_explorer/main.py` | Local API |
| `src/backend/earth_explorer/geocoding.py` | Finds places by name |
| `src/backend/earth_explorer/models.py` | Chat models and `models.yaml` |
| `src/backend/earth_explorer/services.py` | Online services and `services.yaml` |
| `src/backend/earth_explorer/tools.py` | The tools for chat models |
| `src/backend/earth_explorer/assets.py` | Saves and reads datasets and documents, so that a crash never leaves half a version |
| `src/backend/earth_explorer/store/` | The catalogue in SQLite: its connections, its tables (`migrations/`), and the trash command |
| `src/backend/earth_explorer/paths.py` | The folders of the data home |
| `src/backend/earth_explorer/documents.py` | Reads web pages safely, converts them with Docling, and reads documents |
| `src/backend/earth_explorer/tables.py` | Reads and writes tables, and runs SQL on them in isolation |
| `src/backend/earth_explorer/editing.py` | The kinds of column, the values that fit them, and edits |
| `src/backend/earth_explorer/charts.py` | Calculates the numbers behind a chart |
| `src/backend/earth_explorer/place_cache.py` | Remembers places and their borders |
| `src/backend/earth_explorer/trace.py` | Reports requests to services, for the session log |
| `src/backend/earth_explorer/settings.py` | Reads and saves the settings files |
| `src/backend/scripts/` | PDF and location extraction tools |
| `src/frontend/main/session-log.js` | Sends the entries of a session to the backend, one after the other |
| `src/backend/earth_explorer/sessions.py` | Writes the session logs, and keeps their index in the catalogue |
| `src/frontend/main/session-recorder.js` | Writes each step of an answer to the session log |
| `src/frontend/renderer/conversation.js` | One session: its chat, answers and memory |
| `src/frontend/renderer/session-menu.js` | The menu to switch between sessions |
| `src/frontend/renderer/session-restore.js` | Rebuilds a session from its log |
| `src/frontend/renderer/panels/session-panel.js` | The Sessions view |
| `src/frontend/renderer/map-view.js` | Changes between the globe and the flat map, and keeps the map sharp |
| `src/frontend/renderer/framing.js` | Decides what the camera shows for each place |
| `tests/frontend/`, `tests/integration/`, `tests/backend/` | Automated tests; the integration tests start the backend, and `tests/backend/` tests it in Python |

</details>

## Credits

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Globe by [CesiumJS](https://cesium.com/platform/cesiumjs/). Search by [Nominatim](https://nominatim.org/), [Open-Meteo](https://open-meteo.com/), [Overpass](https://overpass-api.de/) and [Wikidata](https://www.wikidata.org/). The public services have usage policies ([tiles](https://operations.osmfoundation.org/policies/tiles/), [Nominatim](https://operations.osmfoundation.org/policies/nominatim/)), so use your own endpoints for heavy traffic.
