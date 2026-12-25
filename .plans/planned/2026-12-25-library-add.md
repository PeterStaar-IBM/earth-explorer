# Add files, folders and addresses to the library

25 December 2026 · Plan, version 3 · For review

**Goal:** `/library add <file, folder or address>` finds the documents that Docling can read, shows what it will convert, and after your Start converts each one to DCLX in the background. Docling runs in the app, or as a Docling Serve service that you set in `/services`. All background work is visible in `/jobs`.

**Summary**

- `/library add` takes files, folders (recursive by default) and `http(s)://` or `file://` addresses, with filters (`--only pdf,docx`, `--skip pptx`) and `--dry-run`.
- It **always** shows an overview first (what, how many, with which converter, what is skipped). Nothing is converted before you click **Start**; **Cancel** ends it.
- Each file goes to a **converter**:
  - **In the app** (inline): web and office formats, without PyTorch. Works after `npm run setup`.
  - **In the app with models** (inline, optional install): PDFs and images. **Used first** for PDFs when it is installed.
  - **Docling Serve** (service): one entry in `/services`, with a URL and an API key.
- A conversion is a **job** with one entry for each file, kept in SQLite. `/jobs` shows all jobs of all kinds (later also knowledge compilation); `/library jobs` shows only the library jobs.
- Each document becomes one library item: a DCLX **with the original inside**. The same content is never converted twice; changed content becomes a new version.
- `/library delete <uuid>` moves a library item to the trash, after a confirmation.

## Decisions (25 December 2026)

| # | Question | Decision |
| --- | --- | --- |
| 1 | Keep the original inside the DCLX? | **Yes**, always. |
| 2 | Ask before starting? | **Always an overview** of what will be converted, with Start and Cancel. Nothing is converted before Start. |
| 3 | PDFs: models in the app or Docling Serve first? | **In the app first** (if installed), then Docling Serve. |
| 4 | One Docling Serve or a list? | **One**, with a URL and an API key. |
| 5 | Model tool for jobs; may a model add local files? | **Yes** to a read-only jobs tool. **No** model adds local files. |
| 6 | Relative paths | From your **home folder**. |
| 7 | Commands for jobs | A general **`/jobs`** for all background work, and **`/library jobs`**, which is `/jobs` filtered to library adds. |
| 8 | Delete | **`/library delete <uuid>`** (new request). |
| 9 | Addresses | `/library add` also takes **URLs and URIs** (new request). |
| 10 | `read_webpage` and an address that is a PDF | It converts **only the PDF at that address** (for example `https://arxiv.org/pdf/2611.37727`). It reads web pages and PDFs, and no other formats, and it follows no links (§9). |
| 11 | `list_jobs` on by default in `/tools` | **Yes.** |
| 12 | Overview and Start for other kinds of jobs | **Yes, for every kind**, also knowledge compilation (§5.2). |

---

## 1. What the other plans already say

I read all five plans. This topic is in three of them.

| Plan | What it says | In this plan |
| --- | --- | --- |
| [Assets](2026-12-17-assets.md) §2 Documents | One document is one asset; the DCLX is the master, with the original inside. Docling JSON is not kept. | Kept (decision 1). Every converter writes a DCLX with `source=` the original. |
| Assets §2 Documents | `asset.json` keeps the title, pages, **hash of the original and Docling version, so that the same PDF isn't converted twice**. | Kept, see §6. |
| Assets §2 Documents | **PDFs need PyTorch. They become a service with a switch, local or docling-serve, and never a requirement to start the app.** | This plan builds that switch (§4). The models stay an optional install, loaded only when needed. |
| Assets §2 Web pages | Only public addresses; each redirect checked again; at most 15 MB; "not PDFs yet". | Kept for all addresses (§3.4). The limit becomes 15 MB for web pages and 200 MB for other documents. PDFs and office files from the web become possible. |
| Assets §8 step 5 | "Import of DCLX and DCLG with the viewer, collections, then the Docling service, `dclq`, and tables to datasets." | `/library add` also takes `.dclx`, `.dclg` and Docling JSON, without conversion (§3.1). Collections and `dclq` stay later. |
| Assets §3 and §4 | Nothing is deleted automatically. "Delete only…" after the sessions are named; deleting a document first names the collections and sessions that use it. | `/library delete` names the sessions and asks first, then moves to the trash (§7). |
| Assets §9 Risks | Versions are written to a temporary folder, then renamed. | Kept. But `AssetStore.add_document` now holds the store lock **during** the conversion. A PDF of 5 minutes would stop all other saves. It must convert first and lock only to publish (§6.3). |
| Assets §2 "Folders are the truth" | No central database. | Still true for assets. The job database holds only the work and its history. If it is lost, no asset is lost (§5.1). |
| [Code review](2026-12-16-code-review.md) §4.1 | "Drop a PDF on the app. Extract and geocode its places in the background. Show pins." | Dropping files, folders and links on the Library is in this plan (§8.3). Places in the text come later, through the ontology instances. |
| Code review §5 | "Keep Docling and the ML models in Python as an optional worker." | Kept: conversions in the app run in a separate worker process (§5.3). |
| Code review §2, items 13 to 20 | `backend/scripts/process_pdf_docling.py` and the extraction scripts. | `/library add` replaces `process_pdf_docling.py`. After step 4, the script moves to `backend/scripts/old/` (not deleted). The extraction scripts stay. |
| Code review items 10, 11 | A crash leaves the Python service running; it never restarts. | The worker process stops when its parent stops (§5.3). |
| [Ontology v2](2026-12-24-ontology-v2.md) §5.1, §7.3 | SQLite for durable state. "Queue durable jobs … pending, running, completed and failed states, checkpoint, attempts and error … leases … reconcile against asset folders after crashes." | Same design. One job module (`backend/jobs.py`) and one `/jobs` view for both: conversions now, ontology ingestion and knowledge compilation later (§5). |
| [Ontology](2026-12-24-ontology.md) §4, v2 §4 | Instances point to a document by its XPath in the DocLang. | Works for converted files too: they are DCLX, like web pages. A deleted item keeps its ontology entries, marked unavailable (§7.3). |
| Assets §3 | "Small models get worse with many tools." | One read-only tool for jobs (§9). |

