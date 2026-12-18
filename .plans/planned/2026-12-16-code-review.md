# Earth Explorer: code review and roadmap

Reviewed 2026-12-16 at commit `6231d1a`. All source files were read, the test and audits were run, and the real app was driven through several searches.

Items marked **(verified)** were reproduced or measured. The others come from reading the code.

**Summary:** the base is solid, but place search often goes to the wrong spot. Fix that first, then connect the PDF tools to the globe, then add an LLM gateway. Move the backend to Rust for easier packaging, not for speed.

Contents: [1. Commands](#1-commands-in-the-search-box) · [2. What it does](#2-what-it-does-today) · [3. Short term](#3-short-term-fixes-and-performance) · [4. Medium term](#4-medium-term-features) · [5. Long term](#5-long-term-rust-backend) · [6. Order of work](#6-suggested-order-of-work)

> **Update, 2026-12-16:** slash commands are now in the app: `/go <place>`, `/zoom in`, `/zoom out`, `/home`, `/clear`, `/help` and `/bye` (also `/quit`, `/exit`), with suggestions after typing `/`. Unknown `/` commands show an error instead of searching. Item 4 is done for `/` commands. Items 1, 2, 5 and 6 are done too: distant territories no longer affect the view, "the Sahara" and "the Rhine" are found, and large places without a shape are shown from farther away, and the day/night shading is off. The first version of the LLM gateway (section 4.2) is in: `/model`, `models.yaml`, a Models view with detection of Ollama and LM Studio, a Models panel to add, edit and remove servers and set thinking levels, streamed replies, and the `fly_to` tool. The left side shows the globe, models or log, and the chat can be resized. Sections 1 and 3 describe the app before these changes.

> **Update, 2026-12-17:** the single `fly_to` tool is replaced by six tools that a model can use in several steps: `search_places`, `show_place`, `find_features` (Overpass), `search_wikidata`, `show_markers` and `clear_map`. `/services` and `/tools` show them, with a switch for each. Results appear as dots with a list beside the globe. The chat shows the model's thinking, and each session is saved as a file. On hold: CSV import, to be combined with document ingestion as a service (such as Docling for IBM watsonx).

---

## 1. Commands in the search box

### Available today

There is one action: **find a place and fly to it.** Four ways of typing it do exactly the same thing. Upper and lower case don't matter.

| Type | Example |
| --- | --- |
| `show me <place>` | `show me Paris` |
| `go to <place>` | `go to Tokyo` |
| `fly to <place>` | `fly to Mount Everest` |
| `<place>` | `Switzerland` |

The box accepts 220 characters, and the place name can be up to 200.

### What counts as a place (verified)

| Kind | Example | Result |
| --- | --- | --- |
| City, country, region | `München` | Shape |
| Disambiguated name | `Paris, Texas` | Shape, the Texan Paris |
| River | `Rhine` | Line |
| Mountain | `Mount Everest` | Pin |
| Landmark | `Eiffel Tower` | Shape |
| Street address | `10 Downing Street, London` | Shape |
| Postcode | `8001 Zurich` | Pin |
| Other scripts | `東京` | Shape |
| Coordinates | `48.8584, 2.2945` | Nearest mapped object, not the exact point |

### What doesn't work (verified)

Anything the parser doesn't recognize is searched as a place name, so unsupported commands often fly somewhere random.

| Input | What happens |
| --- | --- |
| `help` | Flies to a hamlet named HELP in Congo |
| `zoom in` | Flies to Zoom, a village in India |
| `clear` | Flies to Clear Creek, Arizona |
| `show me` (no place) | Flies to a beauty business called "Show me" in Paris |
| `go to the Rhine` | Flies to a street in County Meath, Ireland |
| `show me the Sahara` | Flies to Irvine, California |
| `Paris to London` | Flies to a square in Paris |
| `show me Paris and London` | Flies to a pub in London |
| `restaurants in Zurich` | Shows one restaurant outside the city |
| `take me to Paris`, `where is Paris`, `please show me Paris` | Not found |

### Proposed commands

None of these exist yet. They can all work without an LLM.

| Command | Action | Phase |
| --- | --- | --- |
| `help` | List the commands | Short |
| `take me to`, `where is`, `find <place>` | More ways to fly to a place | Short |
| `zoom in`, `zoom out` | Change the zoom | Short |
| `home` | Return to the full globe | Short |
| `clear` | Remove the marker and shape | Short |
| `back` | Return to the previous place | Short |
| `<lat>, <lon>` | Fly to the exact point | Short |
| `show <place> and <place>` | Show several places together | Medium |
| `distance from <a> to <b>` | Measure and draw a line | Medium |
| `save as <name>`, `open <name>` | Bookmarks | Medium |
| `layer satellite`, `layer streets` | Switch the map | Medium |
| `open <pdf>` | Show a document's places | Medium |

To make commands easy to find, add a short command list to the empty chat panel, suggestions when the user types `/`, and up-arrow history. Define commands in one table that drives the parser, `help` and the suggestions, so they can't drift apart. A leading `/` (`/help`) would avoid clashes with real places called Help or Clear.

---

## 2. What it does today

### Desktop app

- **Startup:** Electron opens the window and starts a Python (FastAPI) service on a random local port, protected by a per-launch token.
- **Globe:** CesiumJS shows OpenStreetMap tiles on a smooth globe. There is no terrain, satellite imagery or 3D buildings.
- **"Chat":** a search box, not an AI.
- **Result:** a marker, plus a border or river when available. A newer search replaces an older one.
- **Diagnostics:** a small log panel for startup, map and search messages.

### Geocoding service (`backend/main.py`)

- Asks Nominatim first, then Open-Meteo, which only returns points.
- Validates coordinates and shapes.
- Sends Nominatim at most one request per second and caches up to 256 results for 15 minutes, in memory.
- Endpoints: `GET /health`, `GET /api/geocode`, `POST /api/query` (only the `geocode` action).

### PDF tools (`backend/scripts/`)

- Docling converts a PDF to JSON. GLiNER2, NuExtract2 or GPT-OSS (through LM Studio) then extracts place names to CSV.
- These aren't connected to the globe: the CSV has no coordinates and the app can't open it.

### Already good

- Electron uses sandboxing, context isolation, IPC sender checks and blocked navigation.
- Dependencies are locked and CI actions are pinned.
- The one test passes. `npm audit` and the core Python audit found nothing. The optional PDF libraries were not audited.

---

## 3. Short term: fixes and performance

### App and service

| # | Problem | Fix |
| --- | --- | --- |
| 1 | **"France" lands over Antarctica (verified).** The camera frames every overseas territory (`app.js:236`). Nominatim's bounding box has the same flaw. | Frame the polygon that contains the result's point, or the largest one. |
| 2 | **"the Sahara" and "the Rhine" go to the wrong place (verified).** | Strip a leading "the", and retry with the original text if nothing is found. |
| 3 | **No alternatives are offered.** Only one match is requested (`main.py:117`). | Request about 5 and offer "did you mean". Keep the provider's order: sorting by `importance` would put New York first for "Sahara". |
| 4 | **Unknown commands become place searches (verified).** | Add the command table from section 1. |
| 5 | **Yellow and cyan rings cover the map (verified).** They vanished when globe lighting was turned off. | Set `enableLighting = false` (`app.js:109`) or make it a toggle. |
| 6 | **Large places without a shape get a close-up.** The zoom is fixed at 9 km (`app.js:250`). | Choose the zoom from the place type; `feature_type` is returned but unused. |
| 7 | **Borders have no outline (verified).** Cesium disables outlines on ground-clamped polygons (`app.js:160`). | Draw borders as ground-clamped polylines. |
| 8 | **Names appear in the local language (verified).** Everest is shown in Chinese, Tibetan and Nepali. | Send `Accept-Language` with the user's language. |
| 9 | **The reply waits for the flight (verified).** With the window in the background, it hadn't appeared after 45 s. | Post the reply before flying. |
| 10 | **A crash leaves the Python service running (verified).** | Have the service exit when its parent's pipe closes. |
| 11 | **The service never restarts if it dies.** | Restart it, with a retry limit. |
| 12 | **The fallback is silent.** One "Tokyo" search returned an Open-Meteo pin instead of a shape. It didn't recur, and nothing recorded why. | Log the failure and show the source in the reply. |

### PDF tools

| # | Problem | Fix |
| --- | --- | --- |
| 13 | **A document with a hyperlink URL fails to save (verified)** (`process_pdf_docling.py:21`). | Use `model_dump(mode="json")`. |
| 14 | **Model errors are skipped silently** in the GPT-OSS and NuExtract scripts, so a failed run can look like "0 places found". | Count and report failures, and exit with an error if all fail. |
| 15 | **A JSON list instead of an object stops a run (verified)** in the same two scripts. | Validate the output's shape. |
| 16 | **GPT-OSS gets only 400 tokens,** which its reasoning can use up. Truncated JSON is silently dropped. | Raise the limit, check `finish_reason`, and request structured output. |
| 17 | **Places inside tables are missed (verified).** Only captions are read. | Read the table cells. |
| 18 | **GLiNER2's `start`, `end` and `score` are never requested,** so the columns stay empty. | Pass `include_spans` and `include_confidence`, and read the returned field names. |
| 19 | **NuExtract runs code from an unpinned model repository.** | Pin a revision. |
| 20 | **Install hints are wrong.** Error messages and examples omit `--group documents`. | Correct them. |

### Performance

**Simplify shapes.** This is the biggest win (measured):

| Place | Size today | Simplified (0.005°) | Points today | Simplified |
| --- | --- | --- | --- | --- |
| France | 2,675 kB | 114 kB | 113,487 | 4,521 |
| Canada | 809 kB | 34 kB | 32,544 | 1,375 |
| Rhine | 183 kB | 13 kB | 8,044 | 531 |
| Paris | 23 kB | 1 kB | 994 | 20 |

Validating France drops from 80 ms to 3 ms. Paris becomes too coarse at this setting, so scale the tolerance to the size of the place.

- **Check the cache before taking the lock** (`main.py:107`). A cached result waited 5.95 s behind a slow lookup (measured).
- **Cancel outdated searches.** They still use the one-per-second quota: six quick searches took 5 s (measured).
- **Render only on change** with Cesium's `requestRenderMode`. The globe redraws constantly, at about 125 fps when idle (measured).
- **Save the cache to disk** with SQLite, so it survives restarts.

### Code health

- Move the helpers copied across the three extraction scripts into one module.
- Add Python unit tests, parser tests, and a UI test for the France case.
- Add linting for JavaScript and Python.
- Choose a license; the repository has none.

---

## 4. Medium term: features

### 4.1 Connect PDFs to the globe

This is the most distinctive feature, so do it first.

1. Drop a PDF on the app.
2. Extract and geocode its places in the background.
3. Show pins that link back to the page and quote.

Public Nominatim isn't suited to bulk lookups. Use a local GeoNames database or your own server.

### 4.2 LLM gateway

- **One provider interface** in the backend, using the OpenAI-compatible format. It covers LM Studio, Ollama, vLLM and LiteLLM, which can route to Claude and other hosted models.
- **A few validated tools:** `search_place`, `fly_to`, `draw_shape`, `add_layer`, `measure`, `query_documents`.
- **Coordinates always come from the geocoder,** never from the model.
- **Simple commands skip the LLM,** so they stay instant and work without one.
- **Privacy:** store keys with Electron `safeStorage`, and ask before sending document text to a hosted model.

This would enable requests like "compare the Rhine and the Danube" or "show the oil fields mentioned in this report".

### 4.3 Visualization options

| Option | Best for | Verdict |
| --- | --- | --- |
| CesiumJS with more layers | Terrain, satellite, 3D buildings, time | **Keep as the base** |
| MapLibre GL | Sharp vector maps, styling, lighter weight | Best alternative if 3D terrain matters less |
| deck.gl | Heatmaps, arcs, very large datasets | Add when data volume needs it |
| PMTiles | Offline maps from one file | Good for offline use and less reliance on OSM's servers |

### 4.4 Everyday features

Search history, bookmarks, several places at once, distance measuring, GeoJSON/KML import and export, and a signed installer.

---

## 5. Long term: Rust backend

**Goal: one small binary, with no uv or Python needed for the core app.** Don't expect a big speed gain: network time dominates lookups, and simplifying shapes already removes most of the processing cost.

| Part | Rust choice |
| --- | --- |
| API | `axum`, `tokio` |
| Provider calls and rate limits | `reqwest`, `governor` |
| Shapes | `geo`, `geojson` |
| Cache and place index | `rusqlite` with FTS5 and R*Tree |
| LLM gateway | `reqwest` with streaming, behind a provider trait |

1. **Lock down the API** with an OpenAPI spec and contract tests that run against either backend.
2. **Port geocoding.** It is only 229 lines. Keep the port and token handshake so Electron barely changes.
3. **Run both in CI,** then switch the default and remove FastAPI.
4. **Move the cache, place index and LLM gateway** to Rust.
5. **Keep Docling and the ML models in Python** as an optional worker. Rewriting them is a lot of work for little gain.
6. **Consider Tauri last.** The app would shrink, but Cesium would run in each system's own web view, so prototype it first.

---

## 6. Suggested order of work

1. **Correct results:** items 1, 2, 5 and 6 are done. Still to do: shape simplification.
2. **Commands:** slash commands are done. Still to do: `/back`, exact coordinates and more phrasings, then "did you mean" (item 3).
3. **Reliability:** items 7 to 12, the cache lock, and tests.
4. **PDF tools:** items 13 to 20.
5. **PDFs on the globe,** then the LLM gateway.
6. **Rust,** once the API has settled.
