# Add files, folders and addresses to the library, in collections

25 December 2026 · Plan, version 4 (v2 of this file) · **Done** (all 8 steps, and 7 commits after a review in the app, 25–26 December 2026; see [§16 Post-implementation](#16-post-implementation))

Replaces [version 3](../planned/2026-12-25-library-add.md). Takes in [Astra's review of version 3](../planned/2026-12-25-library-add-review-by-astra.md) where it still applies after the [clean layout](2026-12-25-clean-layout.md), and the findings of [Astra's review of the clean layout](2026-12-25-clean-layout.md#95-results-of-claudes-review) that were left for this plan (S1, S2, S3, S4, R3).

**Goal:** `/library add <file, folder or address>` finds the documents that Docling can read, shows what it will convert, and after your **Start** converts each one to DCLX in the background. Docling runs in the app, or as a Docling Serve service that you set in `/services`. All background work is visible in `/jobs`. Documents and tables can be put in **collections**; each collection has its own description document.

**Summary**

- `/library add` takes files, folders (recursive by default) and `http(s)://` or `file://` addresses, with filters (`--only pdf,docx`, `--skip pptx`), `--collection <name>` and `--dry-run`.
- It **always** shows an overview first. Nothing is converted before you click **Start**.
- Each file goes to a **converter**: in the app (text formats), in the app with models (PDFs and images, optional install, used first), or **Docling Serve** (one service with a URL and an API key).
- A conversion is a **job** with one item for each file, in `catalogue.sqlite`. `/jobs` shows all background work; `/library jobs` only the library adds.
- Each document is one library item: a DCLX **with the original inside**. The same content is never converted twice; changed content is a new version.
- **Collections** (new): a named, flat group of documents and tables. An item can be in several collections. Each collection has one description document (DCLX) with a short description and topics. `/collections` manages them. Models can read them, and draft a description that you confirm.
- `/library delete` moves a library item to the trash, after a confirmation. `/library reconvert` converts the original inside a DCLX again.

---

## Decisions

Decisions 1–12 come from version 3. Decisions 13–24 were made on 25 December 2026 for this version.

| # | Question | Decision |
| --- | --- | --- |
| 1 | Keep the original inside the DCLX? | **Yes**, always. |
| 2 | Ask before starting? | **Always an overview**, with Start and Cancel. Nothing is converted before Start. |
| 3 | PDFs: models in the app or Docling Serve first? | **In the app first** (if installed), then Docling Serve. |
| 4 | One Docling Serve or a list? | **One**, with a URL and an API key. |
| 5 | Model tool for jobs; may a model add local files? | **Yes** to a read-only jobs tool. **No** model adds local files. |
| 6 | Relative paths | From your **home folder**. |
| 7 | Commands for jobs | **`/jobs`** for all background work; **`/library jobs`** for the library adds. |
| 8 | Delete | **`/library delete <id>`**. |
| 9 | Addresses | `/library add` also takes **URLs and URIs**. |
| 10 | `read_webpage` and a PDF address | It converts **only the PDF at that address**; no other formats, no links followed. |
| 11 | `list_jobs` on by default | **Yes.** |
| 12 | Overview and Start for other kinds of jobs | **Yes, for every kind**, also knowledge compilation. |
| 13 | What can be in a collection? | **Documents and tables.** |
| 14 | Does a folder import make a collection? | **Only on request**, with `--collection <name>` (or the field in the overview). |
| 15 | Structure of collections | **Flat**: no collections in collections. Each member keeps its path inside the collection (`2019/survey.docx`). |
| 16 | Which version does a collection show? | The **current** version of each member. Pinning can come later. |
| 17 | The same content at two paths, then one copy changes | Same content is **one item with two sources**. A changed copy **splits off** as a new item; the other source keeps the old item. |
| 18 | Where are the collection commands? | **`/collections`**, a new command with subcommands. |
| 19 | May a model use collections? | **Read only** at first. Later, knowledge compilation jobs may add items to collections (after their overview and Start). |
| 20 | Description of a collection | Each collection is linked to **one DCLX library item** with a short description and topics. |
| 21 | Who writes the description? | **You**, or a **model on request**: the model drafts, you confirm. Later also knowledge compilation jobs. Each change is a new version. |
| 22 | Where does the description show? | **With its collection** only, not in the document list of `/library`. |
| 23 | Topics | **Free text** now; links to ontology entities later. |
| 24 | Scope of the first pull request | **The whole plan**, in steps of one or more commits each (§13). |

Decisions of this version that did not need a question (change them in the review if needed):

- **Job numbers are integers** (`/jobs show 12`), as Astra proposed: shorter to type than a UUID prefix, and never ambiguous.
- **`/library reconvert`** (Astra §4) is in this plan: it converts the original inside a DCLX again, for example after a Docling update or with the PDF models.
- **No JSON in the catalogue**, as in the clean layout: the options, filters, roots and items of a job are typed tables.
- **A model never sends a file to Docling Serve by itself.** `read_webpage` with a PDF uses Docling Serve only if you have approved that server before (§10).

---

## 1. What is already there, and what changes

The clean layout built much of what version 3 asked for. This plan builds on it.

| Version 3 or Astra asked for | State today | In this plan |
| --- | --- | --- |
| One SQLite database, typed tables, migrations | `db/catalogue.sqlite`, migrations `0001` and `0002` with checksums, one writer thread | New migrations `0003_jobs` to `0008_docling_serve` (§11) |
| `jobs.sqlite` in `assets/jobs/` | – | Jobs in `catalogue.sqlite` (§5) |
| Staging, then publish; crash repair | `storage_operations`: reserve → stage → place → publish, repaired at start | Used for every conversion |
| Convert outside the store lock (v3 §6.3, Astra S1) | `add_document` still holds the lock while Docling runs | **Fixed in step 1** (§6.3) |
| Lists in pages | Keyset pages of 50 for tables, documents and sessions | Also for jobs, job items, collections and members |
| Revision of a list (Astra S2) | Counts all committed storage operations: grows with the history | **A revision counter in step 2** (§11) |
| Size of a page (Astra S3) | Each card has all live versions | **Measured in step 8**, with long histories |
| `list_assets` can't go past 40 (Astra S4) | Model tool without a cursor | **A cursor in step 4**, with the collection filter |
| Durable request receipts (Astra R3) | Receipts in memory only | Each job item has an operation id; publishing it twice gives one version (§5.4) |
| Trash and restore | `move_to_trash`, `restore`, the trash command | `/library delete` uses them; a delete of a whole item (all versions) is added |
| Acquisitions and conversions | Tables `acquisitions` and `conversions` exist (migration 0001), written for web pages | Written for every conversion; `sources` added for identity (§6.2) |
| Collections | – | **New** (§7) |

---

## 2. Commands

Commands use the subcommands of `commands.js`. Arguments can be quoted (`"Field reports/2019 survey.docx"`); options start with `--`; `--` alone ends the options, for a file name that starts with a dash.

### 2.1 `/library`

| Command | What it does |
| --- | --- |
| `/library`, `/library list` | Opens the Library (as now) |
| `/library add <file, folder or address> […] [options]` | §2.4 |
| `/library delete <id> […] [--version N]` | §8 |
| `/library reconvert <id> [--version N] [--via app\|service]` | Converts the original inside the DCLX again; a new version (§6.2) |
| `/library jobs` | `/jobs` for the kind `library_add` only |

Options of `/library add`:

| Option | Meaning | Default |
| --- | --- | --- |
| `--only pdf,docx` | Only these formats. A name is a format (`pdf`, `docx`, `image`…) or an extension (`.md`). | All formats that a converter can read |
| `--skip pptx,image` | Not these formats. Applied after `--only`. | Nothing skipped |
| `--flat` | Only the files in the folder, not in its subfolders | Recursive |
| `--via app` / `--via service` | Only this converter | Automatic (§4.2) |
| `--again` | Convert again, also unchanged content | Unchanged content is skipped |
| `--collection <name>` | Put the new and found items in this collection; made if it doesn't exist | No collection (decision 14) |
| `--dry-run` | Only the overview, without Start | Off |

Examples:

```
/library add ~/papers
/library add ~/papers --only pdf --via service --collection "Tarim Basin"
/library add "Field reports/2019 survey.docx"
/library add https://arxiv.org/pdf/2501.17887 https://en.wikipedia.org/wiki/Tarim_Basin
/library add file:///Users/me/papers/report.pdf
/library add ~/data --skip image,audio --dry-run
```

- `~` and a relative path start from your home folder (decision 6).
- A word that starts with `http://` or `https://` is an address; `file://` is a path (only without a host, or with `localhost`); another scheme is refused: "This kind of address is not supported."
- Unknown options and unknown formats in `--only` or `--skip` are refused before anything is read.

### 2.2 `/jobs`

| Command | What it does |
| --- | --- |
| `/jobs`, `/jobs list` | All jobs: running, waiting for Start, and the last 7 days |
| `/jobs show <n>` | One job, item by item, failed first, with the reasons |
| `/jobs start <n>`, `/jobs cancel <n>` | The same as the buttons of the overview |
| `/jobs stop <n>` | Stops a job. What is done stays. |
| `/jobs resume <n>` | Runs the stopped items again |
| `/jobs retry <n>` | Runs the failed items again |

`<n>` is the job number shown in the lists (`#12`). `/job` is an alias.

### 2.3 `/collections`

| Command | What it does |
| --- | --- |
| `/collections`, `/collections list` | All collections, with their number of members |
| `/collections new <name> [--description "…"] [--topics a,b]` | Makes a collection and its description document |
| `/collections show <name>` | Opens the collection: its description, then its members |
| `/collections add <name> <id> […]` | Puts documents or tables in it (ids such as `08ea0d35`, or references such as `08ea0d35_v1`) |
| `/collections remove <name> <id> […]` | Takes them out. Nothing is deleted. |
| `/collections describe <name> [--description "…"] [--topics a,b]` | Changes the description; a new version of the description document |
| `/collections rename <name> <new name>` | |
| `/collections delete <name>` | Moves the collection and its description to the trash, after a confirmation. Its members stay. |

`<name>` is the name of the collection, case not counted, or the first 8 characters of its id. Names with spaces go in quotes. `/collection` is an alias.

### 2.4 What happens after `/library add`

1. **Scan** in the backend, off the event loop. The command returns a job number at once; the chat shows "Scanning ~/papers… 1,240 files". For addresses, the download is part of the scan (§3.4); the chat says before it starts that a dry run downloads too.
2. **Overview, always**, in the chat and in the Library when it is open:

   > **Add to the library** · #12 · ~/papers, 1 address
   > 166 to convert:
   > · 40 DOCX, 12 PPTX, 3 Markdown, 1 web page: in the app
   > · 110 PDF (about 2,300 pages, about 40 min): in the app with models
   > Skipped: 10 unchanged, 2 already in the library from another folder, 137 not supported (89 .zip, 48 .py), 4 hidden.
   > Collection: none [choose]
   > [Start] [Cancel] [Show the files]

   **Show the files** pages through the items with their format, converter and reason. A check box for each format changes the selection in the backend; the counts are for all pages. When files go to Docling Serve, the overview names the server.
3. **Start** or **Cancel.** Until then the job is `waiting_for_start`. A job that waits 24 hours is cancelled. A dry run ends as `dry_run`, without buttons. Start fails if the overview changed since you saw it (the job has a revision); the overview is shown again.
4. **Progress:** one line in the chat that updates ("Converting 34 of 166 · 2 failed · 3 min left"), and the job in the Library and in `/jobs`.
5. **End:** one line in the chat: "Added 161 documents to the library. 5 failed: /jobs show 12." A system notification when the window is in the background.

---

## 3. Formats and sources

### 3.1 Which converter reads which format

| Group | Formats | In the app | In the app with models | Docling Serve |
| --- | --- | --- | --- | --- |
| **Already DocLang or Docling** | `.dclx`, `.dclg`, Docling `.json` | Checked, then kept, no conversion | same | not needed |
| **Text formats** | DOCX, PPTX, XLSX, ODT/ODS/ODP, HTML, MHTML, Markdown, AsciiDoc, CSV, LaTeX, e-mail, EPUB, JATS, USPTO, MediaWiki, WebVTT, iWork, iCalendar | Yes, with more extras of `docling-slim` | Yes | Yes |
| **Page formats** | PDF, images | No | Yes: layout model, OCR | Yes |
| **Needs other programs** | Old Office (`.doc`, `.ppt`, `.xls`, `.rtf`): LibreOffice. XBRL: Arelle. Audio and video: Whisper. | Old Office if `soffice` is found | same | If the server has them |

Each format is enabled only after a test converts a sample of it (step 1). The extras and their size were measured in step 1; the whole Python environment of the backend is about 340 MB without the group `pdf`. The start time of the backend did not change: Docling loads only in the worker, and docling-core only when a result of Docling Serve is written.

### 3.2 How the format of a file is found

1. By extension, with Docling's own table, so that the app and Docling agree.
2. When an extension has more than one format (`.xml`, `.txt`, `.json`), the first 64 KB decide, with Docling's own check. A `.json` that is not a Docling document is "not supported", not an error.
3. Without an extension: from the first bytes (`%PDF-`, ZIP with `word/`, …). Most will be "not supported".
4. A DCLX is checked before it is kept: it opens, has `document.xml`, and stays inside the size limits (§10).

### 3.3 What a folder scan skips

Hidden files and folders, `node_modules`, `__pycache__`; links to folders (no loops; links to files are read, and the overview shows where they point); files over 500 MB; Office lock files and partial downloads; anything that is not a regular file; the data home of the app itself. A scan stops at 50,000 files and says so.

### 3.4 Addresses

An address is **one document**: the app downloads what is at that address and follows no links on it.

1. **Download** with the code of `fetch_page`, made general: only public addresses, each redirect checked again, 15 MB for HTML and 200 MB for other types, with a time limit. The service **Web pages** in `/services` must be on.
2. **Format** from the content type, then the name in the final address or in `Content-Disposition`, then the first bytes. When they disagree, the item is marked "needs review" in the overview.
3. Then the same as a file. HTML goes through `main_content` first, and the original HTML is kept in the DCLX.
4. **Identity:** the address as typed (`web:<address>`), as for web pages today, so `/library add <url>` and `read_webpage` find the same item. The same SHA-256 is "unchanged". The address after redirects is kept for each acquisition.
5. At most 4 downloads at the same time. Downloads wait in `staging/` until Start; Cancel and the end of a dry run move them to the trash.

Not in this plan: a file with a list of addresses, sites with a login, and letting Docling Serve download the address.

---

## 4. Converters and `/services`

### 4.1 Two new entries in `/services`

| Entry | Kind | On by default | Status line |
| --- | --- | --- | --- |
| **Docling in the app** | In the app | Yes | "Web and office formats", or "Web, office, PDF and images (with models)" |
| **Docling Serve** | Service: URL (default `http://localhost:5001`) and API key | **No** | "Connected · docling 2.x" / "Not reachable" / "Off" |

- `Service` gets `default_enabled`; Docling Serve is off by default.
- **A key for each service:** `service_key(service)` reads that service's key, then its own environment variable (`EARTH_EXPLORER_DOCLING_SERVE_KEY`). Today every key falls back to `EARTH_EXPLORER_WEB_SEARCH_KEY`; that is wrong for a second service. The key goes in `X-Api-Key`, and never into logs, errors or the model's output.
- The settings of the library (`max_file_mb`, `max_download_mb`, `workers`, the time and memory limits) are in `config/services.yaml` under `library:`, with the defaults of this plan.

### 4.2 Which converter gets a file

1. `--via` given: only that converter; a file it can't read is "skipped: not supported by …". No silent fallback to another converter.
2. DocLang or Docling JSON: no converter.
3. Text formats: **in the app**; Docling Serve only if "Docling in the app" is off.
4. PDF and images: **in the app with models** if installed, else Docling Serve if it is on and reachable, else skipped with "Run `npm run setup -- --pdf`, or turn on Docling Serve in /services."
5. Old Office: in the app if LibreOffice is found, else Docling Serve, else skipped with a hint.

The route is chosen in the scan, so the overview shows it, and it is frozen at Start.

### 4.3 In the app: the worker process

- Conversions run in a **worker process**, `python -m earth_explorer.converter`, never in the backend: a conversion can take minutes, use much memory, or crash on a bad file.
- The worker gets "convert this staged file into this folder" as one JSON line, and answers with the title, pages, texts, tables, warnings and Docling's versions, or an error. It stops when its stdin closes, so it stops with the backend. Its environment has no tokens of the app.
- One worker by default (`library.workers`). Time limits: 10 min for a PDF, 2 min for other formats. Memory: the runner reads the size of the worker (`ps`) and ends it above 6 GB. A file that stops the worker twice is "failed: Docling stopped on this file".
- **With models:** `npm run setup -- --pdf` adds the dependency group `pdf` (`docling-slim` with the PDF, model and OCR extras; `ocrmac` on macOS, RapidOCR with ONNX on Linux and Windows, and OpenCV). The app finds the packages with `importlib.util.find_spec`, without importing them. **Changed in step 6:** the models download in `npm run setup -- --pdf`, not on the first PDF, and the worker reads them offline (`HF_HUB_OFFLINE`), so a conversion never goes to the network. Page images at scale 1.5, table structure on, OCR for pages without text. **Measured:** the group `pdf` is about 620 MB and the models about 670 MB; 0.2 to 0.5 s for each page, and 3 to 10 s to load the models; a DCLX is about twice its PDF (the page images are about as large as the PDF); about 2.2 GB of memory for the worker. The estimate uses 0.5 s a page and 10 s to load. The overview estimates the time from the page counts that the scan reads.

### 4.4 Docling Serve

- **Checked in step 7:** `docling.service_client` in the pinned version can't continue a task from a saved id, except through private methods. So `serve_client.py` is a small client of the four endpoints (`/v1/convert/file/async`, `/v1/status/poll/{task}`, `/v1/result/{task}`, `/version`). It asks for Docling's JSON with embedded page images at scale 1.5, and the job writes `save_as_doclang_archive(target, source=original)`, as the worker does.
- At most 4 files at the same time. The task id of the server is saved as soon as the server accepts a file, so a restart polls that task instead of sending the file again.
- A server that is not reachable during a job: its files wait and try again (3 times), then fail. The other files go on.
- The server's Docling version decides the structure. Each version records the converter and versions, so such items can be found and converted again with `/library reconvert`.

---

## 5. Jobs

### 5.1 One job module for all kinds

`earth_explorer/jobs.py` knows nothing of conversions. A **kind** registers: a title, the name of its items, a **plan** function (the scan, which fills the items and the overview), a function that does one item, a recovery function, and its limits.

| Kind | Items | Built in |
| --- | --- | --- |
| `library_add` | files and addresses to convert | this plan |
| `library_reconvert` | versions to convert again from their original | this plan |
| `ontology_ingest` | versions to read for the ontology | ontology plan |
| `knowledge_compile` | changes to propose, such as members of collections and their descriptions | later (decisions 19, 21) |

**Every kind has an overview and waits for Start** (decision 12): a job starts in `scanning`, its plan fills it, and it is `waiting_for_start` until Start or Cancel. The module has no other way to start a job, so a later kind can't skip it. A test with a second, fake kind checks this.

### 5.2 States

- **Job:** `scanning` → `waiting_for_start` (or `dry_run`, or `failed`, or `cancelled`) → `running` → `done`, `done_with_errors`, `failed` or `stopped`. After a restart, `scanning` starts the scan again, and `running` goes on.
- **Item:** `waiting` → `running` → `publishing` → `done`; or `skipped`, `failed`, `stopped`, `retry_wait`, `needs_review`.

### 5.3 Who does the work

- A **runner** in the backend (an asyncio task) takes waiting items of running jobs, fairly between jobs, and gives each to its kind. In the app: one worker process. Docling Serve: up to 4 at a time.
- Each item has a **lease** (10 min, extended while it works) and a generation. After a crash, items with an old lease go back to `waiting` with the next generation; their results of an older generation are not kept.
- **Stop:** waiting items become `stopped`; the worker is ended; a Docling Serve task is cancelled if the server can, else its result is not kept. Once an item is publishing, Stop waits for it.

### 5.4 Publishing an item once

Each item has an **operation id**. Publishing uses the existing storage operations (reserve → stage → place → publish) with that id. Publishing the same item again finds the committed operation and does nothing: one item never gives two versions, also after a crash or a restart (this is the durable receipt that Astra's R3 asked for, for jobs).

### 5.5 Endpoints

| Endpoint | Gives |
| --- | --- |
| `POST /api/library/add` | With `sources` and options: starts a `library_add` job, returns its number. With `url` only: reads one web page at once, as now (**Add web page**). |
| `POST /api/library/reconvert` | Starts a `library_reconvert` job |
| `GET /api/jobs` | A page of jobs (`kind`, `cursor`, `limit`), newest first, with counts by state |
| `GET /api/jobs/<n>` | One job: request, overview, counts, revision |
| `GET /api/jobs/<n>/items` | A page of its items (`state`, `cursor`, `limit`), failed first |
| `POST /api/jobs/<n>/selection` | Changes the formats or the collection in the overview; returns the new revision and counts |
| `POST /api/jobs/<n>/start` (with the revision), `/cancel`, `/stop`, `/resume`, `/retry` | Changes a job |

The views ask once a second while a job is open and running, and every 10 s for the line in the chat; nothing when the view is hidden.

### 5.6 When an item is done

- It is a library item and shows in `/library` at once; with `--collection`, also in its collection.
- The session in which you typed the command gets an `asset` entry, created or updated, as for web pages now (also when its window was closed).
- Later, with the ontology: an `ontology_ingest` job for the new version, grouped and waiting for Start.

---

## 6. Library items from files and addresses

### 6.1 What a version records

Everything in typed tables (migration 0001 has most of them):

- `document_versions`: format, pages, texts, tables.
- `acquisitions`: where the original came from (file path or address), the address after redirects, its SHA-256 and size, when.
- `conversions`: converter (`app`, `app_models`, `service`, `import`), Docling and docling-core versions, the server, `success` or `partial`; new: the job and item, and the warnings (`conversion_warnings`).
- **Title:** the document's own title (properties, PDF metadata, `<title>`, first heading), else the file name without extension.

### 6.2 Identity: same, changed and copied content

A **source** is a path or an address (`sources`: kind and locator). A source is **bound** to one item at a time (`source_bindings`, with the time of binding and unbinding).

| Case | Result |
| --- | --- |
| Same source, same SHA-256 | Skipped: "unchanged" (unless `--again`) |
| Same source, other SHA-256, the item has only this source | A new version of the item |
| Same source, other SHA-256, the item has other sources too | **The source splits off** (decision 17): a new item for the changed copy; the other sources stay with the old item. The overview says "1 copy changed: becomes a new item". |
| New source, same SHA-256 as an item | Skipped: "already in the library as “…”". The source is bound to that item; with `--collection`, the item goes in the collection with the new path. |
| A source of an item in the trash | The overview says "1 was in the trash" and offers to restore it instead of converting again. |
| `--again`, or `/library reconvert` | A new version, also when unchanged. Reconvert uses the original inside the DCLX, so it works when the file is gone. |

The SHA-256 is computed in the scan, outside any database transaction (**measured:** 2.6 GB/s). **Changed:** the file is not copied to `staging/` before conversion. The SHA-256 of the original inside the new DCLX is compared with the scan's; if the file changed since Start, the item is `needs_review` and nothing is saved.

### 6.3 Converting outside the store lock (Astra S1)

Today `add_document` holds the store lock while Docling runs: a page of 3 s stops every other save.

1. `stage_document()` gives a new folder in `staging/`. The converter writes `document.dclx` there, without the lock.
2. `publish_document(origin, staging, facts)` takes the lock, finds the item by its source again inside the lock, adds the version and places the folder, as now.

`save_webpage` uses the same two parts. Test: a conversion that blocks does not stop another save.

### 6.4 The DCLX

- `save_as_doclang_archive(target, source=<original>)`: the original inside, page images, pictures.
- `.dclx` input: checked, then kept as it is. `.dclg` and Docling JSON: saved as DCLX, with the file as the original.
- A DCLX larger than the viewer's limit (200 MB) can't be shown; the Library says so.

---

## 7. Collections

### 7.1 What a collection is

- A **name** (unique, case not counted), an id, and the times of creation and change.
- **Members:** documents and tables (decision 13), each with an optional **path** inside the collection (`2019/survey.docx`, from a folder import), the time it was added, and who added it (you, a job). An item can be in many collections; a collection can't contain collections (decision 15).
- A member is shown in its **current** version (decision 16). A member in the trash stays in the collection, shown as "in the trash"; restoring it brings it back.
- **A description document** (decision 20): one DCLX library item for each collection, with the name as title, a short description, and the topics as a list. Topics are free text now (decision 23), and also in SQL (`collection_topics`), so that lists can be filtered by topic. When the ontology exists, a topic can be linked to an entity.

### 7.2 The description document

- It is made with the collection, also with only a name, and it is a normal document asset with the origin type `collection`: it has versions, it can be opened in the viewer, and `read_document` can read it.
- Each change (`/collections describe`, an edit in the view, a confirmed draft of a model, later a knowledge compilation job) is a **new version**, so the history of the description is kept.
- It shows **only with its collection** (decision 22): it is left out of the document list of `/library`, out of `list_assets`, and it can't be put in a collection.
- It is written with docling-core in the app (a title, a paragraph, a list), without Docling's converters, so it needs no worker.

### 7.3 Views

- A new **Collections** view (`/collections`): the collections in pages, with their member counts and topics; a **New collection** button.
- **A collection:** its description (with **Edit**) at the top, then its members in pages, documents and tables together, with their paths; filter by kind; **Remove from collection**.
- **Library and Assets:** each card shows the collections of the item, and has **Add to collection…**; both lists get a filter by collection.
- The overview of `/library add` has the collection field (§2.4).

### 7.4 Models

- **Read only** (decision 19): a new tool `list_collections` (in pages); `list_assets` gets `collection` and a cursor (Astra S4), so a model can go through all members of a collection.
- **Drafting a description** (decision 21): the tool `propose_collection_description(collection, description, topics)` writes nothing. It shows the draft in the chat with **Save** and **Cancel**; only Save makes a new version. The model is told to use it only when you ask for a description.
- Later, `knowledge_compile` jobs can propose members and descriptions; they wait for Start like every job.

### 7.5 Deleting a collection

`/collections delete` and the view show the number of members and ask first. The collection and its description document go to the trash; the members stay in the library. The trash command can restore both.

---

## 8. `/library delete`

1. **Find:** a full id, or its first 8 characters. A table is refused: "This is a table; delete it in /assets." A collection description is refused: "Delete the collection with /collections delete."
2. **Overview, then confirm:** the title, number of versions, size, the sessions that used it, its collections, and running jobs that write to it.

   > **Move to the trash:** “Junggar Basin – Wikipedia” (08ea0d35), 2 versions, 1.4 MB
   > Used in 2 sessions: “Sedimentary basins” (24 Dec), “Tarim” (22 Dec). In 1 collection: “Tarim Basin”.
   > [Move to the trash] [Cancel]

3. **Move** with `move_to_trash`: one version with `--version N`, or all versions (new: a delete of the whole item moves each version, in one confirmation). Refused while a job publishes to it.
4. The sessions keep their entries; a session that opens the item shows "This document is in the trash." Collections keep the member, shown as in the trash. The file on your disk is never touched.
5. The delete button of the Library view gets the same confirmation. Models can't delete.

---

## 9. Models

- No tool adds local files (decision 5).
- **`read_webpage` also reads PDFs** (decision 10): only the PDF at that address, by its content type or first bytes. Other formats: "This address is a DOCX file. Ask the user to add it with /library add." The same routing as §4.2; Docling Serve only if you approved that server before (§10). Refused over 100 pages or 50 MB ("Ask the user to add it with /library add"). The limits apply also when the item is found again without a download. It runs inside the tool call, with progress in the chat.
- **`list_jobs`** (read only, on by default): jobs with counts, an optional `kind`, and the failed items of one job, in pages, without paths outside the library or keys.
- **`list_collections`**, **`list_assets`** with `collection` and a cursor, and **`propose_collection_description`** (§7.4).
- No tool deletes, starts, stops or approves anything.

---

## 10. Safety and privacy

- **Files to a server.** The overview names the server when files go to it. A server that is not on this computer needs **one approval for each address** the first time, and an encrypted connection (`https`); `/services` shows "Files are sent to this server". A model's `read_webpage` never sends a PDF to a server that you haven't approved.
- **Paths:** the backend resolves each path itself, reads only regular files, refuses the data home, and trusts no path from the renderer. Dropped files come through `webUtils.getPathForFile` in the preload script.
- **Untrusted files:** Docling runs in the worker with time and memory limits. Archives (DCLX, DOCX, XLSX…) are checked for their number of entries and unpacked size before they are read (set in step 1: at most 20,000 parts and 2 GB unpacked).
- **Disk space:** the overview shows the space needed and free; a job pauses with a reason when free space is low, and goes on when you resume it.
- **Confidential files:** the DCLX keeps the original (decision 1), so a confidential file is then also in the data home.

---

## 11. The catalogue: migrations `0003` to `0008`

After the review in the app, `0009_session_titles` was added too (§16.2).

As built: `0003_jobs`, `0004_library_add`, `0005_collections`, `0006_addresses_and_reconvert`, `0007_pdf_pages` and `0008_docling_serve`, each with a backup before it runs. The tables below are the design; the differences are noted.

Typed tables, foreign keys to `versions` and `assets`, times as in the other tables, no JSON.

| Area | Tables |
| --- | --- |
| Jobs | `jobs` (number, kind, state, title, session, created, approved, ended, revision, approved revision, expires), `job_items` (job, ordinal, state, operation id, attempts, generation, lease until, retry at, error code, reason), `job_attempts` (item, generation, started, ended, worker, outcome, message). As built, the task on Docling Serve is in `service_task` and `service_url` of the items of each kind |
| Library add | `library_add_options` (job, flat, dry run, again, via, collection), `library_add_filters` (job, format, only or skip), `library_add_roots` (job, locator, kind), `library_add_items` (job, ordinal, root, locator, relative path, bytes, modified, sha256, format, selected, route, expected asset, staging folder, result asset and version) |
| Identity | `sources` (id, kind, locator), `source_bindings` (source, asset, bound, unbound; one open binding for each source) |
| Conversions | new columns of `conversions` (job, item); `conversion_warnings` (asset, number, ordinal, page, code, message) |
| Collections | `collections` (id, name, description asset, created, updated, state), `collection_members` (collection, asset, path, added, added by job or you), `collection_topics` (collection, ordinal, topic) |
| Services | As built, not a table: the approved addresses of Docling Serve are in `services.yaml` under `approved`, with the other settings of the service |
| Lists | `list_revisions` (list, revision): one counter for each list, raised in the same transaction as each change (Astra S2) |

- `assets.origin_type` gets `file` and `collection`. SQLite can't change a `CHECK`, so the migration rebuilds `assets` (copy, drop, rename, indexes again) in one transaction, and a test runs it on a catalogue with data.
- Indexes for each page query, checked with `EXPLAIN QUERY PLAN` in the tests (as in `test_pages.py`).

---

## 12. Tests

| Test | Checks |
| --- | --- |
| Commands | `/library add ~/a "b c" https://x --only pdf --collection "T B"`, `--` before a dash name, unknown options; `/jobs show 12`; `/collections new "Tarim Basin" --topics a,b`; suggestions and `/help` for the new subcommands |
| Scan | Formats from extensions and content; hidden, lock, large and non-regular files skipped; links to folders not followed; `--only`, `--skip`, `--flat`; relative paths from home; the 50,000 limit |
| Formats | A sample of each enabled text format converts to a DCLX with `document.xml`, the original inside, the title and tables |
| Worker | A crash on one file, a file that stops it twice, the time limit, the memory limit; the worker stops with the backend |
| Store lock | A blocked conversion and a web page save at the same time: the save doesn't wait |
| Identity | All cases of §6.2, for files and addresses, including a copy that splits off and a file that changes after Start |
| Jobs | No kind starts without Start (a fake second kind tries); a stale revision at Start; Cancel, Stop, Resume, Retry; dry run; a backend restart while scanning and while running; leases and generations; one version per item after a crash between rename and commit; `/library jobs` only shows `library_add` |
| Collections | New, add, remove, rename, describe (a new version each time), delete and restore; documents and tables; a member in the trash; paths from a folder import; the description is not in `/library`; the model's draft is written only after Save |
| Addresses | A fake site: PDF, DOCX, HTML, a redirect to a local address (refused), too large, a PDF without its content type, a type that disagrees with the bytes |
| `read_webpage` | A PDF address converts only the PDF; a DOCX refused with the hint; no converter ready; over 100 pages refused, also when found again; no unapproved server |
| Docling Serve | A fake server with `/health` and the asynchronous API: a DCLX is saved and names the server; not reachable; a restart polls the saved task; the key is sent in `X-Api-Key` and never shown |
| `/services` | Docling Serve off by default; a key for each service; the approval of a remote server; the status with and without models |
| Delete and reconvert | By id and prefix; a table and a description refused; one version and all versions; refused while publishing; reconvert from the original after the file is gone |
| Paging | Jobs, items, collections and members: no row lost or shown twice while a job adds items; the revision counter |
| Docs | Every new command, subcommand, tool, endpoint, IPC channel, table and column is documented (the existing doc tests) |
| By hand | A folder of 50 mixed files and 3 addresses into a new collection: with the PDF models in the app, and with a local docling-serve |

---

## 13. Steps

All steps go in one pull request (decision 24), with one or more commits for each step. Each step ends with all tests passing.

| Step | Contents | Done when |
| --- | --- | --- |
| **1. Converter and store** | Extras of `docling-slim` for the text formats (measured); format detection; the worker process; `stage_document` and `publish_document` (S1); `sources` and bindings; DCLX, DCLG and Docling JSON input | A DOCX, PPTX, XLSX, Markdown and HTML file each give a DCLX with the original; a blocked conversion doesn't stop a save |
| **2. Jobs** | Migration 0003; `jobs.py` with kinds, plan, approval, revision, runner, leases, generations, operation ids; the list revision counter (S2); `/jobs` with its subcommands; the Jobs view; `list_jobs` | A fake second kind can't start without Start; a restart in the middle gives one version per item |
| **3. Files and folders** | `/library add` for files and folders, with filters, dry run and routing; the overview with format check boxes and Start; progress in the chat; Add files… and drop; Show in folder; notifications | A folder of mixed files converts in the background, and the overview matches the result |
| **4. Collections** | Tables and description documents; `/collections`; the Collections view; collections on library and asset cards and filters; `--collection`; `list_collections`, `list_assets` with a cursor (S4), `propose_collection_description` | A folder import fills a collection with paths; a model's draft is saved only after Save |
| **5. Addresses, delete and reconvert** | General download; addresses in `/library add`; several addresses in **Add web page**; `/library delete` of a version or a whole item; `/library reconvert` | PDFs and office files from the web; delete and restore with collections |
| **6. PDFs in the app** | Group `pdf`; `npm run setup -- --pdf`; page images; page counts and time estimate; model download message; limits; PDFs in `read_webpage` | Text and scanned PDFs convert offline after setup |
| **7. Docling Serve** | The two `/services` entries; a key for each service; routing; the client with saved task ids; approval of remote servers | A fake and a real local docling-serve convert a folder |
| **8. Docs and release check** | All docs (commands, guide, tools, services, data, database, API, code); measurements (S3, sizes, times); the check by hand; the PR description | The by-hand check of §12 passes, and the numbers are in this plan |

---

## 14. Results of the steps

All 8 steps are in the pull request, each in one or more commits. All tests pass: 131 Python tests (one is skipped where Docling's models are installed) and 47 npm tests.

**The check by hand (§12):** a folder of 51 mixed files (each text format, 7 PDFs with text, tables and scans, and Markdown, HTML and CSV files with different content) and 3 public addresses (a Wikipedia page, an arXiv PDF, a Markdown file), into a new collection, in a new data home:

| Converter | Scan | Conversion | Result |
| --- | --- | --- | --- |
| In the app, with the PDF models | 20 s, with the 3 downloads | 32 s for 54 files (48 pages of PDF; estimate "less than a minute") | 54 new documents, all in the collection |
| Docling Serve 1.43.0 on this computer, `--via service --again` | a few seconds, with the check of the server | 9 s for 51 files, 4 at a time; after the fix below, `/jobs retry` did the 5 files that had hit the bug in 1 s | 46 new versions in a second collection; 5 PDFs failed with the server's own error (its RapidOCR models don't load under its PyTorch), which the job showed as the reason |

The check found two bugs, both fixed with a regression test: folders in the trash could collide when several threads moved folders in the same second (a `FileExistsError` with 4 files on Docling Serve at the same time), and a job title said "and 3 mores".

**Limitations, as built:**

- A job card in the chat doesn't survive a restart of the app; the job does, and `/jobs` shows it. The answer to `/jobs retry` shows the state at that moment.
- The chat asks for the progress of a running job every second, then every 2 seconds.
- The Add files… dialog picks only folders on Windows and Linux, where a dialog can't pick files and folders together; drop files instead.
- Downloads of finished jobs go to the trash at the next `/library add` or at the next start, not at once.
- A changed web page is always a new version, never a new document.
- When the content type and the name of a download disagree, the address is skipped with the reason, not marked for review.
- `read_webpage` converts PDFs in the worker of the jobs. Stop on a job item that waits for the worker can end the model's conversion that runs at that moment; the model then gets "Docling stopped".
- Old Office files need Docling Serve: LibreOffice in the app is not part of this pull request.

## 15. Questions left

None. Items marked **(to measure)** or **(to check)** are settled in their step, and their results are written into this plan.

---

## 16. Post-implementation

26 December 2026. Pull request [#2](https://github.com/PeterStaar-IBM/earth-explorer/pull/2), branch `library-add`: 20 commits after this plan (`5be5977`), not merged yet.

**The way of working, for every step and change:**

1. Build it, with tests for the new parts. For a fix, check that its test fails without the fix.
2. Run all tests: the Python tests (`unittest`), the npm tests, and the strict build of the documentation site.
3. Check it in the real app on a scratch data home, driven through the Chrome debugging port, with screenshots. Your data is not used.
4. Update `docs/` in the same commit (the doc tests compare them with the code).
5. Commit with `git commit -s`, without the Astra reviews or `.references/`, and push to the pull request.

### 16.1 How each step was executed

| Step | Commits | What was done | How it was checked |
| --- | --- | --- | --- |
| **1. Converter and store** | `238710e`, `2673a15` | Conversion in its own folder in `staging/`, outside the store lock (S1); the asset is found again inside the lock. Extras of `docling-slim` for the text formats (10 MB, no PyTorch). `formats.py` finds the format with Docling's own check. `converter.py` in a worker process (`workers.py`) with a time limit, a memory limit of 6 GB, and none of the app's keys | `test_store`: a conversion does not hold the store lock, and two conversions of the same document at once give two versions. `test_converter` (14 tests): each text format has a sample that converts with its original inside; the limits end the worker and what it started |
| **2. Jobs** | `e9b88c7` | Migration `0003`. `jobs.py`: kinds, overview, Start with the revision that was shown, lanes, generations, leases, one commit for each item (R3). `list_revisions` (S2). `/jobs`, `/library jobs`, the Jobs view, `list_jobs` | `test_jobs` (17 tests): nothing runs before Start, every kind waits for Start, a restart gives out again what ran, an old answer is not kept. `test_store`: a job item is saved once |
| **3. Files and folders** | `fb3a2b8` | Migration `0004`. `/library add`, Add files… and a drop make a `library_add` job. The scan finds format, size and SHA-256, and what each file becomes (`store/sources.py`). The overview with a check box for each format | `test_library_add` (10 tests): a folder of mixed files; same, changed and copied files; a file that changes after the scan needs review; a damaged file fails and the rest goes on |
| **4. Collections** | `acea105` | Migration `0005`. Collections with members and their paths, and a description DCLX with a new version for each change. `/collections`, the Collections view, `--collection`. `list_collections`, `list_assets` with a cursor (S4), `propose_collection_description` (saved only after Save) | `test_collections` (6 tests): the description and its versions, members, delete and restore, what a model can read and propose |
| **5. Addresses, delete and reconvert** | `eda6ca6` | Migration `0006`. Downloads of public addresses in the scan. Several addresses in Add web page. `/library delete` with a confirmation. `/library reconvert` | `test_library_more` (5 tests): addresses, delete, a document that a job writes to is not deleted, reconvert |
| **6. PDFs in the app** | `ed1067b` | Migration `0007`. The group `pdf` and `npm run setup -- --pdf`. Page images, OCR, page counts and a time estimate (0.5 s a page and 10 s to load). `read_webpage` reads PDFs | `test_pdfs` (6 tests): text and scanned PDFs in a folder, the worker never downloads models. Measured: 17 pages in 13 s |
| **7. Docling Serve** | `384ad9e` | Migration `0008`. Two `/services` entries; a key for each service; https and approval for a server that is not on this computer. `serve_client.py`, with the task id saved, so that a restart never sends a file twice | `test_docling_serve` with a fake server: keys and approval, routes, a saved task is not sent again, failures. Docling Serve 1.43.0 on this computer |
| **8. Docs and release check** | `d90f9f9`, `d0578a1` | All docs; the measured values; the check by hand of §12, with the results in §14. Two bugs that the check found: folders in the trash that collided between threads, and "and 3 mores" | §14 |
| **CI** | `97206ad` | `checks.yml`: a push runs only on `main`, a pull request runs once, and a new push cancels the older run | The next runs of the pull request |

### 16.2 After the review in the app

You looked at the app after step 8 and asked for these changes.

| Commit | What you asked | What was done | How it was checked |
| --- | --- | --- | --- |
| `358a7ef` | The Library view did not update when an add ended | The job card calls `onEnd` once, and an open Library loads its list again, with the same filter. The card waits until the session log has each new document | In the app: a job with the Library open |
| `51888e3` | A cleaner Library (part of option A) | `GET /api/library` takes `query`: text in the title, the path or address, or a collection name. Commands that only open a view no longer name a session, and paths start with `~`. Migration `0009_session_titles` empties the session index, so it is made again | Tests of the filter and of the titles; in the app |
| `b3fa978` | Cleaner displays; no Add files… and Add web page buttons; a folder dropped on the chat types its path | Rows grouped by folder, a ⋯ menu and a filter. A drop on the message box types the absolute paths, in quotes when they have a space. Commands that open a view are one quiet line; the job card shows its kind, time and result | In the app, with drops of files and folders through the debugging port |
| `7b15910` | No Show in folder and no local paths; a flat list; thumbnails of the first page | One flat list of rows. `POST /api/library/thumbnail` makes a WebP of at most 96 × 128 pixels from the first page image, kept in `thumbnails/<id>_v<n>.webp`. A document without page images shows its format (HTML, MD, DOCX…). No paths in the list, the document view or the job card; `library:showSource` is gone | `test_thumbnails` (4 tests). In the app: 8 PDFs with their first pages, other documents with their format, and no path on the page |
| `fb853d3` | The document view: the whole width, the pages first, no Library header, a smaller back button, no help text | An open document fills the view, under one bar with **←**, the title and file line, and **Pages**, **Text** and **Both**. A PDF opens on its pages | The viewer test for each choice. In the app: a Markdown file, a PDF, Both, and back |
| `9e74561` | The chat must know what it shows: "who are the authors of the current document?" | Each question sends the open document (Library) or table (Assets) as `screen` in `POST /api/chat`. The backend adds one line with the title and id from the library to the system prompt, and a `screen` trace entry to the session log | An integration test with a fake model. In the app, with qwen4:35b in Ollama: the model read the open paper with `read_document` and named its five authors |
| `448bbd1` | An open paper said 4 pages, its row 14 pages; you chose "Keep the complete version current" | Cause: with `--again`, Docling Serve failed on 10 of 14 pages, and the partial result became the current version 2. Now a partial conversion of the same original as a complete current version is not saved (`--again` and `/library reconvert`); the item fails with the first problem. A new or changed file keeps its partial conversion | A test with a fake server that answers `partial_success`; it fails without the fix |

### 16.3 Changes from the plan

| The plan | As built | Why |
| --- | --- | --- |
| Step 3: Add files… and drop. Step 5: several addresses in **Add web page** | Both buttons are gone. `/library add` in the chat does both; a drop on the Library view still adds files, and a drop on the message box types the paths | Your review: the chat does this easily |
| Step 3: Show in folder | Gone, and the app shows no local paths: a file shows its name only | Your review |
| §7.3: each card shows its collections and **Add to collection…** | A flat list of rows: a thumbnail, the title, one line of facts, the collections as chips, and **Add to a collection…** in the ⋯ menu | Your review |
| §11: migrations `0003` to `0008` | Also `0009_session_titles` | The new session titles |
| Not in the plan | `thumbnails/` in the data home (pictures only; made again when missing), the **Pages · Text · Both** choice, and `screen` in `POST /api/chat` | Your review |
| §6.1: each conversion is a new version, the newest is current | A partial conversion of the same original as a complete current version is not saved | Your decision, 26 December 2026 |
| Decision 24: the whole plan in one pull request | Kept, with the 7 changes after the review in the same pull request | — |

### 16.4 State at the end

- **Tests:** 138 Python tests (1 is skipped where Docling's models are installed) and 53 npm tests pass. The strict build of the documentation site passes.
- **CI** on `448bbd1`: Desktop checks and Documentation site pass. The run on `9e74561` did not start: GitHub had no macOS arm64 runner for 15 minutes.
- **The pull request description** has all the changes of §16.2.

### 16.5 Limitations, as built

These replace the list in §14 where they differ.

- The Add files… dialog of §14 is gone, so its limitation on Windows and Linux no longer applies.
- **Partial versions that are already saved stay current.** The new rule does not change them. Repair one with `/library reconvert <id> --via app`. In the scratch home of the check, the paper `2305.03393v1.pdf` still has its partial version 2 as current.
- **A partial version is not marked.** Its row shows the page count of the PDF (14), not the pages that were converted (4). The warnings are only in `conversion_warnings`. The line above an open document counts the page images, so the two lines can differ for such a version.
- **doclang 0.11.0** keeps up to two extensions in the name of the original, so `2305.03393v1.pdf` becomes `source.03393v1.pdf` in the DCLX. The full name is in `source-metadata.xml`, and `/library reconvert` still works. This is for doclang to fix.
- The model knows only an open document in the Library or an open table in Assets, not the globe, a collection or the Jobs view.
- **Pages**, **Text** and **Both** load the viewer again, and each document opens on its pages.
- Docling Serve 1.43.0 fails on pages that need OCR (its RapidOCR models do not load under its PyTorch). This is an error in that server.
- Desktop checks on macOS arm64 runners can wait long in the GitHub queue.
- From §14, still true: a job card in the chat does not survive a restart (`/jobs` shows the job); the chat asks for progress every 1 to 2 seconds; downloads of finished jobs go to the trash later; a changed web page is always a new version; a download whose type and name disagree is skipped; `read_webpage` shares the worker with the jobs; old Office files need Docling Serve.

### 16.6 Left open

- Merge the pull request: your decision.
- If you want it: mark partial versions in the Library ("partial · 4 of 14 pages"), with their warnings under **Versions**, and one page count for both lines.
- Report the naming of the original to doclang.
- The Astra reviews (`2026-12-25-library-add-review-by-astra.md`, `2026-12-25-clean-layout-review-by-astra.md`) stay untracked in `.plans/planned/`.

---

## 17. Post-implementation review by Astra

27 December 2026 · Reviewed commit `12c7504` · **Pending independent review by Claude**

### 17.1 Scope, verification and recommendation

**Recommendation for the reviewed revision — request changes before merging PR #2.** Resolve L1–L5 first. They affect control over external transfers, source identity and information sent to models. Establish correct source-to-version links before ontology ingestion depends on them.

Keep the shared SQLite catalogue, typed migrations, worker isolation, conversion outside the store lock, publication receipts, revision counters and paged `list_assets`. The simplified Library, thumbnails and open-document context in §16.2 are useful improvements. Keep the protection against replacing a complete conversion with a partial conversion of the same input.

- All 53 entries in `npm test` passed, including the Python suite invoked by the Node wrapper. The strict MkDocs build passed. The extra checks below exercised cases outside that suite.
- Astra used disposable homes, controlled converters and a mock service client. No real files went to an external converter. The interactive Electron checks and live Docling Serve run reported in §16 were not repeated. Later picture and vision work is outside this review.
- Links below point to the reviewed revision. §17.2 records observed behaviour. §17.3 distinguishes code-inspection risks and known limitations from reproduced failures. No corrective changes are implied by this entry.

### 17.2 Reproduced failures and regression tests

#### L1 · P0 · Changed bytes reach the upload client before verification

Scan a Markdown file containing `# Begin`, replace it with `# Other` of equal length, then start the job. The mock submission received `# Other`. [LibraryAdd.run](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L828) checks size before conversion and the embedded digest afterwards. Rejecting publication cannot retract an upload.

**Fix and test.** Revise §6.2. Immediately before conversion, copy the approved input to private staging while hashing it. Recheck path eligibility and compare the digest with the manifest. On mismatch require review before invoking any converter. Convert and embed that same verified copy. Assert zero submissions and no new version for a same-length change. Repeat with a source change during staging.

#### L2 · P0 · The approved job does not pin its server

The [overview](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L234) named `one.example`. Switching configuration to another approved endpoint before Start caused the mock [service client](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L775) to use `two.example` with the same job revision. This and L1 were observed in the same controlled run.

**Fix and test.** Bind the normalized endpoint and conversion profile to the approved manifest for imports and reconversions. Check both the approved destination and its current permission at Start, execution, retry and recovery. Changing either must invalidate approval before submission. Test endpoint-only and input-only changes independently, including two previously approved endpoints. Never persist a credential in the manifest.

#### L3 · P0 · A historical digest can link to unrelated current content

Import `a.md` containing Alpha as v1, update it to Bravo as v2, then import `b.md` containing Alpha. The job recorded a successful link to **v2, Bravo**. The bound current digest differed from the incoming file. [with_digest](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/store/sources.py#L71) searches every live version while the [link result](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L836) uses the latest version. Collections follow the current version, so the discrepancy propagates.

**Fix and test.** Require `q.number = a.current_number` for ordinary current-document deduplication. When only a historical version matches, create a separate logical item for the incoming content. Reuse a verified compatible artifact if useful. Assert that the bound source, reported version, collection member and incoming digest all agree. Include the same case with multiple candidate assets.

#### L4 · P0 · A planned duplicate bypasses revalidation

Import Alpha, scan another copy, then change the copy to Bravo before Start. The job completed and bound the changed file to Alpha. [link_source](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/assets.py#L1132) can mutate the binding before [the caller](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L828) checks the source. Link and unchanged outcomes return early.

**Fix and test.** Validate every selected source before changing bindings, acquisitions or collection membership. Re-evaluate identity under the writer after verification. Require renewed review if the planned association changes. Cover duplicate, unchanged-with-collection, missing and changed inputs. Assert no binding or membership change on failure.

#### L5 · P0 · Model-facing job summaries expose local paths

For a file outside the simulated user home, the actual `list_jobs` response contained its full absolute path. [Job creation](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L319) uses the first source as the title. [job_for_model](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/tools.py#L1555) forwards that title and the job message. A shortened home path can also disclose private directory names.

**Fix and test.** Construct model responses from allowlisted fields such as job number, kind, counts and state. Generate a neutral title. Map errors to safe explanations and sanitize any retained names, messages and URL parameters. Test both list and failed-item results with distinctive path components and mock secrets. Verify none survive in the serialized response.

#### L6 · P1 · Delete can move versions absent from the confirmation

Preview deletion of a document with v1, save v2, then confirm the original request. The preview listed one version and the store moved two. [The endpoint](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/main.py#L339) and [delete_documents](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/assets.py#L830) resolve the targets separately. The single-version UI path also calls the store directly without the same busy-job checks.

**Fix and test.** Bind confirmation to an exact set of asset UUIDs and version numbers. Recheck that set and conflicting jobs under coordinated mutation before the first move. Require a new preview on change. Route both UI and command deletion through the same validation. Test a concurrent save, a job starting after preview and deletion from the version menu.

#### L7 · P1 · Screen context combines an old reference with the current title

Open Alpha v1 after Bravo v2 exists. [screen_note](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/models.py#L85) returned the v1 ID with the title Bravo. This affects the open-document feature in §16.2.

**Fix and test.** Prefer the selected version's title, falling back to the asset title. Check viewer, model description, citations, source URL and page counts against the same version. Add a two-title integration test that inspects the actual model prompt and trace.

#### L8 · P1 · Cached web reads bypass format checks

A recently imported Markdown URL reached the cached document reader through [read_webpage](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/tools.py#L1360). The probe used a stub document reader to confirm dispatch. Inspection also found that the cache branch checks page count without checking the original byte limit. [save_pdf](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/tools.py#L1331) currently requires the local worker despite the approved-service fallback in §9.

**Fix and test.** Share HTML/PDF eligibility and original-size and page limits between cache and download paths. Test cached Markdown, oversized PDFs, the exact limits and explicit refresh. Implement the approved fallback with L2 protections or explicitly document a local-only decision. Keep the model unable to approve a destination.

### 17.3 Findings from code inspection and known limitations

| ID | Finding | Proposed change and verification |
| --- | --- | --- |
| **L9 · P1** | §16.1 overstates remote submission guarantees. [Submission precedes saving the task ID](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L787), and a forgotten task can trigger resubmission. Local publication receipts cannot prevent a second upload. | Record submission intent first. Reconnect to known tasks. Use server idempotency where available and surface uncertain acceptance before a potentially billable retry. Simulate a crash after acceptance but before saving the ID, plus an expired task. Correct the guarantee in §16. |
| **L10 · P1** | [Generation validation](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/jobs.py#L219) occurs when recording the outcome, after the kind can already have published or changed bindings. The single-backend lock and operation receipts reduce exposure. | Check ownership, generation, cancellation and approved revision at the transition to publishing. Fence stale attempts before side effects. Test Stop and loss of ownership immediately before publication, and verify Stop waits once publication begins. |
| **L11 · P1** | [Lane selection](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L711) puts a same-scan duplicate in the worker lane while the original may run in the service lane. Ordering across the lanes is not guaranteed. | Record a dependency on the item producing the digest. Delay linking until publication. Define promotion or failure when the producer fails or is deselected. Block the first mock service conversion and verify exactly one conversion and two correct bindings. |
| **L12 · P1** | §16.5 acknowledges invisible partial versions. [The complete-version guard](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/assets.py#L247) protects an existing successful conversion of identical bytes. New or changed partial documents can still look complete. | Show status and diagnostics in rows, viewer, history, model tools, screen context and future ontology evidence. Distinguish original, converted and rendered pages. Display “partial” alone when coverage is unknown. Test a partial first import and qualify negative research findings. |
| **L13 · P1** | [The renderer job card](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/frontend/renderer/job-card.js#L121) writes session asset events after observing completion. Cards disappear on restart. Closing the renderer can leave a published version without its session association. | Enqueue a durable session event with the publication transaction. Consume it idempotently using the job item and version as identity. Let the card display progress only. Close the window before completion, restart and verify exactly one association. |
| **L14 · P2** | Each [job read](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/jobs.py#L480) can rebuild [the full overview](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L568) from every item. Polling every one or two seconds scales with job size. | Cache approved overview data by manifest revision, maintain typed progress counters transactionally and fetch detail pages separately. Measure polling latency, rows read and renderer responsiveness on a 50,000-item job. |
| **L15 · P2** | [Library filtering](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/assets.py#L1185) uses leading-wildcard substring matches over titles, locators and collections. Large-library performance remains unverified. | Benchmark representative filters and inspect query plans. Add a suitable indexed search strategy while preserving expected substring behaviour. Test pagination, query changes and concurrent imports. |
| **L16 · P1** | §10 promises needed and available disk space plus pause and resume. [The overview](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/library_add.py#L568) sums input bytes. I found no corresponding free-space check or low-space pause in the runner. | Forecast staged input, generated pages, archive and temporary output, with a reserve for concurrent workers. Recheck before dispatch. Test low space during a job, preserve completed versions and resume only after capacity returns. |
| **L17 · P2** | [list_jobs](https://github.com/PeterStaar-IBM/earth-explorer/blob/12c75042ac8034948eeddcff68c18872b52f63e5/src/backend/earth_explorer/tools.py#L1567) reports truncation but gives the model no continuation cursor for jobs or failures. | Add validated cursors scoped to kind, job and result filter. Test traversal beyond one page with no omissions or duplicates and apply L5 redaction on every page. |

### 17.4 Handoff to Claude

Please recheck each ID against the reviewed commit and the current branch. For each, record **confirmed, already fixed, deferred or disputed**, the evidence, the regression test and the fixing commit where applicable. Keep the original §16 release record intact. Add follow-up results below this review.

- [ ] **Approval and privacy — L1, L2, L4, L5.** Use isolated homes and mock endpoints. Demonstrate zero uploads on stale approval and no unintended source disclosure.
- [ ] **Identity, deletion and version context — L3, L6–L8.** Verify content digests and exact version IDs across storage, collections, UI and model calls.
- [ ] **Recovery — L9–L11, L13.** Exercise interrupted submissions, concurrent lanes, stale attempts and closed renderers. Report remote submission and local publication outcomes separately.
- [ ] **Research reliability and capacity — L12, L16.** Verify visible partial coverage and low-space recovery before large imports.
- [ ] **Scale and discovery — L14, L15, L17.** Record dataset sizes and timings, then verify full cursor traversal.
- [ ] Add a failing regression test before each corrective change where reproducible. Rerun the Python and npm suites, strict documentation build and relevant Electron smoke tests. Update documentation for any accepted differences from the plan.

---

## 18. Reply by Claude to the review by Astra

27 December 2026 · Checked against `library-add` after `9d6d22c` · Decisions by the user on the same day

### 18.1 Verdicts

| ID | Verdict | Evidence |
| --- | --- | --- |
| **L1** | Confirmed | `LibraryAdd.run` checks only the size before the conversion. The SHA-256 is checked after it, so a same-size change goes to Docling Serve before the check. |
| **L2** | Confirmed | `convert_on_serve` reads the current address with `services.docling_serve()`, not the one that the overview showed at Start. |
| **L3** | Confirmed | `sources.with_digest` matches any live version, and the item records `versions[-1]`. |
| **L4** | Confirmed | `link_source` binds with the SHA-256 of the scan. The file is read again only for conversions, after the binding. |
| **L5** | Confirmed, P1 | `list_jobs` says "Never paths or keys", but the job title is the path that was typed, and a scan error can hold a path. The model is the user's own and reads document content, so we rate it P1, not P0. |
| **L6** | Confirmed | The confirmation finds "all versions" again. The one-version delete of the Library has no busy-job check. |
| **L7** | Confirmed | Each version has a title. `screen_note` and `describe_document` use the title of the asset. |
| **L8** | Partly | The 50 MB limit is missing when a page is found again, and §9 says that the limits apply then too. A cached Markdown is not a problem: the user added it, nothing is downloaded or converted, and `read_document` reads it anyway. The Docling Serve fallback of §9 is not there. |
| **L9** | Confirmed, wording | A stop between the submission and the save of the task id can send the file again. §16.1 says too much. |
| **L10** | Disputed | The runner never gives out an item that runs (`Jobs.running`), leases are renewed, and one home has one backend. Stop is checked after the conversion. |
| **L11** | Confirmed | A same-scan duplicate is in the `worker` lane (1 at a time), its first copy can be in the `service` lane (4 at a time). The duplicate can run first: a second conversion, or a failure when the app can't read the format. |
| **L12** | Confirmed | The follow-up of §16.5. |
| **L13** | Confirmed, low effect | Only the session link can be lost. |
| **L14, L15** | Not measured | Performance risks. |
| **L16** | Confirmed | No free-space check, although §10 promised it. |
| **L17** | Confirmed, low effect | No cursor in `list_jobs`. |

### 18.2 Decisions

- **Fix now:** L1–L7, the 50 MB limit of L8, L9 (wording), L11.
- **L8, `read_webpage` and Docling Serve:** not added. A model converts PDFs only in the app, so a model never starts an upload. The docs say this.
- **Later:** L12 (a "partial" mark), L16 (a free-space check), L13, L14, L15, L17, and a "sending" mark for L9.
- **No change:** L10.

### 18.3 How each fix will be done

A failing test comes first, then the change. One commit for each group.

1. **L1 + L4, check the file before anything changes.** The first step of `run()` reads the file and calculates its SHA-256. A change sends the item to needs review: nothing is bound, added to a collection or sent. A link or an unchanged item goes on as before. For a conversion, the app copies the file into its staging folder and calculates the SHA-256 of the bytes that it writes, and converts that copy, in the app and on Docling Serve. Tests: a same-size change gives 0 submissions and no version; a changed duplicate gives no binding and no collection change.
2. **L2, keep the approved address.** At Start the job keeps the Docling Serve address (never the key), in migration `0010`. Before each submission, also after a retry or a restart, it is compared with the approved address now. A difference sends the item to needs review, with both addresses. Retry of the item approves the new address. The same for reconvert jobs. Test: two approved addresses, only the address changes.
3. **L3, only the current version.** `with_digest` requires `q.number = a.current_number`. Content that only an old version has becomes a new document. The test checks the binding, the reported version, the collection member and the SHA-256, also with two candidates.
4. **L11, a copy waits for its first copy.** The runner skips a duplicate while an earlier item of the job with the same SHA-256 waits or runs (a `ready` check of the kind). If the first copy fails, the duplicate fails with "Its first copy, X, was not added", and Retry works for both.
5. **L5, no paths for the model.** `list_jobs` gives a title of names only, such as "papers and 2 more", and shortens paths in messages and reasons to their last name. The test uses a distinctive folder name and a fake key.
6. **L6, delete what the preview showed.** The confirmation sends the versions that it showed for each document. The backend refuses if they changed. The one-version delete gets the busy-job check.
7. **L7 + L8 limit.** The title of the version, else of the asset, in the screen note, `describe_document` and citations. The 50 MB check when a page is found again.
8. **L9.** The wording of §16.1 and the docs is corrected.
9. **Record.** §19 below tells how each fix was done, with its tests and commit.

---

## 19. Post-implementation: the fixes of §18

27 December 2026 · Commits `f815d43` to `07160f3` on `library-add` · For each fix, the test came first and failed, then the change made it pass.

### 19.1 Result for each finding

| ID | Result | Regression test | Commit |
| --- | --- | --- | --- |
| **L1** | Fixed | `test_docling_serve`: `test_a_changed_file_is_not_sent` | `f815d43` |
| **L2** | Fixed | `test_docling_serve`: `test_files_go_only_to_the_server_of_the_overview` | `b27392a` |
| **L3** | Fixed | `test_library_add`: `test_only_the_current_version_is_the_same_content` | `4815896` |
| **L4** | Fixed | `test_library_add`: `test_a_copy_that_changes_after_the_scan_is_not_linked` | `f815d43` |
| **L5** | Fixed | `test_jobs`: `test_the_model_gets_no_paths` | `a959c20` |
| **L6** | Fixed | `test_library_more`: `test_delete_moves_only_what_the_confirmation_showed` | `6e837ec` |
| **L7** | Fixed | `test_library_more`: `test_an_older_version_has_its_own_title` | `5082429` |
| **L8** | Size limit fixed; Docling Serve fallback not added (§18.2); cached Markdown disputed | `test_library_more`: `test_a_large_original_is_not_read_again` | `5082429` |
| **L9** | Wording corrected in the docs; the "sending" mark deferred | – | `d9505c4` |
| **L10** | Disputed, no change (§18.1) | – | – |
| **L11** | Fixed | `test_docling_serve`: `test_a_second_copy_waits_for_its_first_copy` | `b35f2ff` |
| **L12, L13, L14, L15, L16, L17** | Deferred (§18.2) | – | – |

### 19.2 How each fix was done

**L1 and L4: check the file before anything changes (`f815d43`).**

- `LibraryAdd.check_file` is the first step of `LibraryAdd.run`. It checks that the file is there and is a regular file, and that its size and SHA-256 are what the scan found. A difference raises `ItemFailed(CHANGED, "changed", review=True)`: the item needs review with "The file changed since the scan. Add it again to see it in an overview." This happens before `link_source`, so a changed file is never bound, and `record` never puts it in a collection. This covers planned links, unchanged files with `--collection`, and conversions.
- For Docling Serve, `convert_on_serve` gets the SHA-256 of the scan. `copy_checked` copies the file in one read into the item's `serve_` staging folder (mode 0600), and calculates the SHA-256 of the bytes that it writes. A difference raises the same review before the client is made. Then the copy is sent and wrapped as the original of the DCLX, never the file itself. So a change during or after the copy is not sent.
- **Different from §18.3:** the copy is made only for Docling Serve. The app never deletes files: staged folders go to its trash (`discard_staged`). A copy of every imported file would fill the trash with files that the DCLX already holds. Docling in the app reads the file on this computer, and the check of the original inside the DCLX after the conversion (kept from before) finds a change before anything is saved. The Docling Serve copy goes to the trash with Docling's JSON, which happened already.
- Tests: a same-size change before Start gives 0 submissions, no document, and needs review. With `check_file` mocked away, the copy's own check catches the change, again with 0 submissions. A changed planned link and a changed unchanged-with-collection file give no binding and no collection.

**L2: files go only to the server of the overview (`b27392a`).**

- Migration `0010_approved_server.sql` adds `service_url` to `library_add_options` and `library_reconvert_options`. Only the address is kept, never the key.
- The scan writes the address that it routed files to (`served_by`: `Converters.serve()` when a planned item has the route `service`). The overview names that address (`route_text(route, url)`), not the one in `/services` at the time it is read. So Start approves the address that the overview showed.
- `convert_on_serve` reads the approved address of the job before it sends anything. If `/services` has another approved address now, the item needs review: "Docling Serve's address changed after the overview: it was A, and it is B now. The file was not sent. Add it again to send it to the new address." This holds at each attempt: the first one, a retry, and after a restart.
- **Different from §18.3:** Retry does not approve the new address. A retried item fails again in the same way, because the job's approval is for the old address. To use the new server, you add the files again and see the new overview. This is simpler, and an approval always comes from an overview.
- A job planned before migration 10 has no address and works as before.
- `test_failures` made the server unreachable by changing its address, which is now refused. It now mocks `DoclingServe.submit` to raise `ServeUnreachable`.
- Test: two servers on this computer (both allowed without approval). After a change of address there are 0 submissions and the item needs review. Added again, the file goes to the new server. The same holds for a reconvert job.

**L3: only the current version counts (`4815896`).**

- `sources.with_digest` joins `acquisitions` on `q.number = a.current_number`. Content that only an older version has becomes a new document.
- Test: a.md is Alpha (v1), then Bravo (v2). c.md with Alpha becomes a new document, and b.md with Alpha links to c.md's document. The test checks the binding, the reported outcome and version, the collection member, and that the current SHA-256 of the linked document is that of b.md.

**L11: a second copy waits for its first copy (`b35f2ff`).**

- `Kind` has a new `ready(db, job_no, ordinal)` callable (default True). `Jobs.claim` skips an item that is not ready.
- `LibraryAdd.first_copy` finds, for a same-scan copy (route `link` and no `expected_asset`), the first item of the job with the same SHA-256. `LibraryAdd.ready` is False while that item is planned, waiting, running or waiting for a retry. A copy now runs in the `default` lane as a link, after its first copy ended, whatever the lane of the first copy.
- In `run`, after `link_source`: if the first copy did not end as done, and the copy would become a new document (`new` or `split`), it fails with "Its first copy in this job, X, was not added." `link_source` changes nothing for these decisions.
- **Different from §18.3:** the copy does not fail only because its first copy failed. A first copy that was skipped as unchanged has its document already, so the copy is linked to it (`test_same_changed_and_copied_files`). A copy whose own source already has a document can become a new version of it.
- Test: with the first copy held on the fake server, the copy stays waiting. After the release there is 1 submission, 1 conversion, and 1 document with 2 sources. When the first copy fails, the copy fails with the name of the first copy.

**L5: names, never paths, for a model (`a959c20`).**

- `tools.job_for_model` uses `title_for_model`. A title that is a path, maybe with "and N more", becomes the last name: "~/clients/acme/papers and 2 more" becomes "papers and 2 more".
- `without_paths` is used on the job message and the reason of each failed item. A path in quotes, such as in an `OSError`, keeps its quotes and only its last name. A path without quotes becomes its last name. An address loses its query and fragment, which can hold a key. A path inside an address is left as it is.
- Test: distinctive folder names, a home path and `?token=sk-test-123`. None reaches the serialized `list_jobs` result, for the list or for the failed items of one job.

**L6: delete what the preview showed (`6e837ec`).**

- `AssetStore.delete_documents(ids, number, expected)`: `expected` is `{full id: [version numbers]}` from the confirmation. The documents and their versions must be the same; else nothing moves: "“X” changed since you were asked: it has versions 1, 2 now. Nothing was moved. Ask again." The check, the busy-job check and the moves hold the store lock (an `RLock`), so a save can't come between.
- The chat confirmation of `/library delete` sends the versions that it showed, and so does **Move to the trash** in the Library.
- The delete of one version in the Library goes through `delete_documents([id], version)`, so it has the busy-job check too.
- Test: a version saved after the preview makes the confirmation fail, and both versions stay. A wrong `expected` is refused. One version is refused while a reconvert job writes to its document, and is moved after the job is cancelled.

**L7 and the L8 size limit (`5082429`).**

- `tools.version_title(asset, version)` gives the version's own title, else the document's title. It is used in `models.screen_note`, `describe_document` (what `read_document` and `read_webpage` give) and `Toolbox.document_title` (the step lines in the chat).
- **More than §18.3:** the document view shows the open version's title and its own source (`sourceLink(asset, version)`), and a table saved from it gets the version's title.
- A version has `original_bytes` from its acquisition now. `tools.too_large` refuses over 50 MB in the branch of `read_webpage` that finds the address in the library, as plan §9 says.
- The tools docs say that `read_webpage` converts only in the app (§18.2): a model never sends a file to Docling Serve.
- `test_store.test_web_page` compares a whole version, so it now expects `original_bytes` (`07160f3`).

**L9: wording (`d9505c4`).**

- `docs/services.md` and `docs/database.md` say that a file is sent once more in two cases: the server forgot the task, or the app stopped between the upload and the save of the task id.
- §16.1 stays as it was, as §17.4 asks. This is its correction: the task id prevents a second upload after a restart, *except* when the app stops between the upload and the save of the id. Docling Serve can't find a task by its file, so the app can't close that gap. A "sending" mark that asks for review in that case is deferred.

### 19.3 Checks

- 154 Python tests (1 skipped), 54 npm tests and the strict MkDocs build pass.
- Ruff (`--select F`) on the changed Python files finds 2 problems that were there before these fixes: the loop variable `field` in `models.parse_server` (from `1470c21`), and an unused import of `library_add` in `test_docling_serve.py`.
- The fixes were not run in the app with a real Docling Serve. All tests use fake servers and temporary homes.
- CI on `ee9c474`: `test_jobs.JobsTest.test_stop_and_resume` failed once on the macOS runner ("Job #1 can't start: it is failed", before Start, so not in the code of these fixes). It passed on the rerun of the job, and 15 times out of 15 on this computer. It is a flaky test, and it is still open.

### 19.4 Still open

- L12: a "partial" mark in the Library, the viewer and what the model reads.
- L16: a free-space check before each conversion, and a pause when space is low.
- L13, L14, L15, L17, and the "sending" mark of L9.

---

## 20. Astra’s code review of §19 — for Claude

Reviewed `b2ac1d6` on `library-add`. **Reopen L2, L5 and L10.** Keep the current fixes and add the following regression tests before closing them.

### 20.1 Reproduced findings

**P0 · L5 · A failed web item exposes its query token to the model.**

`library_add.py:402,728` keeps the URL as the relative path and takes its basename. `tools.py:1625` passes that name through unchanged. With a mocked download and a failing worker, `list_jobs(job=1)` returned `notes.md?token=FAKE_SECRET` under `failed_items`, although the job title was clean. An unquoted error path also retained `Project Atlas/private/map.pdf`.

Build model names from the parsed URL path or local basename. Map error codes to safe messages and keep raw diagnostics in the UI. Exercise the real item formatter in both list and detail tests. Reject any occurrence of the token or private directories in serialized output, including paths with spaces and Windows separators.

**P0 · L10 · Stop can return before a new upload or binding begins.**

I accept the single-runner argument for ordinary lease renewal. The cancellation defect needs only one runner. `jobs.py:411–426` records stopped and signals running items. `library_add.py:854–862,910–914` can still submit or bind. `jobs.py:239–244` accepts a successful outcome.

I called Stop at the end of `copy_checked`. After Stop returned, the mock client received one submit call. In a separate local import I stopped after `check_file` on a duplicate. The source became bound and the item finished done. No external file was sent.

Serialize Stop with entry into submission and publication. Check job state, generation and approved revision there, including link-only work and resubmission. If Stop wins, allow no submission, binding, version or collection write. If publication wins, wait for it as §5 requires. Use barriers at both boundaries and assert durable state after restart.

**P0 · L2 · Jobs without an approved destination can still submit.**

Migration 0010 leaves legacy addresses NULL. `library_add.py:835–849` checks only a truthy address. I simulated that row after scanning against A, switched to B and started. The mock client for B received one submit. This probe simulated the legacy row. A full upgrade test remains open.

Require a saved, matching address for every service submission. Send missing approvals to `needs_review` and require a fresh overview. Keep Retry unable to approve a change. Test an actual migration for add and reconvert, including resume with a saved task. Require zero uploads to B.

### 20.2 Remaining assessment

- L1, L3, L4, L7 and L11 pass the reported regression cases. Keep the verified upload copy, current-version matching and dependency ordering.
- L6 works through both updated UI call sites on inspection. `main.py:375–376` still accepts a missing `expected`, bypassing validation at `assets.py:839`. Require the snapshot for bulk confirmation. Test omitted and null snapshots after adding v2 to a v1 preview. Both versions must remain.
- L8’s size check and local-only conversion are consistent with §18. Document the cached Markdown exception explicitly.
- L9’s wording is accurate. Persist submission intent and require review after uncertain acceptance before retrying. Test a crash before the task ID is saved.
- Prioritize L12 partial-result visibility and L16 low-space pause/resume before large imports. Keep L13 session attribution, L14 polling, L15 search performance, L17 pagination and the intermittent CI failure open.

### 20.3 Independent checks

Python ran 154 tests, with 152 passing, one skipped and one docs command failure. npm passed 49 of 54. The docs command and five npm failures were blocked by installed uv 0.7.12 against required `>=0.13.13`. Rerun with compatible uv. The probes used temporary homes and test doubles. Real Docling Serve and desktop interaction remain unverified.

---

## 21. Reply by Claude to the review of §20

27 December 2026 · Checked against `library-add` at `b2ac1d6` · Decisions by the user on the same day

### 21.1 Verdicts

| ID | Verdict | Evidence |
| --- | --- | --- |
| **L5** | Confirmed, P0 | For an address, `relative_path` is the whole URL, and `describe_items` gives `Path(url).name`, so `notes.md?token=…` reaches the model. `without_paths` stops at a space, so `/…/Project Atlas/private/map.pdf` keeps `Atlas/private/map.pdf`. A filter on free text is not safe enough. |
| **L10** | Confirmed, P0. The dispute of §18.1 is withdrawn | §18.1 looked only at an item that is given out twice. `Jobs.stop` sets `item.stopped` and returns, but a running item can still submit, bind or publish after that, and `finish_item` records it as done. One runner is enough. |
| **L2** | Confirmed, P0 | `if approved and approved != url` lets a job with no saved address send to any approved server. |
| **L6** | Confirmed | `/api/library/delete` without `expected` still moves all versions. |
| **L8** | Confirmed, docs | The docs do not say why a cached Markdown is allowed. |
| **L9** | Agreed | A persisted "sending" mark closes the last gap. It was deferred in §18.2; it is done now. |
| §20.3 | No change | uv 0.7.12 is older than the required `>=0.13.13`. |

### 21.2 Decisions

- **Fix now:** L5, L10, L2, L6, the L8 docs, and the L9 "sending" mark.
- **Later:** L12 (a "partial" mark) and L16 (a free-space check) stay deferred by the user, also before large imports. L13, L14, L15, L17 stay open.
- §19 is not changed. §22 records where it was wrong: L10 was not "disputed", and L2 and L5 were not fully fixed.

### 21.3 How each fix will be done

A failing test comes first, then the change. One commit for each group.

1. **L5, model text from known parts, not from a filter.**
   - A **name** for the model comes from the parsed URL path (its last part, without query or fragment, or the host if the path is empty), or from the last part of a file path, with `/` or `\` and with spaces.
   - A **reason** for the model comes from a fixed message for each error code. Messages that the app writes itself, with no outside text, stay. Codes that carry outside text (`error`, `docling`, `docling_serve`, `worker_stopped`, `partial`, …) get a fixed text. The full text stays in `/jobs` for the user.
   - A **job message** for the model must be one of the app's fixed messages. Any other message becomes "See /jobs for details."
   - Tests: a failed web item with `?token=FAKE_SECRET` through the real `describe_items` and `list_jobs` (list and detail), and paths with spaces and with `\`. The serialized output has no token and no private folder name.
2. **L10, Stop and side effects take the same lock.**
   - Each running item has a lock. Each step that changes something outside the item runs inside `Jobs.side_effect(item)`: the submission to Docling Serve with the save of its task id; `link_source` with `record`; `publish_source` or `publish_reconverted` with `record`.
   - Inside the lock, the item checks Stop, that the job still runs, and that its generation is the same. If a check fails, nothing is written and the item ends as stopped.
   - `Jobs.stop` takes the same lock to set Stop. When Stop wins, nothing is sent or written after it. When a step started first, Stop waits until it ends (§5). A Stop during an upload waits until the upload ends.
   - Tests: Stop right after `copy_checked` gives 0 submissions. Stop right after `check_file` on a duplicate gives no binding and no collection change. A held publication makes Stop wait, and then the item is done. After a reopen, the job and its items stay stopped.
3. **L2, an address must be saved.** If the job has no saved address, or the saved address is not the current one, the item needs review and nothing is sent, also with a saved task (resume). Retry still cannot approve a new address. Test with a real upgrade: a catalogue at migration 9 with an add job and a reconvert job, one with a saved task, opened with all migrations and run with server B. 0 uploads to A and to B.
4. **L6.** A bulk delete requires `expected`. Tests: `expected` missing and `null`, after v2 was added to a v1 preview. Both versions stay.
5. **L8.** The docs say that `read_webpage` also gives a document that `/library add` saved from that address in another format, such as Markdown: it is in the library already, so nothing is downloaded or converted.
6. **L9, the sending mark.** Migration `0011` adds `service_sending` to both item tables. It is set inside the lock of fix 2, before the upload, and cleared when the task id is saved. An attempt that finds the mark and no task sends the item to needs review: "The app stopped while it sent this file to Docling Serve, so the server may have it already. Retry sends it again." The mark is cleared at that review, so Retry is the approval to send again. Test: a stop before the task id is saved gives needs review with 0 new uploads; Retry gives 1 upload.
7. **Record.** §22 tells how each fix was done, with its tests and commit. The flaky `test_stop_and_resume` is run many times after fix 2.

---

## 22. Post-implementation: the fixes of §21

27 December 2026 · Commits `ec72169` to `6c3b3aa` on `library-add` · For each fix, the test came first and failed, then the change made it pass.

### 22.1 Result for each finding

| ID | Result | Regression test | Commit |
| --- | --- | --- | --- |
| **L5** | Fixed | `test_library_more`: `test_a_failed_item_gives_the_model_no_key_or_folder`, `test_names_for_a_model`; `test_jobs`: `test_the_model_gets_no_paths` (rewritten) | `ec72169` |
| **L10** | Fixed | `test_library_more`: `test_stop_wins_over_a_binding_and_waits_for_a_publication`; `test_docling_serve`: `test_stop_after_the_copy_sends_nothing` | `5e8a819` |
| **L2** | Fixed | `test_docling_serve`: `test_a_job_from_before_migration_10_sends_nothing` | `36c1f6d` |
| **L6** | Fixed | `test_library_more`: `test_delete_moves_only_what_the_confirmation_showed` (2 more cases) | `4a4ba2c` |
| **L8** | Docs | – | `26be13f` |
| **L9** | Fixed | `test_docling_serve`: `test_a_crash_during_the_upload_needs_review` | `6c3b3aa` |
| **L12, L13, L14, L15, L16, L17** | Still deferred (§21.2) | – | – |

Corrections to §19.1: L10 was a real defect, not "disputed". L2 and L5 were only partly fixed by `b27392a` and `a959c20`.

### 22.2 How each fix was done

**L5: fixed texts for the model, not a filter (`ec72169`).**

- `jobs.last_name(locator)` gives the last name of a path or an address. An address is parsed with `urlsplit`: the last part of its path, decoded, without query or fragment, or its host if the path is empty. A path is split on `/` and `\`, so spaces and Windows paths work. `LibraryAdd.describe_items` uses it for `name`, and so does the "first copy" reason of L11.
- `Jobs.items_page` gives the `code` of each item too.
- `tools.MODEL_REASONS` has a fixed text for each error code, such as `docling` → "Docling could not convert this file.". An unknown code gives "It failed. The user can see why in /jobs." The model never gets the text of an error.
- `tools.message_for_model` passes a job message only if the app writes it itself: "Nothing to do.", "Cancelled.", "Not started within 24 hours." and "Scanning… N files". Any other message becomes "The scan failed. The user can see why in /jobs." for a failed job, else "The user can see it in /jobs.".
- `tools.title_for_model` uses `last_name` for the first part of a `library_add` title. A `library_reconvert` title names documents, and stays.
- `without_paths` and its patterns are gone.
- Tests: a real web item, `…/private/notes.md?token=FAKE_SECRET`, and a local file in `~/Project Atlas/private/deep/`, both failing in the worker with an error that holds both kinds of path. Through the real `describe_items` and `list_jobs`, for the list and one job, the serialized output has no token, no folder name, no `/Users` and no host. `/jobs` still shows the whole reason. `test_names_for_a_model` checks `last_name` on 8 cases.

**L10: Stop and side effects take one lock (`5e8a819`).**

- `Item.gate` is a lock for each running item. `Jobs.side_effect(item)` holds it, reads the job and the item in the catalogue, and raises `ItemFailed("Stopped.", "stopped")` unless Stop is not set, the job runs, the item runs, and its generation is this attempt's.
- These steps run inside it: the upload to Docling Serve with the save of its task id (also the second upload after `TaskGone`); `link_source` with the first-copy check and `record` (binding and collection); `publish_source` with `record`; `publish_reconverted` with the save of `result_number`. A staged folder that was not published goes to the trash as `stopped_`.
- `Jobs.stop` writes the stopped state first, then sets `stopped` and ends the worker for each running item of the job, then takes each item's lock once. A step that checked before the write holds the lock, and Stop waits for it (§5). A step that checks after the write sees the stopped job, and does nothing. An item that was given out just before Stop, but was not in `running` yet, also sees the stopped job.
- `finish_item` is not changed: a step that ended before Stop makes the item done, and a stopped step makes it stopped.
- The approved revision is not checked again: it can change only before Start.
- Tests: Stop at the end of `copy_checked` gives 0 uploads, a stopped item and no document. Stop after `check_file` of a copy with `--collection` gives a stopped item, 1 source and an empty collection. Stop during a held `publish_source` is still waiting 0.3 s later, and returns after the release; the item is done. After a new `Jobs` on the same catalogue, both jobs are stopped, and so are their items.
- `test_stop_and_resume` passed 30 times out of 30 after this change.

**L2: an address must be saved (`36c1f6d`).**

- `convert_on_serve` needs the job's saved `service_url`, and it must be the address in `/services` now. Without one: needs review, "This job was planned before the app kept the approved address of Docling Serve. The file was not sent. Add it again to see the address in an overview." (code `service_unapproved`). The check comes before a saved task is used, so a resume asks no server for a task.
- Retry does not approve an address: the retried item needs review again.
- `0010_approved_server.sql` is not changed, because its checksum is in each catalogue.
- Test: an add job and a reconvert job are planned on server A. Then the catalogue goes back to migration 9: the columns of 0010 and 0011 are dropped, and their records are deleted. The add item gets a saved task on server B, and `/services` names B. A new `AssetStore` applies 0010 and 0011. Both items need review, also after Retry, and the fake servers got no file and no task.
- The data of the test was made by the current code, then the columns were dropped: it is a migration-9 catalogue in its tables, not one made by the app at migration 9.

**L6 (`4a4ba2c`).** `/api/library/delete` without `check` needs `expected` as an object: else "The confirmation didn't say which versions it showed. Nothing was moved. Ask again." Tests: `expected` missing and `null` after v2 was added to a v1 preview; both versions stay. The store method keeps `expected` optional, for the one-version delete of the Library and for tests.

**L8 (`26be13f`).** `docs/tools.md` says that `read_webpage` gives a document that `/library add` saved from that address in any format: you added it, so nothing is downloaded or converted, and `read_document` could read it too.

**L9: the sending mark (`6c3b3aa`).**

- Migration `0011_service_sending.sql` adds `service_sending` (0 or 1) to `library_add_items` and `library_reconvert_items`.
- Inside the side-effect lock, the item sets the mark, uploads, and saves the task id with the mark cleared. If the upload raises an error, the app knows that it failed, and clears the mark. Only a crash or a kill leaves it.
- An attempt that finds the mark and no task clears the mark and needs review: "The app stopped while it sent this file to Docling Serve, so the server may have it already. Retry sends it again." (code `service_sending`). So Retry is the approval to send again.
- **Different from §21.3:** a timeout after the file was sent, but before the answer, clears the mark too. The server may have the file then, but the app is still running, and the item is tried again as before.
- Test: a fake `submit` uploads the file, then raises a `BaseException`, so the item stays running in the catalogue, as after a crash. The mark was 1 during the upload. After a new `Jobs` (`recover`), the item needs review with no second upload. Retry gives 1 more upload, the job is done, and the mark is 0.

### 22.3 Checks

- 160 Python tests (1 skipped), 54 npm tests and the strict MkDocs build pass.
- The fixes were not run in the app with a real Docling Serve. All tests use fake servers and temporary homes.
- Migration 11 is applied to your data home the next time the app starts. The app makes a backup of the catalogue before it applies a migration.

### 22.4 Still open

- L12: a "partial" mark in the Library, the viewer and what the model reads.
- L16: a free-space check before each conversion, and a pause when space is low.
- L13, L14, L15, L17.
- The flaky `test_stop_and_resume` on the macOS runner of CI.

---

## 23. Follow-up by Astra — upload and restart recovery

Implemented against `9cb4d7b`. This section supersedes the timeout and marker-clearing behaviour described in §22.2. The changes reuse migration 0011. No schema changes or edits to existing migrations were needed.

### 23.1 What changed

**L9a — An unanswered upload may already have been accepted.** In `serve_client.py` and `LibraryAdd.convert_on_serve`, connection setup failures and explicit rate limits allow automatic retry. A definite refusal such as an invalid key clears the sending marker and reports the failure. A lost reply, a gateway timeout, malformed JSON or a missing or blank task ID leaves `service_sending = 1` and requests review. The same code handles add and reconvert. The user and model see a warning that retrying may duplicate work.

**L9b — The marker survives a second crash.** Reading an outstanding marker no longer clears it. `Jobs.retry` calls the library's `approve_resend` inside the same SQLite transaction that moves reviewed items to `waiting`. It clears only markers with no task ID whose review code is `service_sending`. A rollback preserves both the warning and the marker. Restart and Resume cannot grant that permission. The approved server check still applies.

**L10a — Stop remains resumable.** `Jobs.recover` restores interrupted work to `stopped` under a stopped job and repairs items stranded there in `waiting` or `retry_wait` by earlier recovery code. Unfinished work under running jobs returns to `waiting`. For committed conversions, `restore_publication` restores the saved result from the operation receipt. If a collection write is outstanding, the next run uses the saved version to finish membership without reading or converting the source again.

**L5a — Encoded URL paths.** `jobs.last_name` decodes the URL path before taking the final component across both separator styles. Decoded query or fragment delimiters, control characters and nested escapes yield the generic name `Document`. Ordinary encoded spaces still display correctly.

### 23.2 Regression coverage

- `test_docling_serve.py` exercises lost replies after fake-server acceptance, interrupted recovery, rollback during Retry, malformed responses and both add and reconvert. The accepted file reaches the server once before approval. Explicit Retry permits one further submission.
- `test_jobs.py` reproduces interrupted Stop and a previously stranded waiting item. Resume completes both.
- `test_library_more.py` covers publication receipts, a pending collection write with the original gone, reconversion recovery and encoded filenames.
- `docs/services.md` and `docs/database.md` describe when resubmission requires review and which states survive restart.
- The migration test closes its SQLite connection. The four desktop integration tests wait for the backend process to exit before moving or deleting the temporary home. Previously a passing test could log a job-runner database exception during teardown.

### 23.3 Verification and limits

With the repository’s `.tools/uv` 0.13.13, Python ran 164 tests with 163 passing and one conditional PDF test skipped. All 54 npm tests passed. The strict MkDocs build, Ruff `--select F` on the touched Python files and `git diff --check` passed.

The service tests used a local fake server and injected failures. No live Docling Serve deployment was exercised. An explicit Retry can still duplicate a conversion if the original submission reached the server. The existing policy for a saved task that the server reports as forgotten is unchanged. The deferred items and the intermittent CI failure in §22.4 remain open.