**Conflicts found:** only the store lock (§6.3). The rest fits.

---

## 2. Commands

### 2.1 `/library add`

```
/library add <file, folder or address> [<file, folder or address> …] [options]
```

| Option | Meaning | Default |
| --- | --- | --- |
| `--only pdf,docx` | Only these formats. A name is a format (`pdf`, `docx`, `image`…) or an extension (`.md`). | All formats that a converter can read |
| `--skip pptx,image` | Not these formats. | Nothing skipped |
| `--flat` | Only the files in the folder, not in its subfolders. | Recursive |
| `--via app` / `--via service` | Use only this converter. | Automatic (§4.2) |
| `--again` | Convert again, also when the content has not changed, for example after a Docling update. | Unchanged content is skipped |
| `--dry-run` | Only the overview, without Start. | Off |

Examples:

```
/library add ~/papers
/library add ~/papers --only pdf --via service
/library add "Field reports/2019 survey.docx"
/library add https://arxiv.org/pdf/2501.17887 https://en.wikipedia.org/wiki/Tarim_Basin
/library add file:///Users/me/papers/report.pdf
/library add ~/data --skip image,audio --dry-run
```

- `~` and a relative path both start from your home folder (`Field reports/…` is `~/Field reports/…`).
- Paths with spaces go in quotes. Several paths and addresses can be mixed.
- A word that starts with `http://` or `https://` is an address; `file://` is a path; another scheme (`s3://`, `ftp://`) is refused with "This kind of address is not supported."

### 2.2 `/library delete`

```
/library delete <uuid> [<uuid> …] [--version N]
```

See §7.

### 2.3 `/jobs` and `/library jobs`

| Command | What it does |
| --- | --- |
| `/jobs` | All jobs, all kinds: running, waiting for Start, and the last 7 days |
| `/jobs <id>` | One job, item by item, failed first, with the reasons |
| `/jobs stop <id>` | Stops a job. What is done stays. |
| `/jobs retry <id>` | Runs again the failed items of a job |
| `/library jobs` | The same as `/jobs`, only the jobs of kind `library_add` |
| `/library` | Opens the Library (as now) |

`<id>` is the first 4 or more characters of the job id, as shown in the lists (as for sessions).

`/library` changes from a command without argument to one with an optional argument (`add`, `delete`, `jobs`). The suggestions show these after `/library `. `/jobs` is a new command in `commands.js`, with the aliases `/job`.

### 2.4 What happens after `/library add`

1. **Scan (in the backend, seconds).** Walk the folders, find the format of each file, compute its SHA-256. For an address: download it (§3.4), then the same. The chat shows "Scanning ~/papers… 1,240 files" while it works.
2. **Overview, always** (decision 2), in the chat and, if open, in the Library:

   > **Add to the library** · ~/papers, 1 address
   > 166 to convert:
   > · 40 DOCX, 12 PPTX, 3 Markdown, 1 web page: in the app
   > · 110 PDF: in the app with models
   > Skipped: 10 unchanged, 2 already in the library from another folder, 137 not supported (89 .zip, 48 .py), 4 hidden.
   > [Start] [Cancel] [Show the files]

   **Show the files** lists each file with its format, converter and reason (the same data as `/jobs <id>`).
   When some files go to Docling Serve, the overview names the server: "110 files go to https://docling.example.com".
