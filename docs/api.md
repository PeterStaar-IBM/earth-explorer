# API

The window talks to the Electron main process over **IPC**; the main process talks to the backend over **HTTP** on `127.0.0.1`. The window never calls the backend itself. See [architecture.md](architecture.md).

Tests check that every route of the backend and every IPC channel of `main.js` is in this document (`tests/backend/test_docs.py`, `tests/frontend/docs.test.js`).

## HTTP

The backend listens on a random port of `127.0.0.1`. Every request needs the header `Authorization: Bearer <token>`; the main process makes a new token at each start and gives it to the backend in `EARTH_EXPLORER_BACKEND_TOKEN`. A backend that you start by hand without that variable needs no token (see [development.md](development.md#run-the-backend-on-its-own)).

Answers are JSON. Most `POST` routes answer `{"result": …}`. An error has `{"detail": "<a sentence for the user>"}`: status 400 for a wrong request, 401 for a wrong token, and 502 when the work failed, such as a service that didn't answer. A 502 also has `trace`: the requests to services, for the session log.

### General

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `GET /health` | – | `{"status": "ok"}` |
| `GET /api/geocode` | `q`: a place name | The best match, with its coordinates, name, and GeoJSON shape if there is one |
| `POST /api/query` | `{"action": "geocode", "q": …}` | The same as `GET /api/geocode`. For scripts |

### Models

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `GET /api/models` | – | The servers, their models, what each can do, the thinking levels, the model in use, and `tasks`: the model of each task, with `missing` when a chosen one is gone |
| `POST /api/models/save` | `{"original": <name or null>, "server": {…}}` | Adds or changes a server |
| `POST /api/models/remove` | `{"name": …}` | Removes a server |
| `POST /api/models/use` | `{"name": <model or null>}` | Uses a model, or none |
| `POST /api/models/thinking` | `{"name": …, "level": …}` | Sets how much a model thinks |
| `POST /api/models/limits` | `{"name": …, "limits": {"contextWindow": …, "maxTokens": …}}` | The limits of one model. Null takes one away, so that the one of its server counts. Answers as `GET /api/models`, where each model has `limits`: what is set for it (`own`), `configured`, `loaded`, and the `context` and `output` that count |
| `POST /api/models/task` | `{"task": "default" or a task, "role": null or a part, "model": <model, "chat" or null>}` | Chooses the model of a task; null takes the choice away |
| `POST /api/models/prepare` | `{"name": …, "agent": "general"}` | Loads the model of the agent, or else the one in `name`, and lets it read the system prompt. Streams JSON lines |
| `POST /api/chat/destination` | `{"agent": …, "model": …, "earlier": [<the destination of each turn, or null>]}` | Where the next question goes: `agent`, `model`, `server`, `destination` and `local` (its models run on this computer), and `elsewhere`: how many earlier questions would go there for the first time. It is 0 for a local one |
| `POST /api/chat` | `{"model": …, "messages": [...], "screen": {"v": 1, "view": "library", "mode": "document", "status": "ready", "document": "3f0c1a2b_v1"}}` (`screen` is optional: what is open left of the chat, see [below](#what-is-open-left-of-the-chat)). Also `session` and `request_id`, a UUID for this question, both from the main process: a job that the model prepares belongs to them. `agent`, `turns` and `forward`: see [below](#the-earlier-questions) | Streams the answer as JSON lines (`application/x-ndjson`): text, thinking, tool steps, charts, map changes, `library` when the titles or metadata that the model changed are saved, and the end: the new `messages`, a `status` and the `turn`. `complete`: the turn belongs in the next request. `incomplete`, with a `reason` such as `length`, `content_filter` or `disconnected`: the reply broke off, its tool calls did not run, no title or metadata was saved, and the next request leaves it out |

### Settings

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `GET /api/settings` | – | `settings` (`threads`, `agents`), their `default` and `ranges`, a `problem` in `app.yaml` or null, and `activity`: what the jobs do now, the limits, and why work waits |
| `POST /api/settings/save` | `{"settings": {"threads": 8, "agents": null}}` | Changes them at once, also for jobs that run; null is the default |

### Services and tools

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `GET /api/services` | – | The services, their addresses, whether they work, and whether a key is set (never the key). Docling in the app also has `presets` and `mlx`, as `GET /api/vlm-models` |
| `POST /api/services/save` | `{"id": …, "enabled": …, "url": …, "key": …}` | Changes a service |
| `GET /api/agents` | `?model=` the model of the chat | The agents in `agents`, each with its `settings`, what is `built_in`, the agent it is `based_on` (null for a built-in one), the fields that are `changed`, what it has `now` (model, thinking, steps), its `problems`, the `server` where its questions go, why it can't ask the agents in `may_ask` now (`cannot_ask`), and its `tools`, each with whether it is `granted`, the `reason` when it can't be used now and the inputs that are `withheld`. Also the `default` of new sessions, the `revision` of `agents.yaml`, and the choices: `groups`, `grants` and `operations` with their `tools`, and `thinking` |
| `POST /api/agents/save` | `{"id": …, "settings": {…} or null, "revision": …, "model": …, "check": false}` | Changes the given settings of an agent, also its `title` and `about`; null for one goes back to the built-in value, and null for all resets it. An older `revision` saves nothing. With `check`, nothing is saved, and `agent` is how it would be. Else answers as `GET /api/agents` |
| `POST /api/agents/add` | `{"settings": {"title": …, "about": …, "based_on": …, …}, "revision": …, "model": …, "check": false}` | Adds an agent of the user, which starts from a built-in one (`general` when `based_on` is left out). Its ID comes from its title. With `check`, nothing is saved, and `agent` is how it would be. Else answers as `GET /api/agents`, with its ID in `added` |
| `POST /api/agents/remove` | `{"id": …, "revision": …, "model": …}` | Removes an agent of the user. When new sessions start with it, they start with `general` again. Answers as `GET /api/agents` |
| `POST /api/agents/default` | `{"id": …, "model": …}` | The agent of new sessions. Answers as `GET /api/agents` |
| `GET /api/tools` | `?agent=&model=` (optional: as this agent has them, with this model of the chat) | The groups, and the tools: whether each is on, its groups, effect, inputs and services, and the `reason` when it can't be used now |
| `POST /api/tools/save` | `{"name": …, "enabled": …, "agent": …, "model": …}` | Turns a tool on or off, for all agents. Answers as `GET /api/tools` |

### Assets (tables)

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `GET /api/assets` | `cursor`, `limit`, `collection` (all optional) | A page of tables: `directory`, `assets`, `has_more`, `next_cursor`, `changed`; the first page also `total` and `bytes`. See [Pages](database.md#pages). With `collection` (a whole id, a name or a short id), only its members, and the `collection`. Each asset has its `collections`: `[{"id", "name", "path"}]` |
| `GET /api/assets/by-reference/{reference}` | `kind`: `structured` (default) or `unstructured` | `{"asset": …, "version": …}` for a reference such as `3f0c1a2b_v1` |
| `POST /api/assets/rows` | `{"asset": <reference>, "offset", "limit", "sort", "descending"}` | A page of rows of a table |
| `POST /api/assets/markers` | `{"assets": [<reference>], "selection": …}` | The rows of tables as markers for the globe |
| `POST /api/assets/create` | `{"title": …, "columns": [...]}` | Makes an empty table |
| `POST /api/assets/edit` | `{"asset": <reference>, "columns": [...], "rows": [...]}` | Saves an edit as a new version |
| `POST /api/assets/copy` | `{"asset": <reference>}` | Makes a table that you can edit from a version |
| `POST /api/assets/delete` | `{"id": <asset_id>, "version": <number>}` | Moves the version to the trash. Answers with the first page of tables |

### Library (documents)

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `GET /api/library` | `cursor`, `limit`, `collection`, `query`, `model`, `pipeline` | A page of documents, as `GET /api/assets`. The description documents of collections are not in it. `query` keeps the documents with that text in their title, their path or address, or the name of one of their collections (at most 200 characters; `%` and `_` are plain text). `model` (a preset of Docling, also as the CLI writes it) and `pipeline` (`standard`, `vlm`, `simple` or `import`) keep the documents whose current version was made with it |
| `GET /api/vlm-models` | – | `{"presets": [{"preset", "engine", "install"}, …], "mlx": <a line>}`: the presets that `--model` can use on this computer, with the engine that the app would use and whether a job installs it first; the Granite Docling v2 models first |
| `POST /api/library/add` | `{"url": …}` | Reads and converts a web page. Answers with its `reference` and the first page |
| `POST /api/library/add` | `{"sources": [<path or address>, …], "only": [<format>, …], "skip": […], "flat": …, "via": …, "again": …, "collection": …, "dry_run": …, "model": …, "session": …}` | Files and folders: makes a `library_add` job, which scans them and waits for Start. Answers with `{"job": <number>}`. The backend resolves each path itself: `~` and relative paths start in the home folder. `model`: one of Docling's VLM presets for PDFs and images, such as `granite_docling_v2_2b` (or `granite-docling-v2-2b`); an unknown name is refused at once, and the overview says whether it can run, with which engine, and what the job installs first |
| `POST /api/library/view` | `{"reference": …}` | The document for the DocLang viewer, its `tables` and `pictures`, and its `contents`: every heading with its number (`heading`), `place`, `text`, `level`, `page` and `parent`, the number of the heading above it |
| `POST /api/library/section` | `{"reference": …, "heading": <number>}` | The text of a heading and of all below it, at most 60,000 characters, with its `title`, `level` and `page`. `characters` is the whole length |
| `POST /api/library/thumbnail` | `{"reference": …}` | `{"image"}`: a WebP picture of the first page image, at most 96 × 128 pixels, as a `data:` address; `null` for a document without page images. It is kept in `thumbnails/<id>_v<n>.webp` (an empty file for none), as a version never changes |
| `POST /api/library/picture` | `{"reference": …, "number": …}` | `{"page", "caption", "width", "height", "image"}`, with a `description` if there is one, and `data`, the rows that were measured in it: a picture of the document as `read_document` gives it to a model, at most 1,600 pixels, as a `data:` address. The chat shows it when the model looked at it |
| `POST /api/library/picture-places` | `{"reference": …, "number": …}` | `{"shapes"}`: what was placed on a map in a document, for the globe: a `label`, and `features` with a `name`, a `type` (`point`, `line` or `polygon`), `edge` (the edge of the map) and `positions` (`[longitude, latitude]`) |
| `POST /api/library/materials` | `{"reference": …}` | `{"materials", "formulations"}`: what an agent found in this version, as `read_materials` gives it. Each material has its `name`, `kind`, `identifiers`, number of `mentions`, `pages`, `pictures`, `values` and `components`; each formulation what it `produces`, its `ingredients` and `steps`. Each of them has the `place`, the `page` and the `text` that it comes from. Both are empty when nobody looked for materials |
| `POST /api/library/table-rows` | `{"reference": …, "table": <number>}` | A table of the document to show: its rows (the first is the header, at most 2000 more), caption, description and page. Nothing is saved |
| `POST /api/library/table` | `{"reference": …, "table": <number>, "title": …}` | Saves a table of the document as a table |
| `POST /api/library/metadata` | `{"document": …, "set": {<field>: <value>}, "remove": [<field>]}` | Sets or removes the title and metadata of a document (`document_metadata.py`), as the user. Never its content. Answers with the document, as `GET /api/assets/by-reference/{reference}` |
| `POST /api/library/delete` | `{"id": …, "version": …}` | Moves the version to the trash. Answers with the first page. Refused while a job writes to the document or reads it |
| `POST /api/library/delete` | `{"ids": [<id>, …], "version": …, "check": …, "expected": …}` | `/library delete`: ids are full ids, their first 8 characters, or references. With `"check": true`, only `{"documents": [...]}`: each with its `title`, the `versions` that would move, `all`, `bytes`, `sessions`, `collections` and `busy` (a job that writes to it). Without, moves them and answers `{"moved": <versions>}`. `expected`, `{<full id>: [<version numbers>]}`, is what the confirmation showed, and is required without `check`: if the documents or their versions are not the same now, nothing moves ("… changed since you were asked … Ask again."). Refused for tables, descriptions of collections, and while a job writes to a document |
| `POST /api/library/reconvert` | `{"ids": [...], "version": …, "via": …, "model": …, "again": …, "session": …}` | Makes a `library_reconvert` job, which takes the originals out of the DCLX files and waits for Start. Answers with `{"job": <number>}`. `model` as for `/api/library/add`. With a model, a version that the same preset, weights and engine already made fully from the same original is skipped, unless `again` is true |

### Jobs

| Route | Input | Result |
| --- | --- | --- |
| `GET /api/jobs` | `kind`, `state`, `cursor`, `limit`, `hidden` | A page of jobs, newest first, or only those in a `state` such as `running` (without `scanning` and `waiting_for_start`), each with its counts and an estimate of the time left. `hidden=true` also lists the cleared jobs |
| `GET /api/jobs/{reference}` | – | One job, by its number, its UUID or the first 8 characters of its UUID, with its overview and its `revision`. `number` counts up; `id` is its UUID; `name` is its name for people (empty until it is named). `progress` (also in the list): for a job that converts, `{"unit": "pages" or "files", "done", "total", "seconds_left", "current": [{"name", "pages"}]}`, or empty; for an analysis, [its steps](#the-progress-of-an-analysis). The overview of an analysis has `lines` for people, and `requester`, `specialization`, `models`, `limits` (of each part, when it was made), `stale` (why Start would be refused until `look_again`) and `blocked` (why its models can't do the work), both empty when all is well. `look_first`: Start needs the overview on screen. `retry`: what Retry allows, `{"documents", "calls", "run_revision"}`, or empty |
| `GET /api/jobs/{reference}/items` | `state`, `cursor`, `limit` | A page of its items, such as `state=failed` |
| `GET /api/jobs/operations` | – | `{"operations": [{"name", "title", "about", "writes", "makes", "scopes", "parts", "options"}]}`: what an analysis can do in this version |
| `POST /api/jobs/analysis` | `{"request_id": <UUID>, "request": {"operation": …, "scope": {"collection_id": …} or {"documents": […]} or {"library": true} or {"results": {"job": <number>}}, "options": …, "parts": …, "model": …, "write_model": …, "dry_run": …}, "session": …}` | Prepares an analysis job, which waits for Start: `{"job": <number>}`. The same `request_id` with the same request answers with the job that it made first. Unknown fields are refused |
| `GET /api/jobs/tasks` | – | `{"tasks": [{"name", "title", "about", "regions": [fewest, most], "agents": [{"id", "title", "about", "needs_table", "looks_up", "problem"}]}]}`: what an agent can do by itself, and who can do it. The first agent is the default; `problem` says why one can't now |
| `POST /api/jobs/task` | `{"request_id": <UUID>, "request": {"task": "compare_regions", "subject": …, "regions": […], "table": …, "title": …, "no_lookups": …, "agent": …, "dry_run": …}, "session": …}` | Prepares a task that an agent does by itself, which waits for Start: `{"job": <number>}`. The same `request_id` with the same request answers with the job that it made first. Unknown fields are refused |
| `GET /api/jobs/{reference}/results` | `state`, `cursor`, `ordinal` | What an analysis found, or only for the document with this `ordinal`: its `revision`, `counts` by state, and 20 `documents` with their `changes`: `field`, `state`, `before`, `after`, `reason`, `actions` and `found`, the values with their evidence. Of a long list only the first 3, with `after_count`. Of an analysis whose results stay in the job, `field` is `labels`, or `row:1` and so on, `state` is `found`, and `more` says how many results of a document are not shown yet: `next` is the `cursor` of the next 200, for the same job, document and `state`. It holds until something of this document changes. Both types of cursor belong to the job that returned them. Open the results again if the app refuses an older cursor. Of descriptions, `field` is `picture:4` or `table:2`, and of levels `heading:12`. A cursor of an older revision is refused |
| `GET /api/jobs/{reference}/results/{change}` | – | One result with all its values |
| `GET /api/jobs/{reference}/written` | – | For a job that wrote a document: its `output`, and all `statements` with `heading`, `text`, `verdict`, `reason` and `evidence`, also the sentences that were left out |
| `GET /api/jobs/{reference}/headings` | `ordinal` | Of a job that repairs headings: all headings of a document in the version that was read, with their `level`, and for a changed one its `change`: `id`, new `level`, `state`, `reason` and `actions` |
| `GET /api/jobs/{reference}/evidence/{evidence}` | – | A place in a document that a result of this job points to, read again from the file: `excerpt`, `before`, `after`, `page` and `section` |
| `GET /api/jobs/sessions/{session}` | – | The session of one document of an analysis job, by its UUID: `job`, `ordinal`, `title`, `asset`, `file` and all `entries` ([sessions.md](sessions.md#sessions-of-jobs)). An item of a job has the UUID in `session` when there is one |
| `POST /api/jobs/change` | `{"action": …, "job": <number>, "revision": <number>, "kind": …, "selection": …, "approval": …, "review": …}` | `start` (needs the `revision` of the overview that was shown; refused when the models, their limits or the documents changed since), `select` (a `selection` such as `{"formats": {"docx": false}}`, or `{"collection": "Tarim Basin"}` (empty for none), changes the overview and its revision), `look_again` (needs the `revision`; an analysis before Start gets a new overview of what is there now), `cancel`, `stop`, `resume`, `retry` (for an analysis with `approval`, the `calls` and `run_revision` of its `retry`), `write_without` (makes the new document or table without the documents that could not be read, with `approval`, from `gap` in the progress), `save_table` (makes a table of labels or rows, for a job that made none by itself, with `review`: `{"action_id": <UUID>, "revision": …, "title": …}`; the answer has `saved`: `{"id", "table", "title", "rows"}`, and the same `action_id` makes one table), and `accept`, `reject`, `undo` and `reopen` for the results of an analysis, with `review`: `{"action_id": <UUID>, "revision": <of the results on screen>, "changes": [<id>, …]}`. The answer then has `review`: `{"revision", "done": [ids], "changed": [{"id", "reason"}]}`, where `changed` are those that somebody changed meanwhile and that stay as they are. The same `action_id` counts once; or `hide`, which hides the finished jobs (of `kind`). Answers with the job, or with `{"hidden": <count>}` |

#### The progress of an analysis

The same numbers in the list, in one job, in the chat and in `list_jobs`:

```json
{
  "unit": "steps", "run_revision": 1, "done": 103, "total": 147,
  "documents": {"done": 19, "total": 27, "skipped": 1},
  "stages": [{"stage": "read", "title": "Reading references", "unit": ["window", "windows"], "done": 84, "total": 120, "failed": 0, "seconds_left": null}],
  "current": [{"name": "Example paper", "stage": "read", "title": "Reading references", "label": "window 3", "ordinal": 20}],
  "active": 4, "limit": 4, "failed": 0, "blocked": 0, "pending_review": 0, "results": {"revision": 19, "states": {"saved": 170, "pending": 24}, "documents_to_review": 15}, "calls": {"sent": 88, "most": 480},
  "seconds_left": 360, "eta_basis": "measured", "wait_reason": null
}
```

A step counts once it is settled: done, failed or no longer wanted. A job that runs is never at its total. `seconds_left` is empty while the time of a stage is not known (then a stage that is known has its own), while the job waits for something without an end, and when it doesn't run. `run_revision` goes up with Retry, not with Resume. `current` has one entry for each document that is read now; when several of its steps run at the same time, `label` names the first two and counts the rest.

### Collections

A collection is named by its whole id, its name (case not counted) or the first 8 characters of its id. A whole id is always found exactly, never as a name, and the window always sends it, also for a collection chosen by its name in **Add to collection…**; a name comes before the first 8 characters. `new` and `rename` refuse a name that looks like an id. Each change answers with the collection that it changed, read by its whole id.

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `GET /api/collections` | `cursor`, `limit`, `topic` | A page of collections by name, each with `id`, `name`, `description`, `topics`, `documents`, `tables`, `in_trash`, `description_document` (a reference) and `description_version`. The first page also has `total` |
| `GET /api/collections/members` | `collection`, `cursor`, `limit`, `kind` (`structured` or `unstructured`) | The `collection`, and a page of its `members`, latest added first: `{"asset": …, "path", "added", "added_by_job"}`. A member in the trash has `"state": "trash"` |
| `POST /api/collections/change` | `{"action": …, "collection": …, "name": …, "description": …, "topics": [...], "ids": [...]}` | `new` (a `name`, and optionally a `description` and `topics`), `describe` (what is given changes: a new version of the description document), `rename`, `delete` (moves the description document, and so the collection, to the trash), `add` and `remove` (`ids`: full ids, their first 8 characters, or references). Answers with the collection |

### Sessions

| Route | Body or parameters | Answer |
| --- | --- | --- |
| `POST /api/sessions/append` | `{"id": <uuid>, "file": <name or null>, "entry": {…}, "data"?, "data_gzip"?, "request_id"?}` | Writes one entry (see [sessions.md](sessions.md)). Answers with the file name |
| `POST /api/sessions/hold` | `{"id", "file", "entry"}` | Holds an entry until the session has a file |
| `POST /api/sessions/close` | `{"id": …}` | Forgets an open session |
| `GET /api/sessions` | `cursor`, `limit` | A page of sessions: `directory`, `sessions`, `has_more`, `next_cursor`, `changed`; the first page also `total` |
| `POST /api/sessions/read` | `{"file": …}` | All entries of a log |
| `POST /api/sessions/data` | `{"file": …, "name": …}` | The large data of an entry, as text |
| `POST /api/sessions/show` | `{"file": …, "name": …}` | The large data of an entry, for the globe |

### The earlier questions

`agent` is who answers: `general` (also without it), `documents` or `geo`. `turns` has the earlier questions of the session, oldest first, each as the `turn` of its answer with its `messages`:

```json
{"agent": "documents", "model": "Gateway", "destination": "gateway.example.com:443", "status": "complete",
 "question": "Extract the survey locations into a table.", "answer": "I saved 42 survey locations.",
 "references": [{"kind": "table", "asset": "12345678_v2", "purpose": "saved"}], "messages": [...]}
```

The backend decides what the model gets of them:

- **Every step,** with the tool calls and results, when the same agent goes on at the same `destination` and may still use those tools.
- **The question and the answer** in all other cases, also for a turn from before there were agents. The system prompt then names the tables and documents in `references` that are still there and that this agent can use. They come from the tools, never from the text of a model.
- **Nothing** of a turn with another `destination`, unless `forward` is true or the models of the new one run on this computer.

The oldest turns are left out first when the conversation is too long.

### What is open left of the chat

`screen` in `POST /api/chat` says what the view left of the chat shows when the question is asked. The window takes it once for each question (`src/frontend/renderer/screen-context.js`); every step of that answer uses it, and a view opened later is for the next question. The backend checks it and looks it up (`src/backend/earth_explorer/screen_context.py`), and the model gets one note, such as *the user is viewing the collection "ocr-models" (collection_id 594f977b-…, 27 documents, 0 tables)*.

Each payload has `"v": 1`, `view`, `mode` and `status` (`loading`, `ready` or `error`). Only a `ready` view has more fields, and only these:

| `view` | `mode` | Fields (**required**) |
| --- | --- | --- |
| `globe` | `map` | `place` (the highlighted place), `assets` (the tables whose results are shown, at most 20), `marker` (the selected result: `{"name", "lat", "lon"}`) |
| `collections` | `list` | `topic` |
| `collections` | `detail`, `edit` | **`collection_id`**: the full UUID |
| `library` | `list` | `collection_id`, `search`, `model`, `pipeline` |
| `library` | `document` | **`document`** (`3f0c1a2b_v1`), `reading` (`pages`, `text` or `both`: told to the model; `text` for a document without page images), `part` (`{"kind": "picture" or "table", "number": 3, "display": "standalone"}`) |
| `assets` | `list` | `collection_id`, `search` |
| `assets` | `table` | **`asset`** (`3f0c1a2b_v1`) |
| `jobs` | `list` | `kind`, `state` |
| `jobs` | `detail` | **`job`** (its number), `revision`, `items` (`all` or `failed`) |
| `sessions` | `list` | – |
| `sessions` | `detail` | **`session`**, `current` (true when it is the session that asks) |
| `models`, `services`, `tools`, `agents` | `list` / `detail` | `name` (a saved server, a service, a tool or an agent), **required** in `detail` |
| `settings` | `list` | – |
| `diagnostics` | `log` | – |

The window reports a view only once its latest request is drawn (a picture once it decoded), and only `mode` and `status` while it loads or after an error. A list is not a selection: the Library list reports the filters applied, never its rows. A collection is found by its full ID only, never by a name. A document or table is the version named, never the latest in its place; a part counts only if that version has it, or else only the document is on screen. Texts are cut at 200 characters and quoted. Another field, a wrong type or another `v` gives no note. The note only says what "this" means; it never asks the model to change anything.

## IPC

`src/frontend/main/preload.js` gives the window `window.earthExplorer`, with one function for each channel. Each call answers `{"result": …}` or `{"error": "<sentence>"}`; `call()` in `app.js` turns an error into an exception. `main.js` answers only the app's own page in its top frame.

| Channel | `window.earthExplorer` | What it does |
| --- | --- | --- |
| `backend:status` | `backendStatus()` | Whether the backend runs, or why it stopped |
| `backend:geocode` | `geocode(session, query)` | `GET /api/geocode`, written to the session log |
| `backend:models` | `models()` | `GET /api/models` |
| `backend:saveServer` | `saveServer(original, server)` | `POST /api/models/save` |
| `backend:removeServer` | `removeServer(name)` | `POST /api/models/remove` |
| `backend:useModel` | `useModel(name)` | `POST /api/models/use` |
| `backend:setThinking` | `setThinking(name, level)` | `POST /api/models/thinking` |
| `backend:setLimits` | `setLimits(name, limits)` | `POST /api/models/limits` |
| `backend:setTask` | `setTask(task, role, model)` | `POST /api/models/task` |
| `backend:settings` | `settings()` | `GET /api/settings` |
| `backend:saveSettings` | `saveSettings(settings)` | `POST /api/settings/save` |
| `backend:chatDestination` | `chatDestination(agent, model, earlier)` | `POST /api/chat/destination` |
| `backend:prepare` | `prepare(session, name, agent)` | `POST /api/models/prepare`, written to the session log |
| `backend:services` | `services()` | `GET /api/services` |
| `backend:saveService` | `saveService(id, changes)` | `POST /api/services/save` |
| `backend:agents` | `agents(model)` | `GET /api/agents` |
| `backend:saveAgent` | `saveAgent(id, settings, revision, model, check)` | `POST /api/agents/save` |
| `backend:addAgent` | `addAgent(settings, revision, model, check)` | `POST /api/agents/add` |
| `backend:removeAgent` | `removeAgent(id, revision, model)` | `POST /api/agents/remove` |
| `backend:saveDefaultAgent` | `saveDefaultAgent(id, model)` | `POST /api/agents/default` |
| `backend:tools` | `tools(agent, model)` | `GET /api/tools` |
| `backend:saveTool` | `saveTool(name, enabled, agent, model)` | `POST /api/tools/save` |
| `backend:chat` | `chat(session, model, messages, screen, onEvent, about)`, with `about`: `{agent, turns, forward}` | `POST /api/chat`. Each event comes to `onEvent` on the `chat-event` channel, and is written to the session log |
| `backend:stopChat` | `stopChat(session)` | Stops the answer of a session |
| `backend:assetMarkers` | `assetMarkers(assets, selection)` | `POST /api/assets/markers` |
| `backend:assetRows` | `assetRows(page)` | `POST /api/assets/rows` |
| `backend:createAsset` | `createAsset(title, columns)` | `POST /api/assets/create` |
| `backend:editAsset` | `editAsset(asset, columns, rows)` | `POST /api/assets/edit` |
| `backend:copyAsset` | `copyAsset(asset)` | `POST /api/assets/copy` |
| `backend:viewDocument` | `viewDocument(reference)` | `POST /api/library/view` |
| `backend:documentSection` | `documentSection(reference, heading)` | `POST /api/library/section` |
| `backend:thumbnail` | `thumbnail(reference)` | `POST /api/library/thumbnail` |
| `backend:picture` | `picture(reference, number)` | `POST /api/library/picture` |
| `backend:materials` | `materials(reference)` | `POST /api/library/materials` |
| `backend:picturePlaces` | `picturePlaces(reference, number)` | `POST /api/library/picture-places` |
| `backend:tableRows` | `tableRows(reference, table)` | `POST /api/library/table-rows` |
| `backend:documentTable` | `documentTable(reference, table, title)` | `POST /api/library/table` |
| `assets:list` | `assets(cursor, collection)` | `GET /api/assets`, with the sessions that use each table |
| `assets:byReference` | `assetByReference(reference)` | `GET /api/assets/by-reference/{reference}` |
| `assets:delete` | `deleteAsset(id, version)` | `POST /api/assets/delete` |
| `backend:jobs` | `jobs(kind, cursor, hidden, state)` | `GET /api/jobs` |
| `backend:job` | `job(reference)` | `GET /api/jobs/{reference}` |
| `backend:jobItems` | `jobItems(reference, state, cursor)` | `GET /api/jobs/{reference}/items` |
| `backend:changeJob` | `changeJob(action, job, revision, kind, selection, approval, review)` | `POST /api/jobs/change` |
| `backend:jobResults` | `jobResults(reference, state, cursor, ordinal)` | `GET /api/jobs/{reference}/results` |
| `backend:jobResult` | `jobResult(reference, change)` | `GET /api/jobs/{reference}/results/{change}` |
| `backend:jobHeadings` | `jobHeadings(reference, ordinal)` | `GET /api/jobs/{reference}/headings` |
| `backend:jobEvidence` | `jobEvidence(reference, evidence)` | `GET /api/jobs/{reference}/evidence/{evidence}` |
| `backend:jobWritten` | `jobWritten(reference)` | `GET /api/jobs/{reference}/written` |
| `backend:jobSession` | `jobSession(session)` | `GET /api/jobs/sessions/{session}` |
| `backend:analysisOperations` | `analysisOperations()` | `GET /api/jobs/operations` |
| `backend:prepareAnalysis` | `prepareAnalysis(body)` | `POST /api/jobs/analysis` |
| `backend:agentTasks` | `agentTasks()` | `GET /api/jobs/tasks` |
| `backend:prepareTask` | `prepareTask(body)` | `POST /api/jobs/task` |
| `backend:collections` | `collections(cursor, topic)` | `GET /api/collections` |
| `backend:collectionMembers` | `collectionMembers(collection, cursor, kind)` | `GET /api/collections/members` |
| `backend:changeCollection` | `changeCollection(body)` | `POST /api/collections/change` |
| `library:list` | `library(cursor, collection, query, model, pipeline)` | `GET /api/library` |
| `library:vlmModels` | `vlmModels()` | `GET /api/vlm-models` |
| `library:byReference` | `documentByReference(reference)` | `GET /api/assets/by-reference/{reference}?kind=unstructured` |
| `library:add` | `addDocument(url)` | `POST /api/library/add` |
| `library:delete` | `deleteDocument(id, version)` | `POST /api/library/delete` |
| `library:metadata` | `editMetadata(document, set, remove)` | `POST /api/library/metadata` |
| `library:addFiles` | `addFiles(request)` | `POST /api/library/add` with `sources` |
| `library:deleteDocuments` | `deleteDocuments(body)` | `POST /api/library/delete` with `ids` |
| `library:reconvert` | `reconvert(body)` | `POST /api/library/reconvert` |
| `session:new` | `newSession()` | Opens a new session. Answers its id |
| `session:open` | `openSession(file)` | Opens a saved session to continue it |
| `session:log` | `logEntry(session, entry, data)` | `POST /api/sessions/append` |
| `session:hold` | `holdEntry(session, entry)` | `POST /api/sessions/hold` |
| `session:list` | `sessions(cursor)` | `GET /api/sessions` |
| `session:read` | `session(file)` | `POST /api/sessions/read` |
| `session:data` | `sessionData(file, name)` | `POST /api/sessions/data` |
| `session:show` | `showSessionData(file, name)` | `POST /api/sessions/show` |
| `app:homeFolder` | `homeFolder()` | – (your home folder: the chat shows the paths in it as `~/…`) |
| `app:quit` | `quit()` | Closes the app and its backend |

## The DocLang viewer

The viewer is served by the main process at `doclang-viewer://viewer/`, from `vendor/doclang-viewer/` only, with a Content-Security-Policy that reaches nothing outside that folder (`src/frontend/main/viewer-protocol.js`). The Library view loads it in a frame and gives it the document with `postMessage`. To show a table or a picture, the Library posts `doclang-viewer:reveal` with its kind, its number and its page: the viewer selects the Nth `<table>` or `<picture>` of the markup, as a click on it, or goes to the page (version 2 of the viewer's API).
