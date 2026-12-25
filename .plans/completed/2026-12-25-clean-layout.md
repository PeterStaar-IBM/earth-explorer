# A clean code and data layout, before new features

25 December 2026 · Plan, **version 2** · **Done** (all 8 steps, 25 December 2026; see [How each step was executed](#how-each-step-was-executed)) · [Astra's review of version 1](../planned/2026-12-25-clean-layout-review-by-astra.md)

[Post-implementation review by Astra](#9-post-implementation-review-by-astra) · Reviewed by Claude, results in [§9.5](#95-results-of-claudes-review)

**Goal:** before `/library add`, `/jobs` and the ontology, move the app to a clean layout:

1. **All source code in `src/`:** `src/frontend/` and `src/backend/`. At the top stay only `launch.sh` and what the tools need there (`package.json`, `package-lock.json`, `.node-version`, `README.md`, `docs/`, `tests/`).
2. **All data in `.local/`:** documents, tables, map shapes, sessions, settings, caches and the SQL databases.
3. **All metadata in SQLite.** Each lookup is one indexed query ("which file is version 2 of asset 08ea0d35?", "is this URL already in the library?", "which sessions used this table?"). The app never walks folders to find something. The data stays in files (Parquet, DCLX, GeoJSON, session logs), and SQLite has their paths.
4. **Documentation in `docs/`**, with every SQL table, checked by tests.

## Changes from version 1

| Change | Why |
| --- | --- |
| **No migration of old data.** The old `assets/` and `sessions/` move unchanged to `.local/_legacy/2026-12-25/`. The new app starts with an empty library. (Decision, 25 December.) | No migrator, no parity exporter, no activation states: the largest risk of version 1 is gone. The old data stays on disk, and can be read by hand or imported later. |
| The settings (`models.yaml`, `services.yaml`) are **moved**, not left behind | They are settings, not data. Their format does not change. |
| **Map areas:** the searchable facts of each area (name, OpenStreetMap id, Wikidata id, bounding box, and the file of its GeoJSON) are rows in SQL. `areas.json.gz` stays as GeoJSON, and the map uses it as it is. (Decision, 25 December.) | Astra's second option. |
| `.local/` and the legacy folder are in `.gitignore` **in the first commit**, before any copy exists | Astra §2B: `.local/config/models.yaml` was not ignored. |
| New table `storage_operations`: a small journal for "write files, rename, commit" | Astra §2D: a crash between rename and commit; no scan at start. |
| Session links keep **every event**, with a sequence number | Astra §2C: 40 asset events, but only 39 distinct combinations. |
| Search keys in typed tables, with a lookup digest | Astra §3: the key is a JSON string today (`tools.py:425`). |
| Recipes keep `from_version` and the title of each input | Astra §3. |
| Paging comes with a lookup by reference | Astra §4: `library-panel.js:274` finds a link only in the loaded list. |
| Electron's own data stays where it is; `tools.py` is split later; the JS session recorder stays as an adapter at first; the ontology goes into the same `catalogue.sqlite` | Astra's answers to the 7 questions of version 1. |
| Tests in `tests/frontend`, `tests/backend` **and `tests/integration`** (the 4 test files that start Python) | Astra §1, question 3. |

---

## Changes while building step 3

| Change | Why |
| --- | --- |
| The rows of a version are recorded before the rename, with the version `pending` (§4.3). | Recovery after a crash after the rename needs the columns and areas, which exist only in the rows. |
| `searches.sparql` became `query_text`. | It holds what was sent to any service: Overpass QL too. |
| The explanation of year columns is `table_versions.years_note`, not a note on each column. | It is one sentence for all year columns, as the model gets it. |
| `trash_moves.whole_asset` instead of an empty `number`. | Restore needs the number also when the whole folder moved. |
| The session tables come in migration 0002, with step 4. | An applied migration must not change; the session tables are not final before step 4. |
| A command lists and restores the trash. | Moving a folder back by hand no longer restores it. |

## Changes while building step 4

| Change | Why |
| --- | --- |
| The session endpoints are `POST /api/sessions/append`, `hold`, `close`, `read`, `data`, `show`, with the file or the id in the body, and `GET /api/sessions`. | Like the other endpoints of the backend; the page knows a saved session by its file, and an old log has no id. |
| One indexer reads each log from `indexed_bytes` to its end, for a new line and at start. | The index always agrees with the log, also when a transaction failed after its line was written. |
| A log from before sessions had an id gets `file:<name>` as its `session_id`; the API shows no id for it. | The key can't be empty. |
| `sessions` has `title_source` (question, go, commands). | The summary can change with each entry without reading the log again: a question comes first, then a `/go`, then the commands. |
| The list is in the order of the start, as before, not of the last change. | The Sessions view stays the same. |
| The backend adds the sessions of each asset to `/api/assets` and `/api/library`. `withSessions` in `main.js` is gone already in this step. | It read every log for each list. |
| At quit, the app waits for the writes of its sessions, for at most 3 seconds, before it stops the backend. | The last entries of an answer, such as "stopped", come at quit. |

## Changes while building step 5

| Change | Why |
| --- | --- |
| The pages are `GET /api/assets`, `/api/library` and `/api/sessions` with `cursor` and `limit`; the kind is the address, not a parameter. Lookup is `GET /api/assets/by-reference/<ref>?kind=`. | The kinds already had their own addresses; a reference alone doesn't say if a table or a document is wanted. |
| The total count and size come only with the first page. | They are the only part that grows with the number of assets (16.5 ms of the first page with 20,000 assets). |
| Each page has the sessions of its own assets, not only an opened asset. | The cards show "Used in"; for 50 assets it is one indexed query. |
| The revision of the assets list is the number of finished storage operations and the time of the last one; of the sessions list, the number of sessions and the last change. | No extra table or trigger is needed. |

**Measured on this Mac** (median of 20): first page 1.3 ms with 1,000 assets and 16.5 ms with 20,000; any later page under 1 ms; lookup by reference 0.3 ms.

## Changes while building step 6

| Change | Why |
| --- | --- |
| A new `docs/guide.md` has the use of the app: chat models, tables, the library, sessions and the PDF tools. | The short README had no place for them, and §6 had no document for them. |
| The model settings are in `guide.md` (chat models), not in `services.md`. | You change them in `/model`, next to the rest of the chat model text. |
| The doc tests also check every index (`database.md`), service and `EARTH_EXPLORER_…` variable (`services.md` or `development.md`), every file of `src/` (`code.md`), every IPC channel of `preload.js`, and the links and anchors between the documents. | The same kind of drift as the tables and routes. The index test found one index that was missing. |
| The tests are `tests/backend/test_docs.py` and `tests/frontend/docs.test.js`. | Tables, routes, tools and services are read from Python; commands and channels from JavaScript. |
| The old README text "each dataset is a folder with an `asset.json`" is corrected. | There is no `asset.json` since step 3. |


## Release check (step 7)

In the real app, on a new data home with only `models.yaml` (the local Ollama model), on 25 December 2026:

| Check | Result |
| --- | --- |
| Start with an empty home | Pass: folders 700, catalogue 600, all lists empty |
| Search and save tables | Pass: `find_features` saved 63 airports; `query_tables` saved 11; New table and an edit made versions 1 and 2 |
| Read a web page | Pass: "Eocene" converted in 3.4 s, opened in the viewer, 6 tables; one saved as a table |
| Trash and restore | Pass: a version and a whole table to the trash, both restored with the command in `data.md` |
| Stop the backend during a save, start again | Pass: `kill -9` when the web page file was half written in `staging/`; at start the operation was `abandoned`, the file in `trash/…/unfinished_…`, nothing half saved in the lists |
| Resume a conversation | Pass: Continue, then a follow-up question; the model used the table from before the restart |
| Open a link outside the first page | Pass: with 59 tables, "Open table" in the continued session opened the 59th |
| Copy `.local/` and open it with `EARTH_EXPLORER_HOME` | Pass: a copy in a folder with a space; tables, rows, documents and the session read; no file names the old folder |

What the check found, and fixed:

| Problem | Fix |
| --- | --- |
| The trash command in the docs failed from the top folder (`No module named 'earth_explorer'`) | `uv run --directory src/backend …`; a test runs the command as `data.md` writes it |
| With a dead backend, the app didn't quit: the window closed, but the quit never finished | The second `app.quit()` runs on the next turn (`setImmediate`). Checked by hand: Electron is not in the tests |
| When the backend died, the window said "fetch failed", and later "Run npm run setup" | "The Earth Explorer backend stopped. Quit Earth Explorer and start it again."; an integration test kills the backend |
| `trash` printed nothing for an empty trash | "Nothing in the trash can be restored." |

## How each step was executed

**The way of working, for every step:**

1. Build the step, and record each change to the plan, with its reason, in a table "Changes while building step N".
2. Run all tests (`node --test`, which also runs the Python tests). Add tests for the new parts; for a crash test, also check that it fails when the recovery is turned off.
3. Check the step in the real app, driven through the Chrome debugging port, with screenshots. Do this on a scratch data home in the scratchpad, not on your data, unless the step moves your data.
4. Update the README and, from step 6, the documents in `docs/`, in the same commit.
5. Commit when you approve it (`git commit -s`), without the Astra reviews or `.references/`. Push only when you ask.

| Step | Commits | What was done | How it was checked |
| --- | --- | --- | --- |
| **0. Prepare** | `db21958` | `.gitignore`: `/.local/`, `/.local-*/`, `/_legacy/`. A list of the test names before the move | `git check-ignore` on made-up paths, also the SQLite WAL files |
| **1. Move the code** | `db21958` | `git mv` of the code into `src/frontend/main/`, `src/frontend/renderer/`, `src/backend/` and `src/scripts/`; of the tests into `tests/frontend/` and `tests/integration/`. Paths in `package.json`, `launch.sh`, the scripts and the tests updated. The data stayed where it was | The same test names as before, all passing; the app started and searched |
| **2. Paths and `.local/`** | `78638ae`, `3e6c2ef` | `paths.py` is the only module that knows the folders; `EARTH_EXPLORER_HOME`; `app.lock`; folders 700 and files 600; settings in `.local/config/`. `move-legacy-data.sh` moved your old data to `.local/_legacy/2026-12-25/`. `models.yaml` and `services.yaml` are ignored in any folder; examples in `docs/config/` | Tests on a temporary home; a second backend on the same home refused; your settings worked from their new place |
| **3. Catalogue** | `97387c1` | `store/database.py` (one writer thread, WAL, migrations with checksums, backups); migration `0001_catalogue.sql`; `AssetStore` on SQL with the 4 save steps (reserve, stage, place, publish) and recovery at start; no `asset.json`; the trash command | 22 store tests: all 8 origins, two saves of the same search at the same time, and 5 crash tests at each step (all 5 fail without recovery). In the app: a new table and a web page, then the SQL facts checked; trash and the command |
| **4. Sessions** | `0e27fb4` | Migration `0002_sessions.sql`; `sessions.py` writes the logs (data file, line with fsync, then the index) and indexes them; `session-log.js` became a thin adapter; the app waits at most 3 s at quit for the writes | 11 session tests: catch-up, a cut-off last line, an old log without id, a request sent twice. In the app: `/go Livigno`, quit, and the index had the same size as the file |
| **5. Pages** | `396fe36` | `store/pages.py` (keyset pages of 50, cursors with the revision of the list); `GET /api/assets/by-reference/…`; `list-pager.js` ("Show more", "New items · Refresh"); `list_assets` reads only pages | 7 paging tests, also that the query uses its index without sorting. Measured: first page 16.5 ms with 20,000 assets, later pages under 1 ms. In the app: 60 tables; Show more; a link to item 51; Refresh |
| **6. Docs** | `bc15050` | 12 documents in `docs/` and a short README. Doc tests compare the documents with the code: tables, columns, indexes, routes, IPC channels, commands, tools, services, variables, files, links | The doc tests found one missing index. Each fact checked against the code or a real log. Between steps 6 and 7, at your request: `launch.sh` offers to close another app on the same data (`878a425`) |
| **7. Release check** | `6ebec10`, `49f2270`, `ac1663d` | The 8 checks of [Release check (step 7)](#release-check-step-7) in the real app, on an empty home with the local Ollama model; 4 fixes. Then, at your request, the documentation site (MkDocs Material, GitHub Pages) and the update of 5 Python packages with security advisories | All 8 checks pass; all 36 tests pass; both audits clean; the strict site build and its menu test pass |

**What stays for later, by decision:** `tools.py` is split later; the session recorder stays a thin adapter in Electron; the Python tests use `unittest`; the temporary Docling sources stay until docling #6042 and docling-core #1184 are released; move from Material for MkDocs to Zensical before 5 May 2027; your old data stays in `.local/_legacy/2026-12-25/` and is not imported.

## 1. What there is now

(Inventory of 25 December 2026; version 1 §1 has the details.)

- **Code:** 23 JavaScript files and `index.html` at the top; the Python backend in `backend/` (package name `backend`); two shell scripts in `scripts/`; 12 test files.
- **Data in 6 places:** `assets/<uuid>/asset.json` + `v<N>/` (25 assets, 28 versions: 17 Parquet, 17 `areas.json.gz`, 11 DCLX), `assets/places.sqlite`, `sessions/` (10 logs + 4 in `_legacy/`, written by Electron), `models.yaml` and `services.yaml` at the top, and Electron's profile in `~/Library/Application Support/earth-explorer/`.
- **Problems:** each lookup reads every `asset.json` (`assets.py:97–110`); each list reads all session logs (`main.js:153`); lists are not paged; two processes own data; code, keys and data are mixed at the top; no documentation of data or SQL.

---

## 2. The code in `src/`

```
launch.sh  package.json  package-lock.json  .node-version  README.md
docs/                               documentation (§6)
src/
  frontend/
    main/                           Electron main process (Node)
      main.js  preload.js  backend-process.js  viewer-protocol.js
      session-log.js  session-recorder.js        (until step 4 makes them an adapter)
    renderer/                       the page
      index.html  styles.css  boot.js  app.js  layout.js  commands.js  conversation.js
      framing.js  map-view.js  hexagons.js  results.js  chart-view.js  table-view.js
      session-menu.js  session-restore.js
      panels/   model-panel.js  service-panel.js  session-panel.js  asset-panel.js  library-panel.js
      viewer/   doclang-viewer-config.js
  backend/
    pyproject.toml  uv.lock  .python-version
    earth_explorer/                 the Python package (was backend/)
      __init__.py  main.py  settings.py  paths.py  trace.py
      assets.py  documents.py  tables.py  editing.py  charts.py
      tools.py  models.py  services.py  geocoding.py  place_cache.py
      store/                        (step 3) catalogue.py, operations.py, sessions.py, migrations/0001_….sql
    scripts/                        process_pdf_docling.py, extract_locations_*.py
  scripts/                          setup.sh, fetch-doclang-viewer.sh, move-legacy-data.sh
tests/
  frontend/      tests of renderer code, in Node
  backend/       tests of backend code without a running backend (pytest, later)
  integration/   the tests that start the Python backend
vendor/doclang-viewer/              fetched, not tracked, not our code
node_modules/                       npm (stays at the top: Electron and index.html load Cesium from it)
```

**Rules of the move (step 1):**
- `git mv` for every file, so `git log --follow` works.
- The Python package becomes `earth_explorer`, a real package of the project `src/backend` (build backend and package discovery in `pyproject.toml`, SQL migrations as package data). The backend starts with `uv run --project src/backend python -m earth_explorer.main`, from any folder.
- **Code paths and data paths are separate.** Paths to code and resources (the page, preload, viewer, Cesium in `node_modules`) come from the repository root, found once. Paths to data come only from `paths.py` (step 2). Places to change, found by Astra and checked: `main.js:13–15` and `:188`, `viewer-protocol.js:9`, `index.html` (Cesium stylesheet, 17 scripts), `boot.js:55–60` (Cesium and `app.js` loaded at run time), both shell scripts (they go one folder up), `backend-process.js` (start command and working folder), `package.json` (`main`), `.github/workflows/checks.yml`, `launch.sh`.
- No change of behaviour. The data stays where it is in this step.
- **Check:** the same test names before and after (a list made in step 0); all tests pass; the app starts, shows the globe, a search, a table, a chart, the Library with the viewer, an old session.

---

## 3. The data in `.local/`

```
.local/                             mode 700, ignored by git
  config/   models.yaml  services.yaml              mode 600 (API keys); format unchanged
  db/       catalogue.sqlite                         all metadata (§4)
            cache.sqlite                             what can be fetched again (places)
  assets/   <uuid>/v<N>/data.parquet                 table data
            <uuid>/v<N>/areas.json.gz                map shapes (GeoJSON), as now
            <uuid>/v<N>/document.dclx                documents
  sessions/ <time>.jsonl  <time>.data/<N>.json.gz    as now
  staging/  <operation>/                             files being written (§4.3)
  trash/    <time>/…                                 what you deleted; the app never deletes
  backups/  catalogue-<time>.sqlite                  before each schema migration
  logs/     backend.log
  _legacy/2026-12-25/  assets/  sessions/            the old data, not used by the app
  app.lock                                           held by the backend while it runs
```

**Rules:**
- **One root:** `.local/` in the repository, or `EARTH_EXPLORER_HOME` (an absolute path). It is resolved once, at launch, by Electron, and given to the backend. `paths.py` is the only module that knows the folders below it. The four old variables (`EARTH_EXPLORER_ASSETS_DIR`, `_SESSIONS_DIR`, `_MODELS_FILE`, `_SERVICES_FILE`) go; tests set `EARTH_EXPLORER_HOME` to a new temporary folder for each test process.
- **Only the backend writes in `.local/`.** Electron's profile stays in its usual place (Astra, question 4).
- **One backend for each home:** the backend holds `app.lock` (an OS lock with `fcntl.flock`). A second backend on the same home stops with a clear message.
- **Metadata in SQLite, data in files.** No `asset.json`. A path in SQLite is relative to `.local/`, so the folder can be moved or copied.
- **Files of a version never change.** A change is a new version.
- **Private:** folders 700, files 600, from the start. Paths that the app manages must be below the root; a source path of a document (later) is only a record, never written to.

**The old data (one time, step 2):** `src/scripts/move-legacy-data.sh` moves `assets/` and `sessions/` (with its `_legacy/`) to `.local/_legacy/2026-12-25/`, and `models.yaml`, `services.yaml` to `.local/config/`. It refuses to overwrite anything, and it moves; it never deletes. After it, the app starts with an empty library and no sessions. When the app finds an `assets/` or `sessions/` folder at the top again, it shows: "Old data in ./assets is not used. See docs/data.md."

**The empty catalogue:** at start, if `catalogue.sqlite` does not exist, the backend makes it and applies all migrations. If it exists, it checks the schema version: an older one is migrated (after a backup), a newer one stops the backend ("This data needs a newer Earth Explorer").

---

## 4. The SQL tables

### 4.1 Rules

- `catalogue.sqlite` for all metadata (also the jobs and the ontology later); `cache.sqlite` for caches, which can be moved to the trash without loss.
- `STRICT` tables (SQLite 3.54 in the backend; `STRICT` needs 3.37). `PRAGMA foreign_keys = ON` and `busy_timeout = 5000` on every connection, WAL.
- **One writer:** one write connection in the backend, used by one thread (an executor with one worker), so writes from the async request loop and from threads never compete. Reads use their own connections.
- **Typed columns, no JSON columns** for metadata. The map shapes and the session logs are data files, not metadata.
- Times: ISO 8601 UTC with milliseconds (`2026-12-25T07:41:56.123Z`), so that text order is time order.
- **Version key:** `(asset_id, number)` everywhere, with composite foreign keys. The short reference stays `08ea0d35_v1`; the first 8 characters of an asset id are unique (index), also for assets in the trash.
- **Migrations:** numbered SQL files in `earth_explorer/store/migrations/`, each in one transaction, recorded in `schema_migrations` with a checksum. A changed migration that was already applied stops the backend.
- The API keeps today's words: `table` in SQL is `structured` in the API, `document` is `unstructured`.

### 4.2 Tables of migration 0001

**Catalogue**

| Table | Columns (key **bold**) | One row is · indexes |
| --- | --- | --- |
| `schema_migrations` | **`number`**, `name`, `checksum`, `applied` | an applied migration |
| `assets` | **`asset_id`**, `kind` (`table`, `document`), `title`, `created`, `updated`, `license`, `origin_type`, `origin_key`, `last_number` (highest number given), `current_number` (the live version shown), `state` (`live`, `trash`) | an asset · `(kind, state, updated DESC, asset_id DESC)` for pages; unique `substr(asset_id,1,8)`; unique `(kind, origin_key) WHERE state = 'live' AND origin_key IS NOT NULL` |
| `versions` | **`asset_id, number`**, `created`, `title`, `folder`, `bytes`, `state` (`pending`, `live`, `trash`, `quarantined`) | a version |
| `files` | **`asset_id, number, name`**, `role` (`data`, `areas`, `document`), `bytes`, `sha256` | a file of a version · `(sha256)` |
| `storage_operations` | **`operation_id`**, `action` (`publish`, `trash`, `restore`), `asset_id`, `number`, `source_folder`, `target_folder`, `state` (`reserved`, `staged`, `committed`, `abandoned`, `quarantined`), `created`, `updated` | one change of files · `(state)` for the check at start |
| `trash_moves` | **`move_id`**, `asset_id`, `number`, `whole_asset` (0/1), `moved`, `from_folder`, `to_folder`, `restored` | a move to the trash |

**Tables (structured assets)**

| Table | Columns | One row is |
| --- | --- | --- |
| `table_versions` | **`asset_id, number`**, `rows`, `what`, `source`, `found`, `years_note` | the facts of a table version |
| `table_columns` | **`asset_id, number, ordinal`**, `name`, `type`, `role`, `kind`, `filled` | a column |
| `column_options` | **`asset_id, number, column_ordinal, ordinal`**, `label` | a choice of a column of kind "choice" |
| `searches` | **`asset_id, number`**, `provider` (`overpass`, `wikidata_kind`, `sparql`), `service_url`, `lookup_digest` (SHA-256 of the canonical request, with a format number), `kind_text`, `query_text` (the Overpass QL or SPARQL that was sent), `around_lat`, `around_lon`, `around_km`, `circle_label` | how a table was found · `(lookup_digest)` replaces `find(json.dumps(query))` |
| `search_tags` | **`asset_id, number, ordinal`**, `key`, `value` | an OpenStreetMap tag of an Overpass search |
| `search_kinds` | **`asset_id, number, ordinal`**, `wikidata_id`, `label`, `description`, `used` (0/1) | a Wikidata kind that was found, and the one used |
| `areas` | **`asset_id, number, ordinal`**, `name`, `osm_type`, `osm_id`, `wikidata_id`, `south`, `west`, `north`, `east`, `found`, `geojson_file`, `geojson_index` | an area of a search: its facts, and where its GeoJSON is (`areas.json.gz`, the feature at that index) · `(osm_type, osm_id)`, `(wikidata_id)` |
| `recipes` | **`asset_id, number`**, `type` (`derived`, `edited`, `copy`, `extracted`, `app`, `chat`), `sql`, `from_number`, `table_number` | how a table was made |
| `recipe_inputs` | **`asset_id, number, ordinal`**, `input_asset_id`, `input_number`, `input_title` (at the time) | an input of a recipe; the input may be in the trash or gone |

**Documents**

| Table | Columns | One row is |
| --- | --- | --- |
| `document_versions` | **`asset_id, number`**, `format`, `pages`, `texts`, `tables` | the facts of a document version |
| `acquisitions` | **`acquisition_id`**, `asset_id`, `number`, `source_kind` (`web`, `file`), `locator` (URL or path as given), `final_url`, `original_sha256`, `bytes`, `retrieved` | where the original came from, and when · `(source_kind, locator)`, `(original_sha256)` |
| `conversions` | **`asset_id, number`**, `converter`, `docling`, `docling_core`, `endpoint`, `status` (`success`, `partial`) | how it was converted |

**Sessions** (migration 0002, in step 4)

| Table | Columns | One row is |
| --- | --- | --- |
| `sessions` | **`session_id`**, `file`, `title`, `created`, `updated`, `model`, `entries`, `indexed_bytes` (how far the log is in SQL) | a session · `(updated DESC, session_id DESC)` |
| `session_asset_events` | **`session_id, seq`**, `asset_id`, `number`, `action` (`created`, `updated`, `reused`, `used`, `shown`, `attached`, `detached`), `time` | every asset event of a session · `(asset_id, number, session_id)`; "which sessions use this" is a `DISTINCT` on it |

**Cache (`cache.sqlite`)**

| Table | Columns | One row is |
| --- | --- | --- |
| `places` | **`key`**, `saved`, `results` (BLOB) | a geocoding answer, as now |

**Later, in the same `catalogue.sqlite` and the same `docs/database.md`:** `jobs` and `job_items` (library plan), the ontology tables (ontology plan), with foreign keys to `versions`.

**Fixtures:** the real data has only 2 of the 8 origin types. Step 3 makes test assets of all 8 (search by tags, by area and around a point; Wikidata kind; SPARQL with a year column; derived; edited with choices; copy; extracted from a document; made in the app; made in the chat), and a test that writes each one and reads back the same API answer.

### 4.3 Writing a version (`storage_operations`)

1. **Reserve** (short transaction): a new `operation_id`, the next `number` of the asset (`last_number + 1`), state `reserved`.
2. **Stage**: write the files in `.local/staging/<operation_id>/`, compute size and SHA-256, `fsync`. Then, in one transaction, all rows of the version (`assets` for a new asset, `versions` with state `pending`, `files`, the kind's tables). State `staged`.
3. **Place:** rename `staging/<operation_id>/` to `assets/<uuid>/v<N>/`; it must not exist.
4. **Publish** (short transaction): the version becomes `live`, `assets.current_number` and `updated` follow, state `committed`.

The rows are recorded before the rename (step 2), not after it: after a crash, the columns and areas of a version exist only in the rows, so without them a renamed folder can't become a version.

**At start**, only the operations not finished are read (index on `state`): `reserved` → the staging folder goes to the trash, state `abandoned`; `staged` → if the files in the target, or else in the staging folder, have the recorded sizes and SHA-256, place and publish them; else move them to the trash and mark the version and the operation `quarantined`. No folder is ever read to *create* an asset. Trash and restore are operations too: their only change of files is one rename, so at start it either happened (commit the rows) or not (`abandoned`). Restore is a command for now (`python -m earth_explorer.store trash`, `… restore <id>`, with the app closed); a view in the app comes later.

### 4.4 Reading

- `AssetStore` keeps its methods (`find`, `resolve`, `add`, `add_document`, `move_to_trash`, `overview`, …), so `tools.py` and `main.py` change little. Inside it uses SQL.
- **Pages:** `GET /api/assets?kind=&cursor=&limit=`, `GET /api/library?…`, `GET /api/sessions?…`: 50 rows by default, at most 100; keyset paging on the index; one more row is read to know if there is a next page; the cursor holds the sort, the filters and the last row; `has_more` and an optional total.
- **When the list changes while you page** (a new table is saved): the cursor holds the list's revision. If it changed, the view keeps what it shows and offers "New items · Refresh".
- **Lookup by reference:** `GET /api/assets/by-reference/08ea0d35_v1`. A link in the chat opens the item without the list (`library-panel.js:274`, `asset-panel.js`).
- The sessions of an asset come from `session_asset_events` only when you open the asset. `withSessions` (`main.js:153`) goes.

---

## 5. Sessions in the backend

The backend owns the session logs and their index. In this release, `session-log.js` and `session-recorder.js` in Electron main stay as a thin adapter: they keep their IPC calls (`session:create`, `open`, `write`, `hold`, `list`, `data`, `show`) and send each call to the backend.

| Contract | Backend endpoint |
| --- | --- |
| create | `POST /api/sessions` → id and file |
| append (with large data) | `POST /api/sessions/<id>/entries` with a request id; the same request id again gives the same answer |
| hold (an entry that is written only if more follows) | `POST /api/sessions/<id>/hold` |
| list | `GET /api/sessions?cursor=&limit=` |
| read, data, show | `GET /api/sessions/<id>`, `GET /api/sessions/<id>/data/<n>` |

**Order of writing:** (1) the `.data/<n>.json.gz` file, new, never over an old one; (2) the line in the `.jsonl` file, `fsync`; (3) one transaction: `sessions` (updated, entries, `indexed_bytes`) and the `session_asset_events` of that line. The answer goes back only after (3). **At start:** for each session whose file is longer than `indexed_bytes`, the complete lines after it are read and put in SQL; an incomplete last line is kept in `<time>.jsonl.damaged-<n>` and reported. Writes to one session are in order (one queue for each session).

Kept as now: entries that are held until more follows, files made only at the first real entry, compressed data, file names by second, limits, and the order of the recorder. Tested: stop, close, continue, tools that stream, two sessions at the same time, the backend stopping in the middle.

---

## 6. Documentation in `docs/`

```
docs/
  README.md          index
  architecture.md    the processes and how they talk (IPC, HTTP with token, viewer protocol); the storage decision
  code.md            every folder and file of src/
  data.md            .local/ layout, what is metadata and what is data, backups, trash, _legacy, recovery
  database.md        every SQL table: columns, keys, indexes, who writes, who reads, example queries; migrations
  api.md             HTTP endpoints and IPC calls
  commands.md        slash commands
  tools.md           model tools
  services.md        online services, settings, keys
  sessions.md        the session log format
  setup.md           setup, optional groups, EARTH_EXPLORER_HOME
  development.md     tests, how to add a migration, a command, a tool
  images/switzerland.jpg
```

- `README.md` at the top becomes short, with links.
- **Tests keep the docs correct:** every table and column (from `sqlite_master` and `pragma_table_info`) must be in `database.md`; every HTTP route (from FastAPI) in `api.md`; every IPC channel (from `main.js`) in `api.md`; every slash command (from `commands.js`) in `commands.md`; every tool in `tools.md`. The reasons and the recovery steps are written by hand.
- Each step updates its part of `docs/` in the same commit.

---

## 7. Steps

| Step | Contents | Check |
| --- | --- | --- |
| **0. Prepare** (done 25 Dec) | `.gitignore`: `/.local/`, `/.local-*/`, `/_legacy/`; a test that these paths and WAL files are ignored. A list of the test names. | `git check-ignore` on synthetic paths |
| **1. Move the code** (done 25 Dec, `db21958`) | §2. Data unchanged. | Same test names; all tests pass; app smoke test |
| **2. Paths and `.local/`** (done 25 Dec) | `paths.py`, `EARTH_EXPLORER_HOME`, `app.lock`, private modes, `move-legacy-data.sh`; settings to `.local/config/`; data still in files as now, but in `.local/` | Tests on a temporary home; a second backend refused |
| **3. Catalogue** (done 25 Dec) | §4: migrations, write connection, `storage_operations`, `AssetStore` on SQL, no `asset.json`, `places` to `cache.sqlite`, fixtures of all 8 origins | Crash tests on both sides of rename and commit; two saves of the same search at the same time; all tool tests |
| **4. Sessions** (done 25 Dec) | §5 | Replay and crash tests; an old-format session file in a test |
| **5. Pages** (done 25 Dec) | §4.4 in API, IPC, panels and `list_assets` | Link to item 51 opens; 1,000 and 20,000 fake assets: backend page < 100 ms (measured on this Mac) |
| **6. Docs** (done 25 Dec) | §6 | Doc tests pass |
| **7. Release check** (done 25 Dec) | Start with an empty home; search and save tables; read a web page; trash and restore; stop the backend during a save, start again; resume a conversation; open a link outside the first page; copy `.local/` to another folder and open it with `EARTH_EXPLORER_HOME` | All pass |

The old data moves to `_legacy` in step 2. After step 7, the library plan (jobs and imports) and the ontology plan build on this.

## 8. Effect on the other plans

| Plan | Change |
| --- | --- |
| [Library add](../planned/2026-12-25-library-add.md) v3 | Jobs in `catalogue.sqlite`; staging in `.local/staging/`; the process lock (`app.lock`, one app for each data home) and the lookups by key and SHA-256 are done here. **Not done here:** the store-lock change of its §6.3 (convert outside the lock): `add_document` still holds the store lock while Docling converts (§9, S1); `acquisitions` and `conversions` are already in migration 0001. |
| [Ontology v2](../planned/2026-12-24-ontology-v2.md) | Its tables go into `catalogue.sqlite`, with foreign keys to `versions`. Its first fill (54 entities from today's data) starts from an empty library, or from data imported again. |
| [Assets](../planned/2026-12-17-assets.md) | "Folders are the truth" (17 December) is replaced by "SQLite is the truth for metadata; files hold the data". |

---

## 9. Post-implementation review by Astra

25 December 2026 · Reviewed commit `87ddffd` · **Reviewed by Claude** on 25 December 2026: results and fixes in [§9.5](#95-results-of-claudes-review)

**Recommendation.** Keep the new layout and SQLite architecture. The eight implementation steps above are a historical record. Resolve the recovery and session issues below before building on the storage layer. Finish the lock and pagination work before large imports. In particular, §8 overstates completion of the store-lock change.

### 9.1 What I verified

- The full `npm test` run passed all 36 reported tests with local test servers available. SQLite returned `ok` for integrity and no foreign-key violations on the active catalogue. I did not repeat the interactive Electron release checks.
- The legacy archive contained 25 asset metadata files, 17 Parquet files, 11 DCLX archives and 14 session logs. These are counts, not a byte-for-byte comparison. Starting with an empty catalogue was intentional in version 2.
- I verified private permissions on the active home (0700), catalogue and model settings (0600), and Git exclusions for model settings and the catalogue WAL.
- Keep the dedicated writer, snapshot reads, checked migrations, typed metadata, pending version rows before publication, sequence-based session events, direct reference lookup and documentation tests. The additional reproductions below used disposable homes. They are candidates for permanent regression tests.

### 9.2 Reproduced failures

#### R1 · P0 · A successful rename followed by a sync error strands the asset

[AssetStore.move](../../src/backend/earth_explorer/assets.py#L655) handles a failed rename and a failed directory sync with the same exception handler. I saved a table, injected an `OSError` into `sync` after the trash rename, then reopened the store. SQL still reported the asset live. The original path was absent, the trash list was empty and the operation was marked abandoned. The bytes had moved. [Startup recovery](../../src/backend/earth_explorer/assets.py#L610) skips abandoned operations.

Keep the intent recoverable after any potentially successful rename. Sync both affected parent directories. Reconcile source and destination against recorded files and hashes before changing visibility.

| Source | Destination | Recovery decision |
| --- | --- | --- |
| Present | Absent | Verify the original, then retry or abandon safely |
| Absent | Present | Verify the destination and finish the SQL transition once |
| Present | Present | Preserve both and surface the conflict |
| Absent | Absent | Report missing data and retain a diagnostic record |

**Regression test.** Inject failures before rename, after rename, during each directory sync and at commit for both trash and restore. Restart twice. Verify one accessible version, consistent catalogue paths and exactly one applicable move record.

#### R2 · P0 · Restoring versions depends on order

Create v1 and v2, trash v2 and then v1, restore v2 and then v1. [Restore](../../src/backend/earth_explorer/assets.py#L690) refuses v1 because restoring v2 recreated the asset directory. The final deletion had moved the whole directory. The [existing test](../../tests/backend/test_store.py#L300) covers the working order.

Move individual version directories consistently, including the last live version. Support existing whole-directory receipts by resolving their version subdirectory and refusing only actual version collisions. Test both orders, a restart between restores, a conflicting live origin and intact checksums. Never overwrite another version.

#### R3 · P0 · Replaying a session request after restart duplicates the message

I appended one user message, recreated the session store and resent the same request ID against the same file. The result was a header and two messages. [SessionStore.append](../../src/backend/earth_explorer/sessions.py#L259) remembers recent answers only in memory. The [current retry test](../../tests/backend/test_sessions.py#L93) exercises a live store.

Add a numbered migration for durable receipts keyed by (session_id, request_id), with sequence number, payload digest and enough information to return the original result. Persist the request ID and digest in the log record so catch-up can recover them after a crash between log sync and SQL commit. Resolve a first-write retry by session ID even if the caller never received the filename. Reject the same ID with a different payload. Retain compatibility with older entries.

**Regression test.** Retry after restart, lost acknowledgement, failed index commit and in-memory eviction. Expect one message, one indexed event where applicable and one referenced attachment. Two intentional identical messages with distinct request IDs must remain separate.

#### R4 · P1 · The current title can describe a trashed version

I saved document v1 titled “one” and v2 titled “two”, then trashed v2. The asset still said “two” while its current version said “one”. [refresh_asset](../../src/backend/earth_explorer/assets.py#L382) updates the number, timestamp and state but omits the title.

Refresh version-derived summary fields from the latest live version in the same transaction. Preserve table titles and the highest allocated version number. Verify list, detail and model output after trash, restore and the next save.

#### R5 · P2 · An invalid cursor reaches SQLite

A correctly encoded cursor with an empty sort tuple raised `sqlite3.ProgrammingError`. [The decoder](../../src/backend/earth_explorer/store/pages.py#L31) accepts any list length. Validate the expected arity, scalar types, timestamp, identifier, scope and size before binding. Test empty, oversized and wrong-type tuples on all list endpoints. Return a controlled refresh message.

### 9.3 Scalability and code-inspection findings

These findings concern implementation paths and test coverage. The query plan below was checked directly. The UI, concurrency and shutdown risks still need targeted measurements or failure tests.

| ID | Finding | Proposed change and acceptance test |
| --- | --- | --- |
| S1 · P1 | [Document conversion](../../src/backend/earth_explorer/assets.py#L833) and [table staging](../../src/backend/earth_explorer/assets.py#L713) still run under the shared asset lock. SQLite transactions are short, but an unrelated mutation waits for conversion. | Reserve under short coordination, stage outside the global lock, then verify expected state and publish under coordination. Serialize competing work for one origin. Block a fake converter and prove an unrelated save finishes before releasing it. Also test concurrent deletion and stale publication. |
| S2 · P1 | [Every asset page](../../src/backend/earth_explorer/assets.py#L64) computes count and maximum timestamp across committed operations. SQLite reported `SCAN storage_operations`. [Session paging](../../src/backend/earth_explorer/sessions.py#L360) also aggregates for each page. The [20,000-asset fixture](../../tests/backend/test_pages.py#L34) creates no operation history. | Use transactional revision counters by scope for tables, documents and sessions. Read one row per page. Populate realistic operation and session histories in benchmarks. Verify a document save does not invalidate a table cursor. |
| S3 · P1 | [Assembly](../../src/backend/earth_explorer/assets.py#L356) loads all live versions and their facts. [Session attachment](../../src/backend/earth_explorer/sessions.py#L381) returns all related sessions. Fifty assets with 100 versions and 50 columns each can involve 250,000 column records. | Return current summaries and counts. Fetch version details on demand and page histories and usage separately. Preserve reference lookup. Measure response bytes, SQL work and time to render with long histories. |
| S4 · P1 | [list_assets](../../src/backend/earth_explorer/tools.py#L1416) always asks for the first 40 of each kind. It reports totals without exposing continuation. | Add kind, bounded limit, cursor and indexed title search. Preserve the existing default call. Demonstrate discovery of an older asset without first knowing its reference. |
| S5 · P2 | [Library](../../src/frontend/renderer/panels/library-panel.js#L129) and [asset](../../src/frontend/renderer/panels/asset-panel.js#L69) panels append cards indefinitely. | Use Previous/Next with bounded page caching or a virtualized list. Preserve the visible anchor on return. Do not append a changed page to an older generation. Measure DOM nodes and memory after 200 page changes. |
| S6 · P2 | [Window close](../../src/frontend/main/main.js#L40) removes sessions immediately. A subsequent quit can see an empty session map while earlier close promises are pending. | Track outstanding closes separately. Drain them during quit within the documented timeout and report failures. Exercise a slow final write followed by immediate quit. |
| S7 · P2 | [prepare](../../src/backend/earth_explorer/paths.py#L83) changes permissions on an existing data root, including a mistakenly selected general-purpose directory. | Validate ownership and recognizable application contents before modifying an existing root. Accept existing valid homes and fresh dedicated directories. Verify a populated unrelated directory remains untouched. |
| S8 · P2 | [Catalogue.transaction](../../src/backend/earth_explorer/store/database.py#L124) executes COMMIT outside the rollback handler. A failed commit may leave the shared connection in a transaction. | Protect commit as well as the callback. Roll back when still in a transaction and replace an unusable writer connection. Inject a commit failure and verify the next write succeeds. |

### 9.4 Handoff to Claude

Please check the findings against the reviewed commit and any subsequent fixes. Record the disposition of each ID, the regression test or measurement, and the fixing commit where applicable. Keep this review pending until the results are recorded.

- [ ] **First, persistence.** Reproduce R1–R3 on isolated homes. Add failing tests, fix the implementation and repeat recovery twice. Include R4 and S8 in the storage pass.
- [ ] **Before bulk imports.** Verify S1–S4. Measure first and deep pages with real operation history, long version histories, linked sessions and concurrent writes. Compare backend p95 with the proposed 100 ms target and visible-page p95 with 200 ms. Record machine and dataset sizes. The existing automated ceiling is 500 ms per measured call.
- [ ] **Release checks.** Cover R5 and S5–S7, run the full suite and repeat the interactive close, restore, off-page navigation and large-list checks. Update §8 and the storage documentation to match verified behaviour.

Some list and conversion work overlaps the library plan. Keep the original completion record and track corrective work separately.

### 9.5 Results of Claude's review

Checked against commit `87ddffd`, on scratch homes, with scripts that use the real store. One line for each finding. Each fix came with a regression test that failed before the fix (except `test_a_failed_rename_changes_nothing`, a guard for what already worked).

| ID | Astra | Claude | Result | Decision | Regression test or measurement | Fix |
| --- | --- | --- | --- | --- | --- | --- |
| R1 | P0 | P1 | Reproduced: after the failed sync the asset is `live`, its folder is gone, the file is in `trash/`, and the trash list doesn't show it. No bytes are lost; it needs an I/O error after a successful rename | Fix now: after a rename, never `abandoned`; recovery finishes the move | Failures before the rename, after it, and at each sync, for trash and restore, then two restarts || Fixed: `move()` abandons only when the folder did not move; a failed sync is logged. `test_a_failed_sync_after_the_rename_finishes_the_move`, `test_an_error_after_a_rename_that_worked_finishes_the_move`, `test_a_failed_rename_changes_nothing` |
| R2 | P0 | P1 | Reproduced: trash v2 then v1, restore v2 then v1: "assets/… exists already". No data loss | Fix now: restore a version into an asset folder that exists, refuse only a version that exists | Both orders, a restart between the restores, checksums intact || Fixed: only version folders move, also the last one; a restore of an old whole-asset move goes into the existing folder. `test_restore_in_any_order`, `test_restore_a_whole_folder_from_before_the_fix`; also checked with the trash command |
| R3 | P0 | P3 | True in the code, but not reachable through the app: the adapter sends again only once, to the same backend process, and after a crash the app must restart | Later, with the job workers of the library plan, which send again across restarts | – | |
| R4 | P1 | P2 | Reproduced: the document says "two"; its only version is "one" | Fix now: the title of a document follows its current version | Trash v2, restore it, save v3 || Fixed: `refresh_asset` sets the title of a document from its current version. `test_the_title_of_a_document_follows_its_current_version` |
| R5 | P2 | P3 | Reproduced: `ProgrammingError` (HTTP 500). Only a cursor made by hand does this | Fix now: check the cursor before SQL | Empty, too long and wrong types, for all lists || Fixed: `pages.decode` accepts only one non-empty text (500 characters at most) for each sort column. `test_wrong_cursors_and_sizes` |
| S1 | P1 | P1 | Confirmed: Docling runs inside `add_document` under the store lock; a page of 3 s blocks every other save | In the library plan, step 1 (its §6.3) | Its own test: a blocked converter doesn't stop another save | |
| S2 | P1 | P2 | Confirmed and measured: the step 5 fixture had no operation history. With 20,000 tables and 60,000 operations, a later page takes 5.5 ms instead of under 1 ms, growing with the history | Before bulk imports: a revision counter for each list | Pages with real operation and session history | |
| S3 | P1 | P2 | Correct in the code: a page has all live versions of each asset and their facts. Not measured | Before bulk imports, after a measurement with long histories | Response size and time with 100 versions of 50 columns | |
| S4 | P1 | P2 | Correct: `list_assets` can't continue past 40 | In the library plan | Find an older asset without its reference | |
| S5 | P2 | P3 | Correct: "Show more" adds cards without end | Later | DOM size after many pages | |
| S6 | P2 | P2 | Confirmed, and it is the normal path on Linux and Windows: closing the window starts the session writes, and the quit that follows stops the backend without waiting for them | Fix now: the quit waits for the writes of closed windows too | A slow last write, then quit || Fixed: `pending-writes.js`; the quit waits for the writes of closed windows too, for at most 3 s. `tests/frontend/pending-writes.test.js`; quit checked in the app |
| S7 | P2 | P2 | Confirmed: `EARTH_EXPLORER_HOME=$HOME` would make your home folder private and add the app's folders to it | Fix now: change only a new or empty folder, or one that is already a data home | An unrelated folder with files stays unchanged || Fixed: `paths.check_home` refuses a folder with other files, before anything changes. `tests/backend/test_paths.py`; checked in the app |
| S8 | P2 | P1 | Reproduced: after one failed `COMMIT`, every later write fails ("cannot start a transaction within a transaction") until a restart | Fix now: roll back after a failed commit | One failed commit, then a write that works || Fixed: `COMMIT` is inside the rollback handler. `test_a_failed_commit_does_not_block_the_next_write` |
| §8 | – | – | Correct: §8 said the store lock was done; only the process lock is | §8 corrected | – | |