3. **Start** or **Cancel.** Until then the job has the status `waiting_for_start`, and nothing is converted. Cancel sets `cancelled`. A job that waits for 24 hours is cancelled. With `--dry-run` there are no buttons; the job is kept as `dry_run` so that you can look at it with `/jobs <id>`.
4. **Progress.** One line in the chat that updates ("Converting 34 of 166 · 2 failed · 3 min left"), and the job in the Library and in `/jobs`.
5. **End.** One line in the chat: "Added 161 documents to the library. 5 failed: /jobs 7f3a." When the window is in the background, a system notification.

---

## 3. Formats and sources

### 3.1 Which converter reads which format

Docling knows 38 input formats (`InputFormat` in docling 2.159):

| Group | Formats | In the app | In the app with models | Docling Serve |
| --- | --- | --- | --- | --- |
| **Already DocLang or Docling** | `.dclx`, `.dclg`, Docling `.json` | Read and checked, no conversion | same | not needed |
| **Text formats** | DOCX, PPTX, XLSX, ODT/ODS/ODP, HTML, MHTML, Markdown, AsciiDoc, CSV, LaTeX, e-mail (`.eml`, `.msg`), EPUB, JATS, USPTO, MediaWiki, WebVTT, iWork (`.pages`, `.key`, `.numbers`), iCalendar | Yes, with more extras of `docling-slim` | Yes | Yes |
| **Page formats** | PDF, images (PNG, JPEG, TIFF, …) | No | Yes: layout model, OCR | Yes |
| **Needs other programs** | Old Office (`.doc`, `.ppt`, `.xls`, `.rtf`) needs LibreOffice. XBRL needs Arelle. Audio and video need Whisper. | Old Office only if LibreOffice is found (`soffice` on the path) | same | Yes, if the server has them |

The backend has now only `docling-slim[convert-core,format-html]` (289 MB environment). The text formats need the extras `format-office`, `format-opendocument`, `format-markdown`, `format-latex`, `format-email`, `format-iwork`, `format-xml-jats`, `format-xml-uspto`: small Python packages without PyTorch. **(to measure in step 1)**: the increase of the environment, and that the start time of the backend does not change (Docling loads only on the first conversion).

XBRL, audio and video stay out of "In the app". They are large and rare here. The service can do them.

### 3.2 How the app finds the format of a file

1. By extension, with Docling's own table (`FormatToExtensions`), so that the app and Docling agree.
2. When an extension has more than one format (`.xml`: JATS, USPTO or XBRL; `.txt`: Markdown or USPTO; `.json`: Docling or other JSON), the app reads the first 64 KB and lets Docling decide, with the same check that `DocumentConverter` does. A `.json` that is not a Docling document is "not supported", not an error.
3. A file without an extension: its content type from its first bytes. Most will be "not supported".

### 3.3 What the scan of a folder skips

- Hidden files and folders (name starts with `.`), `node_modules`, `__pycache__`. Counted as "hidden".
- Links to folders are not followed (no loops). Links to files are read.
- Files larger than 500 MB (setting `library.max_file_mb`).
- Office lock files (`~$report.docx`) and partial downloads (`.crdownload`, `.part`, `.download`).
- The app's own `assets/` folder, so that a scan of the home folder does not read the library again.

A scan stops at 50,000 files and says so. Then add subfolders one by one, or use `--only`.

### 3.4 Addresses (URLs)

An address is **one document**: the app downloads what is at that address, and does not follow the links on it (no crawling).

1. **Download** with the code of `fetch_page`, made general:
   - only public addresses, each redirect checked again (as now);
   - the limit is 15 MB for HTML and 200 MB for other types (setting `library.max_download_mb`);
   - every content type is accepted; today it refuses everything except HTML.
   - The service **Web pages** in `/services` must be on, as now.
2. **Format:** from the content type (`application/pdf`, the Office types, `text/markdown`…), then from the extension in the final address or in `Content-Disposition`, then from the first bytes (`%PDF-`, ZIP with `word/`). The same filters apply: `--only pdf` skips a web page.
3. **Then the same as a file:** the overview, the converter routing, the job, the DCLX with the original inside. HTML pages go through `main_content` first (menus and sidebars out), as now.
4. **Identity:** the key stays `web:<address as typed>`, as for web pages today, so `/library add <url>` and the model's `read_webpage` find the same item, also for a PDF. A new download with the same SHA-256 is "unchanged" and skipped; other content is a new version. (`read_webpage` keeps its own rule: a new version after one day.)
5. Downloads are done in the scan, before the overview, so that the overview can give the format and say "unchanged". At most 4 downloads at the same time; each is shown in the scan line. The downloaded bytes wait in `assets/.staging/` until Start or Cancel; Cancel moves them to the trash folder of the job (`assets/trash/…`), as the app never deletes.

**Not in this plan:** a list of addresses in a file (`/library add --from links.txt`), sites that need a login, and letting Docling Serve download the address itself. The app downloads, so the safety checks and the original in the DCLX are the same for every converter.

---

## 4. Converters and `/services`

### 4.1 Two new entries in `/services`

| Entry | Kind | URL | On by default | Status line |
| --- | --- | --- | --- | --- |
| **Docling in the app** | Inline | none | Yes | "Web and office formats" or "Web, office, PDF and images (with models)" |
| **Docling Serve** | Service | `http://localhost:5001` (docling-serve's default) | **No** | "Connected · docling 2.x" / "Not reachable" / "Off" |

The existing entry **Web pages** stays: it is about downloading, not converting.

**Docling Serve** has one URL and one optional API key (decision 4). The client sends the key in the `X-Api-Key` header, which docling-serve and IBM's hosted Docling use. The check is `GET /health`.

Changes in `backend/services.py`:
- `Service` gets `default_enabled: bool = True`; Docling Serve is `False`, because it is a server that you run, and it receives your files.
- The API key is for each service: `service_key(service)` reads `services.<id>.api_key`, then the variable of that service (`EARTH_EXPLORER_DOCLING_SERVE_KEY`). Today it always falls back to `EARTH_EXPLORER_WEB_SEARCH_KEY`, which is wrong for a second service.
- "Docling in the app" has no URL and no network check. Its status comes from what is installed (§4.3). It can be turned off; then everything goes to Docling Serve.

### 4.2 Which converter gets a file (automatic)

For each file, in this order:

1. `--via` given: only that converter. A file that it can't read is "skipped: not supported by …".
2. Already DocLang or Docling JSON: no converter.
3. Text formats: **in the app.** Fast (about 1 s for a DOCX **(to measure)**), and the file stays on your computer. Docling Serve only if "Docling in the app" is off.
4. PDF and images (decision 3):
   1. **in the app with models**, if installed;
   2. else Docling Serve, if it is on and reachable;
   3. else "skipped: needs the PDF models or Docling Serve", with the hint "Run `npm run setup -- --pdf`, or turn on Docling Serve in /services".
5. Old Office: in the app if LibreOffice is found, else Docling Serve, else skipped with a hint.

The routing is done in the scan, so the overview shows it. If the service is not reachable at the scan, its files show as skipped with the reason, and the overview says so.

### 4.3 In the app, with or without models

- **Without models** is the normal install.
- **With models** needs PyTorch and Docling's models (about 2 GB **(to measure)**). `npm run setup -- --pdf` runs `uv sync --project backend --locked --group pdf`. The new dependency group `pdf` has `docling-slim[format-pdf,models-local,feat-ocr-mac]` (`ocrmac` uses the OCR of macOS, no model download) **(to check: `feat-ocr-rapidocr` for Linux and Windows)**. The present group `documents` (GLiNER2 and the PDF scripts) stays.
- The models download on the first PDF, from Hugging Face. The job shows "Downloading Docling's models (first time only)…".
- The app finds what is installed with `importlib.util.find_spec("docling_ibm_models")` and `find_spec("torch")`, without importing them.
- PDF settings: `generate_page_images=True` (scale 1.5), so that the viewer shows the pages beside the text; table structure on; OCR only for pages without text (Docling's default). **(to measure)**: the size of a DCLX with page images for a 20-page PDF, and the time per page on this Mac.
- Because the models are first for PDFs, a large folder of PDFs is slow on a laptop. The overview gives an estimate ("110 PDFs, about 2,300 pages, about 40 min in the app") from the page counts that the scan reads with `pypdfium2` (part of `format-pdf`). Use `--via service` to send them to the server instead.

### 4.4 With Docling Serve

- Docling's own client, `docling.service_client.DoclingServiceClient` (`docling-slim[service-client]`). It returns a normal `ConversionResult` with a `DoclingDocument`, as the local converter does. So both converters end with the same code: `document.save_as_doclang_archive(target, source=original)`.
- Files go with the async API (`/v1/convert/file/async`, `/v1/status/poll/<task>`, `/v1/result/<task>`); the client does that. At most 4 files at the same time are at the service (setting).
- Options: page images on, pictures embedded, OCR as the server's default. **(to verify in step 3)**: that page images come back and end up as `pages/N.png` in the DCLX.
- **The server's Docling version decides the structure.** A server with a released Docling does not yet have the flat structure of PR #6042. Each version records its converter and Docling version (§6.1), so such items can be found and converted again with `--again`.
- A server that is not reachable during a job: its files wait ("Docling Serve is not reachable; retrying in 1 min", 3 tries, then failed). The other files go on.

---

## 5. Jobs

### 5.1 Where they are kept

`assets/jobs/jobs.sqlite`, with Python's `sqlite3`. `assets/jobs/` is left out of the asset list, like `assets/trash/` and (later) `assets/ontology/`.

SQLite and not one JSON file per job: a folder of 5,000 files gives 5,000 updates, and two windows can write at the same time. SQLite does each update as a small transaction. Ontology v2 chose SQLite too.

The jobs are not the truth for the library: if `jobs.sqlite` is lost, only the history of the jobs is lost.

### 5.2 Jobs of all kinds (decision 7)

The job module knows nothing of conversions. A **kind** registers what it does with each item:

| Kind | Items | Built in |
| --- | --- | --- |
| `library_add` | files and addresses to convert | this plan |
| `ontology_ingest` | asset versions to read for QIDs (ontology v2 §7.3) | ontology plan |
| `knowledge_compile` | to be designed (merges, simpler tables, reading library items) | later |

`/jobs` lists all kinds; `/library jobs` is `/jobs` with `kind = library_add`. A kind gives: a title for the list ("~/papers"), the name of its items ("files"), a function that **plans** the job (the overview), a function that does one item, and whether its items can run at the same time.

**Every kind has an overview and waits for Start** (decision 12). The job module makes this the only way: a job is created in `scanning`, the kind's plan function fills the items and the summary, and the job is `waiting_for_start` until you click Start or Cancel. There is no "start at once" in the module, so a later kind can't skip it. The overview of each kind says what it will change, for example for knowledge compilation "merges 4 entities, writes 2 tables".

Consequence for the ontology plan: an `ontology_ingest` job after each new library version also waits for Start. To keep this light, the runner groups such jobs: all new versions that wait for ingestion are one job, "Read 12 new versions for the ontology", until you start it. **(to confirm in the ontology plan.)** The only work that does not become a job is what a model does inside one tool call, such as `read_webpage` (§9): there, your message to the model is the request.

### 5.3 Tables

```sql
jobs(
  id TEXT PRIMARY KEY,          -- UUIDv7, shown as its first 4+ characters
  kind TEXT,                    -- library_add | ontology_ingest | knowledge_compile
  title TEXT,                   -- "~/papers and 1 address"
  status TEXT,                  -- scanning | waiting_for_start | dry_run | running | done | stopped | cancelled | interrupted
  request TEXT,                 -- the command as JSON: paths, addresses, only, skip, flat, via, again
  summary TEXT,                 -- the overview as JSON (counts by format and converter, skipped and why)
  session TEXT,                 -- the session in which the command was typed, if any
  created TEXT, started TEXT, ended TEXT
)
items(
  job_id TEXT, number INTEGER,  -- PRIMARY KEY (job_id, number)
  source TEXT,                  -- the path or the address
  format TEXT, bytes INTEGER, sha256 TEXT,
  worker TEXT,                  -- for library_add: app | app_models | service | none
  status TEXT,                  -- waiting | running | done | skipped | failed | stopped
  reason TEXT,                  -- why skipped, or the error (first 500 characters)
  attempts INTEGER,
  asset_id TEXT, version INTEGER,
  seconds REAL, lease_until TEXT
)
```

`PRAGMA journal_mode=WAL`, short `BEGIN IMMEDIATE` transactions (ontology v2 §5.1).

### 5.4 Who does the work

- A **job runner** in the backend (an asyncio task that starts with the app) takes the waiting items of all running jobs, oldest job first, and gives each to its kind.
- **In the app**, conversions run in a **worker process**, not in the backend: a conversion can take minutes, uses much memory, and Docling can crash on a bad file. The worker is `python -m backend.converter`, one at a time (setting `library.workers`, default 1). It gets "convert this file into this folder" and answers with title, pages, texts and tables, or an error, as JSON lines. It stops when its stdin closes, so it stops with the backend. After a crash it starts again; the file that crashed it twice is "failed: Docling stopped on this file".
- **Docling Serve** conversions run in the backend (they only wait for the network), at most 4 at a time.
- Each item has a **lease** (10 min, extended while it works). After a crash or restart, items with an old lease go back to `waiting`, and running jobs go on. Jobs in `waiting_for_start` stay there.
- **Stop:** waiting items become `stopped`. A conversion in the worker is ended by ending the worker. A conversion at the service is left to finish, and its result is not kept.

### 5.5 Endpoints

| Endpoint | Gives |
| --- | --- |
| `POST /api/library/add` | Changed: with `sources` (paths and addresses) and options, it starts the scan and returns a job id. With `url` only, it reads a web page at once, as now (used by **Add web page** and kept for it). |
| `GET /api/jobs?kind=&limit=` | Jobs with counts by status, newest first |
| `GET /api/jobs/<id>?offset=&limit=` | One job and its items, failed first |
| `POST /api/jobs/<id>/start`, `/cancel`, `/stop`, `/retry` | Changes a job |

The views ask every 1 s while a job scans or runs and the view is open, and every 10 s for the line in the chat. No new streaming channel.

### 5.6 When an item is done

- It is a library item (§6) and shows in `/library` at once.
- The session log of the job's session gets an `asset` entry "created" or "updated", as for web pages.
- Later, with the ontology: an `ontology_ingest` job for the new version. Nothing of the ontology is built in this plan.

---

## 6. Library items from files and addresses

### 6.1 The asset

```json
{
  "id": "…", "kind": "unstructured", "title": "2019 survey",
  "origin": {
    "type": "file",
    "key": "file:/Users/…/Field reports/2019 survey.docx",
    "path": "/Users/…/Field reports/2019 survey.docx",
    "other_paths": [],
    "format": "docx"
  },
  "versions": [{
    "number": 1, "created": "…", "bytes": 81234,
    "title": "2019 survey", "pages": 0, "texts": 214, "tables": 3,
    "source": {"sha256": "…", "bytes": 52011, "modified": "…", "name": "2019 survey.docx"},
    "converter": {"kind": "app", "docling": "2.159.1", "docling_core": "2.110.0"},
    "job": "7f3a…"
  }]
}
```

- From an address: `"origin": {"type": "web", "key": "web:<address>", "url": …, "format": "pdf"}`, the same as web pages today plus `format`.
- From Docling Serve: `"converter": {"kind": "service", "url": "…", "docling": "<what the server says>"}`.
- **Title:** the document's own title (DOCX and PPTX properties, PDF metadata, HTML `<title>`, the first heading of level 1), else the file name without extension.

### 6.2 Same, changed and moved content

| Case | Result |
| --- | --- |
| Same key (path or address), same SHA-256 | Skipped: "unchanged" (unless `--again`) |
| Same key, other SHA-256 | A new version of the same item |
| Other key, same SHA-256 as a library item | Skipped: "already in the library as “…”"; the new path goes into `origin.other_paths`, so a moved folder is not converted again |
| `--again` | A new version, also when unchanged |

The SHA-256 is computed in the scan (about 1 GB/s **(to measure)**; a folder of 5 GB adds a few seconds, shown as "Reading 2.1 of 5.0 GB").

### 6.3 Change to `AssetStore.add_document`

Today `add_document(origin, license, convert)` holds `self.lock` while `convert` runs: acceptable for a web page of 2 s, not for a PDF of minutes, and not for a worker in another process.

New flow:
1. `staging_folder()` gives a new folder in `assets/.staging/`. The converter writes `document.dclx` there, without the lock.
2. `publish_document(origin, staging, details)` takes the lock, finds the asset by its key again inside the lock, adds the version, and renames the folder, as now.

`save_webpage` uses the same two parts. Nothing changes for the files on disk. Staging folders older than one day, after a restart, move to the trash.

### 6.4 The DCLX

- `document.save_as_doclang_archive(target, source=<original>)` (decision 1): the original inside, page images as `pages/N.png`, pictures in `assets/`.
- DocLang validation of the archive in the tests, not for each file (too slow **(to measure)**).
- `.dclx` input: checked (opens, has `document.xml`, loads), then copied. `.dclg` and Docling JSON: loaded and saved as DCLX.
- A DCLX larger than 200 MB can't be shown (`MAX_VIEW_BYTES`); the Library says so instead of failing.

---

## 7. `/library delete`

```
/library delete <uuid> [<uuid> …] [--version N]
```

1. **Find.** A full UUID, or its first 8 or more characters if only one library item starts with them (the Library shows the first 8). A table (structured asset) is refused: "This is a table; delete it in /assets." Unknown: "No library item 3f0c…".
2. **Overview, then confirm,** as for `/library add`:

   > **Move to the trash:** “Junggar Basin – Wikipedia” (08ea0d35), 2 versions, 1.4 MB
   > Used in 2 sessions: “Sedimentary basins” (24 Dec), “Tarim” (22 Dec).
   > [Move to the trash] [Cancel]

   The sessions are found as for `/assets` (the `asset` entries in the session logs).
3. **Move**, with `AssetStore.move_to_trash`: the item (or with `--version N` only that version) goes to `assets/trash/<time>/<uuid>/` as a complete folder, which can be moved back. **The app never deletes files.** Without `--version`, all versions go. (Today `move_to_trash(id, None)` fails, because it always looks for one version: it gets the case "whole asset".)
4. **Refused while a job writes to it:** "A job is converting a new version of this item: /jobs 7f3a."
5. **What else changes:**
   - The session logs keep their entries; a session that opens a deleted item shows "This document is in the trash."
   - A job item that made this asset keeps its `asset_id`; `/jobs <id>` shows "in the trash".
   - The ontology, when it exists: entries that point to the item stay, marked unavailable (ontology v2 §7.3).
   - The file on disk is never touched: deleting the library item of `~/papers/a.pdf` does not delete `a.pdf`. A new `/library add ~/papers` would add it again; the overview then says "1 was in the trash".
6. **In the Library view:** the existing delete button gets the same confirmation with the sessions.
7. **Models** can't delete library items (no tool), as for tables.

---

## 8. The Library view and `/jobs` view

### 8.1 Add

- A button **Add files…** beside **Add web page**. It opens the system dialog (`dialog.showOpenDialog`, files and folders, several) through a new IPC call in `preload.js`.
- **Add web page** takes several addresses (one for each line) and then makes a `library_add` job, as `/library add <url>`. One address without other options keeps the present fast path.
- The overview (§2.4) shows in the view too, with a check box for each format (all on), so the filter is also in the view, and **Start** / **Cancel**.

### 8.2 Jobs

- In the Library, above the documents: the `library_add` jobs of the last 7 days (the same as `/library jobs`).
- A new **Jobs** view (`/jobs`), like the Services view: all jobs, with a filter by kind.

```
▸ ~/papers · 34 of 166 · 2 failed · 3 min left             [Stop]
▸ arxiv.org/pdf/2501.17887 · done · 41 s
▸ ~/reports · waiting for Start · 12 files                 [Start] [Cancel]
```

- A bar for each running job, the time left from the mean time per item so far.
- Open a job: its items, failed first, with the reason and **Retry**. A done item opens the document.
- **Clear finished jobs** hides old jobs in the view; they stay in SQLite.

### 8.3 Drop

Drop files, folders or links (from the browser) on the Library: the same as **Add files…** or an address. Electron gives the path of a dropped file with `webUtils.getPathForFile` in the preload script.

### 8.4 The list of documents

- A file shows its file name and folder; an address shows the address, as now.
- **Show in folder** for files (`shell.showItemInFolder`), if the file is still there.
- A filter by format and by origin (web or file), when there are more than 20 documents.
- The first 8 characters of the UUID are shown, with a copy button, for `/library delete`.

---

## 9. Models

- **No tool adds local files** (decision 5). A model could then read any file and put it in the library. A model reads documents once they are in the library, with `read_document` and the document list.
- **`read_webpage` also reads PDFs** (decision 10). When the address gives a PDF (by its content type or its first bytes, §3.4), it converts **only that PDF**: it does not read the page around it (for arXiv, not the abstract page), follows no links, and converts no other formats. A DOCX or another format answers: "This address is a DOCX file. Ask the user to add it with /library add."
  - Converter: the same routing as §4.2 (models in the app first, then Docling Serve). Neither ready: "This is a PDF, and no PDF converter is set up. Ask the user to run `npm run setup -- --pdf` or to turn on Docling Serve in /services."
  - It runs inside the tool call, not as a job, as web pages do now, with progress in the chat ("Converting 12 of 30 pages…"). A PDF of more than 100 pages (setting) or more than 50 MB is refused with "Ask the user to add it with /library add", so that one tool call does not take many minutes.
  - The rest is the same as for a web page: the item is found again by its address, `refresh`, and a new version after one day.
- A new read-only tool **`list_jobs`** (decision 5, made general by decision 7): the jobs with their counts, with an optional `kind` (`library_add` …) and `job` (then the failed items of that job). A model can answer "is the conversion of my papers done?" **On by default** in `/tools` (decision 11).
- No tool deletes library items.

---

## 10. Safety and privacy

- **Files to a service.** The overview names the server when files go to it. A server that is not on this computer (not `localhost`, `127.0.0.1`, `::1`) also needs one confirmation the first time, and `/services` shows "Files are sent to this server".
- The backend reads only the paths that you gave, and only regular files (no devices, sockets, FIFOs). It resolves each path itself and refuses the app's own `assets/` folder; it trusts no path from the renderer.
- Addresses: only public ones, each redirect checked, size limits (§3.4), as for web pages now.
- Docling reads untrusted files. In the app it runs in the worker process with a time limit for each file (10 min for PDFs, 2 min for other formats) and a watch on its memory (default 6 GB; `RLIMIT_AS` is not enforced on macOS, so the runner checks the size of the process and ends it).
- The DCLX keeps the original (decision 1): a confidential file is then also in the app's folder.

---

## 11. Tests

| Test | Checks |
| --- | --- |
| Scan | Formats from extensions; `.xml` and `.json` by content; hidden, lock and large files skipped; links to folders not followed; `--only`, `--skip`, `--flat`; relative paths from home. About 15 files in a temporary folder. |
| Addresses | A fake site (in the test) that gives a PDF, a DOCX, an HTML page, a redirect to a local address (refused), a file too large, and a PDF without the right content type (found by its bytes). |
| `read_webpage` | A PDF address: only the PDF is converted, found again by its address; a DOCX address refused with the hint; no converter ready; a PDF over 100 pages refused. |
| Routing | All cases of §4.2, with fake converters: models first for PDFs, service when no models, skipped with a hint when neither. |
| Conversion in the app | A small DOCX, PPTX, XLSX, Markdown and HTML: a DCLX with `document.xml`, the original inside, title, tables. |
| Same, changed, moved | All cases of §6.2, for files and addresses. |
| Jobs | No kind can start without Start (a fake second kind tries); Overview, Start, Cancel, Stop, Retry; `--dry-run`; a worker crash on one file; a backend restart in the middle resumes; leases; `/library jobs` shows only `library_add`, `/jobs` all (with a fake second kind). |
| Docling Serve | A fake server (FastAPI in the test) with `/health` and the async API, which returns a Docling JSON: a DCLX is saved, its version names the service. Not reachable: retries, then failed. Key in `X-Api-Key`, never shown. |
| `/services` | Docling Serve off by default; URL and key saved; key for each service; status without and with models. |
| Store lock | Two conversions and a web page at the same time: none waits for another's conversion. |
| Delete | By UUID and by prefix; ambiguous prefix; a table refused; `--version`; whole item; refused during a job; the sessions named; the folder is in the trash and nothing is deleted. |
| Commands | `parseInput` for `/library add ~/a "b c" https://x --only pdf`, `/library delete 08ea0d35`, `/library jobs`, `/jobs stop 7f3a`, errors. |
| By hand | A folder of 50 mixed files and 3 addresses: with the models in the app, and with a local docling-serve (`uvx --from docling-serve docling-serve run`). |

---

## 12. Steps

| Step | Contents | Useful alone because |
| --- | --- | --- |
| **1. Text formats, one file** | Extras of docling-slim; `backend/converter.py` (worker); format detection; store lock change (§6.3); `/library add <file>` with the overview and Start, but without jobs (it waits in the chat) | DOCX, PPTX, Markdown… in the library |
| **2. Jobs** | `backend/jobs.py` with SQLite, kinds, runner, leases; folders, recursive, filters, `--dry-run`; `/jobs`, `/library jobs`, stop, retry; the Jobs view and the section in the Library; `list_jobs` | Whole folders in the background |
| **3. Addresses and delete** | General download (all types, limits); addresses in `/library add`; several addresses in **Add web page**; `/library delete` with the confirmation, whole asset in `move_to_trash` | PDFs and office files from the web; tidy the library |
| **4. PDFs in the app** | Group `pdf`, `npm run setup -- --pdf`, page images, page count and time estimate, model download message, limits; PDFs in `read_webpage` | PDFs without a server |
| **5. Docling Serve** | `/services` entry, key for each service, routing, the async client, the privacy confirmation | PDFs without a local install; old Office, XBRL, audio |
| **6. View** | Add files…, drop, Show in folder, filters in the list, notifications | Easier to use |

Steps 1 and 2 can be one pull request. Step 4 comes before 5 now, because the models in the app are first for PDFs (decision 3).

---

## 13. Questions left

None. The only open point is in the ontology plan: that `ontology_ingest` jobs wait for Start, grouped as one job (§5.2).
