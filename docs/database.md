# The database

Earth Explorer has two SQLite files in `.local/db/`:

| File | What it holds | If you lose it |
| --- | --- | --- |
| `catalogue.sqlite` | What is known of every table, document and session: titles, versions, files, origins, and which session used what | The assets can't be shown. Restore it from `.local/backups/` |
| `cache.sqlite` | Places that were looked up, for 30 days | Nothing. The app looks the places up again |

The data itself is not in the database: the rows of a table are in Parquet files, a document is a DocLang archive, and a session is a JSONL file. See [data.md](data.md).

A test checks that every table and every column of both files is in this document (`tests/backend/test_docs.py`).

## How the catalogue is used

- **One writer.** The backend writes in one thread, one change at a time, each in a transaction (`BEGIN IMMEDIATE` … `COMMIT`). Reads use their own connection and see the last finished change. See `store/database.py`.
- **WAL mode,** with foreign keys on, and a wait of 5 seconds when the file is busy.
- **Only the backend writes.** The Electron app asks the backend; the trash command takes the same lock as the app, so it runs only when the app is closed.
- **Times** are text in UTC with milliseconds, such as `2026-12-25T07:41:56.123Z`, so that text order is time order.
- **Folders** are relative to the data home, such as `assets/<asset_id>/v2`, so that you can move or copy the home.
- **A version** is always known by `(asset_id, number)`. A reference such as `3f0c1a2b_v2` is the first 8 characters of the id and the number.
- All tables are `STRICT`: a value of the wrong type is refused.

## Migrations

The tables are made by the files in `src/backend/earth_explorer/store/migrations/`, named `NNNN_name.sql`. At start, the backend applies the files that the catalogue doesn't have yet, each in one transaction, in number order.

- `schema_migrations` keeps each applied file with its SHA-256. If an applied file changed later, the backend stops with "changed after it was applied". **Never change a migration that is in a release: add a new one.**
- If the catalogue has a migration that the backend doesn't know, the backend stops with "needs a newer Earth Explorer". An older app never changes a newer catalogue.
- Before it applies a migration to a catalogue that has data, the backend copies the catalogue to `.local/backups/catalogue-<time>.sqlite`.

See [development.md](development.md#add-a-migration) for how to add one.

## Assets

An asset is a table or a document. It has one or more versions; the files of a version never change.

### `schema_migrations`

The migrations that were applied. Written by `Catalogue` at start.

| Column | Meaning |
| --- | --- |
| `number` | The number at the start of the file name. Primary key |
| `name` | The file name |
| `checksum` | SHA-256 of the file as it was applied |
| `applied` | When |

### `assets`

One row for each table or document, live or in the trash. Written by `AssetStore`; read by all lists and lookups.

| Column | Meaning |
| --- | --- |
| `asset_id` | A UUID. Primary key. The first 8 characters are unique too (index `assets_short_id`) |
| `kind` | `table` or `document` |
| `title` | The title. A document has the title of its latest version |
| `created` | When the first version was made |
| `updated` | When the current version was made. The order of the lists |
| `license` | The license notice of the data, such as "© OpenStreetMap contributors, ODbL 1.0 …", or empty |
| `origin_type` | How it was made: `search`, `web`, `derived`, `edited`, `copy`, `extracted`, `app`, `chat`, `file` (from `/library add`), `collection` (the description of a collection) or `analysis` (saved from the results of an analysis job). Migrations 4 and 22 made the table again to add the last three |
| `origin_key` | What makes a new version of this asset, not a new asset: `search:<sha256>` for a search, the address for a web page. Unique among live assets of a kind (index `assets_origin`) |
| `last_number` | The highest version number given, also to a version that was never finished or is in the trash. Numbers are never used twice |
| `current_number` | The version that is shown. Empty while the first version is written |
| `state` | `live` or `trash` |

Index `assets_by_update (kind, state, updated DESC, asset_id DESC)` gives the lists their pages without sorting (see [Pages](#pages)).

### `versions`

One row for each version.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number` | Primary key |
| `created` | When it was made |
| `title` | The title of a document version. Empty for a table version |
| `folder` | Where its files are now: `assets/<id>/v<n>`, or a folder in `trash/` |
| `bytes` | The size of its files |
| `state` | `pending` (written and awaiting publication), `live`, `trash`, or `quarantined` (files were missing or changed, or an analysis input was withdrawn before publication) |

### `files`

The files of a version, with their size and SHA-256. At start, a version that didn't finish is checked against these.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `name` | Primary key. `name` is the file name in the folder |
| `role` | `data` (`data.parquet`), `areas` (`areas.json.gz`) or `document` (`document.dclx`) |
| `bytes` | Its size |
| `sha256` | Its digest (index `files_by_digest`) |

### `storage_operations`

Each change of files: a new version, or a move to or from the trash. See [data.md](data.md#how-a-version-is-saved) for the steps and the recovery.

| Column | Meaning |
| --- | --- |
| `operation_id` | A UUID. Primary key |
| `action` | `publish`, `trash` or `restore` |
| `asset_id`, `number` | The version |
| `source_folder` | Where the files come from: `staging/<operation_id>` for a new version |
| `target_folder` | Where they go |
| `state` | `reserved` → `staged` → `committed`, or `abandoned` (stopped before staging) or `quarantined`. For analysis jobs the store checks the inputs again in the transaction that makes a version live, including during startup recovery. A withdrawn output goes to quarantine and the last live version stays current. |
| `created`, `updated` | When it started, and its last change |
| `job_item` | The `operation_id` of the job item that saved this version, or empty. Index `storage_operations_by_job_item` lets one item commit once: saving the item again, such as after a crash, finds its version and saves nothing |

Index `storage_operations_open` has only the operations that are `reserved` or `staged`: the ones that the backend reads at start.

### `trash_moves`

Each move to the trash, for the trash command.

| Column | Meaning |
| --- | --- |
| `move_id` | A UUID. Primary key. `trash restore <move_id>` uses it |
| `asset_id`, `number` | The version that moved |
| `whole_asset` | `1` when it was the last live version, so that the asset went to the trash with it. Older moves took the whole asset folder then; a restore still handles them |
| `moved` | When |
| `from_folder`, `to_folder` | Where it was, and where it is in `trash/` |
| `restored` | When it was put back, or empty |

Index `trash_moves_by_asset (asset_id, number)` finds the moves of a version.

## Tables

### `table_versions`

The facts of a table version. The rows are in `data.parquet`.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number` | Primary key |
| `rows` | The number of rows |
| `what` | What a row is, such as "Airports" |
| `source` | Where the data comes from, in words |
| `found` | How many the search found. Can be more than `rows` |
| `years_note` | For the model: which columns are years, and how they are written |

### `table_columns`

The columns of a table version, in order.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `ordinal` | Primary key. `ordinal` is the place of the column, from 0 |
| `name` | The column name |
| `type` | The type in the Parquet file, as DuckDB names it |
| `role` | What the app does with it, such as `label`, `latitude`, `url` or `measure`, or empty |
| `kind` | The kind of column in the app: `text`, `number`, `integer`, `boolean`, `date`, `timestamp`, `url`, `coordinate` or `choice` |
| `filled` | How many rows have a value |

### `column_options`

The options of a `choice` column, in order.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `column_ordinal`, `ordinal` | Primary key |
| `label` | The option, such as `rent` |

### `searches`

The search that made a table version, with `find_features`, `search_wikidata` or `query_wikidata`.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number` | Primary key |
| `provider` | `overpass`, `wikidata_kind` or `sparql` |
| `service_url` | The address of the service |
| `lookup_digest` | SHA-256 of the request in a fixed form (index `searches_by_digest`). The same request makes a new version of the same asset |
| `kind_text` | The kind that was asked for, in a search by kind |
| `query_text` | What was sent: Overpass QL or SPARQL |
| `around_lat`, `around_lon`, `around_km` | The circle of a search near a place |
| `circle_label` | The name of that place |

### `search_tags`

The OpenStreetMap tags of an Overpass search.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `ordinal` | Primary key |
| `key` | Such as `aeroway` |
| `value` | Such as `aerodrome`, or `*` for any value |

### `search_kinds`

The Wikidata kinds that matched the text of a search by kind.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `ordinal` | Primary key |
| `wikidata_id` | Such as `Q8502` |
| `label`, `description` | As Wikidata gives them |
| `used` | `1` for the kind that was searched, `0` for the others |

### `areas`

The areas that a search looked in. Their shapes are GeoJSON in `areas.json.gz` of the version.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `ordinal` | Primary key |
| `name` | The name of the area |
| `osm_type`, `osm_id` | The OpenStreetMap object (index `areas_by_osm`) |
| `wikidata_id` | The Wikidata item (index `areas_by_wikidata`) |
| `south`, `west`, `north`, `east` | Its bounding box |
| `found` | How many the search found in it |
| `geojson_file`, `geojson_index` | The file with the shape, and the place of the shape in its list |

### `recipes`

How a table version was made when it was not a search.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number` | Primary key |
| `type` | `derived` (by SQL), `edited`, `copy`, `extracted` (from a document), `app` (New table), `chat` (`create_table`) or `analysis` (the documents are in `analysis_artifact_sources`) |
| `sql` | The SQL of a derived table |
| `from_number` | The version that was edited or copied |
| `table_number` | The table of the document that was extracted |

### `recipe_inputs`

The tables that a recipe read. No foreign key to them: an input can go to the trash later.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `ordinal` | Primary key |
| `input_asset_id`, `input_number` | The version that was read (index `recipe_inputs_by_input`) |
| `input_title` | Its title at the time |

## Documents

### `document_versions`

The facts of a document version. The document is `document.dclx`.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number` | Primary key |
| `format` | The format of the original, such as `html` |
| `pages` | The number of pages, if it has pages |
| `texts`, `tables` | The number of text items and tables |

### `acquisitions`

Where the original of a document came from, and when.

| Column | Meaning |
| --- | --- |
| `acquisition_id` | A UUID. Primary key. One for each version (index `acquisitions_by_version`) |
| `asset_id`, `number` | The version |
| `source_kind` | `web` or `file` |
| `locator` | The address or path as it was given (index `acquisitions_by_locator`) |
| `final_url` | The address after redirects |
| `original_sha256` | SHA-256 of the original (index `acquisitions_by_digest`) |
| `bytes` | The size of the original |
| `retrieved` | When it was read |

### `document_edits`

Versions that were made by changing an earlier version, and not by converting the original (`document_edits.py`). They have no row in `acquisitions` and `conversions`: those of the origin count.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number` | Primary key |
| `parent_number` | The version whose file was changed |
| `origin_number` | The converted version that it goes back to |
| `made_by` | The operation of the job, such as `describe_pictures`, or what the user decided about its results. Or the tool that measured a picture, `locate_map` or `read_chart`, or that saved materials, `save_materials` |
| `job_no` | The job, or empty |

### `document_edit_changes`

The descriptions of pictures and tables, the classes and the data of pictures, the levels of headings, and the annotations, that differ from the parent.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `kind`, `item_number` | Primary key: the version, `picture`, `table`, `class` or `data` (of a picture), `heading` or `annotations`, and its number in the document (always 1 for annotations). The headings are those of the running text |
| `before`, `after` | The description or the class, or empty for none. For a heading its level, such as `3`. For the data of a picture its rows as JSON, the header first. For annotations how many materials, values, formulations and instances there are, as JSON: what they are is in the DCLX file |

### `conversions`

How the original became a DocLang document.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number` | Primary key |
| `converter` | The route: `app` (Docling in the worker process), `app_models` (the same, with Docling's models for PDFs and images), `service` (Docling Serve), `import` (a DCLX that was kept), or `docling` (read by a model: a web page converted in the backend, or a PDF in the worker) |
| `docling`, `docling_core` | Their versions |
| `endpoint` | The Docling Serve address, or empty when Docling ran in the app |
| `status` | `success` or `partial`. A partial conversion of the original of a complete current version is not saved |
| `job_no`, `ordinal` | The job item that made it, or empty |
| `pipeline` | How Docling read it: `standard` (layout, tables and OCR), `vlm` (a vision-language model), `simple` (text formats), `import` (DocLang or Docling JSON that was kept or read), or empty when unknown, such as for the conversions on Docling Serve before 27 December 2026 |
| `model` | The VLM preset, such as `granite_docling_v2_2b`, or empty |
| `model_repo` | The Hugging Face repository of the model that was loaded; for the standard pipeline, the layout model |
| `model_revision` | The commit of the model's weights, or empty when unknown |
| `engine`, `engine_version` | `mlx` or `transformers` and its version, for a VLM in the app; else empty |
| `reported` | Who said so: `app` (the worker or the backend saw it), `request` (only what was asked of Docling Serve), `server` (Docling Serve's answer), or empty |

### `conversion_warnings`

What Docling warned about while it converted a version, such as a part it could not read.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `ordinal` | Primary key |
| `message` | The warning, at most 500 characters |

### `document_metadata`

What is said about a document besides its content: a title and the fields of a BibTeX entry, such as authors, year, journal and DOI,
that a model (`edit_document_metadata`) or the user gives. See `document_metadata.py`. The content never changes here:
the versions, their files and the title that the converter read stay as they are. A title here wins over the one of
the current version, also after a new version: `assets.title` is a copy of it, for the lists and the search.

| Column | Meaning |
| --- | --- |
| `asset_id`, `field` | Primary key. `field` is one of `FIELDS` in `document_metadata.py`, such as `title`, `entry_type`, `document_type`, `authors`, `year`, `journal`, `doi`. Rows of fields that are no longer offered (`regions`, `countries`, `basins`, `fields`, `formations`, `ages`, from before the BibTeX fields) stay, unseen |
| `value` | JSON: a text, a year or a list of texts |
| `set_by` | `model` or `user` |
| `updated` | When it was set |

### `metadata_changes`

Every change of a title or a field, so that it can be looked up and undone.

| Column | Meaning |
| --- | --- |
| `change_no` | Primary key, in the order of the changes |
| `asset_id` | The document (index `metadata_changes_by_asset`) |
| `field` | The field that changed |
| `old`, `new` | The value before and after, as JSON; empty when there was none |
| `set_by` | `model` or `user` |
| `time` | When |

### `analysis_evidence`

Exact places in versions of documents, checked once against the file (`evidence.py`). What analysis jobs find points to them (`analysis_finding_evidence`). A place in a new version of a document is new evidence.

| Column | Meaning |
| --- | --- |
| `evidence_id` | Primary key, a UUID |
| `asset_id`, `number` | The version that says it. No foreign key, so that citations never stop a version from being removed |
| `archive_sha256` | The DCLX file that was read. Evidence opens only from the same file |
| `index_revision` | How its elements were read (`REVISION` in `document_index.py`) |
| `kind` | `text`, `cell` or `picture` |
| `selector` | Where, as JSON: `spans` of element paths with start and end in their texts (Unicode code points from 0, the end not included), a `cell` of a `table` with its `row` and `column` from 1, or a `picture` with a `box` in pixels. Unique in a version and index revision |
| `excerpt` | The words there, as they are written. Empty for a picture |
| `content_sha256` | SHA-256 of the elements, or of the image |
| `page` | The page, from 1 |
| `created` | When |

### `sources`

A file path or an address that documents come from (plan of the library, §6.2). See `store/sources.py`.

| Column | Meaning |
| --- | --- |
| `source_id` | Primary key |
| `kind`, `locator` | `file` and its absolute path, or `web` and the address as typed. Unique |

### `source_bindings`

Which document a source belongs to. The same content from two places is one document with two sources. When one copy changes, it splits off: its source is unbound from the old document and bound to a new one.

| Column | Meaning |
| --- | --- |
| `source_id`, `bound` | Primary key |
| `asset_id` | The document |
| `unbound` | When the source moved to another document, or empty. Index `source_bindings_open` allows one open binding for each source; `source_bindings_by_asset` finds the sources of a document |

### `analysis_requests`

What a job that asks a model about documents was asked for, one row for each job (`analysis_jobs.py`). `origin`, `request_id` and `intent` are unique together, so the same request finds its job again.

| Column | Meaning |
| --- | --- |
| `job_no` | Primary key, the job |
| `origin` | `chat` or `jobs` (the form) |
| `request_id` | A UUID from the app: the question in the chat, or one use of the form. Never from a model |
| `intent` | SHA-256 of the request with its defaults filled in |
| `call_id` | The tool call that asked, or empty |
| `operation`, `operation_revision` | What it does (`analysis_operations.py`), and the revision that the overview was made with |
| `index_revision` | How the places in documents were counted (`REVISION` in `document_index.py`) |
| `request` | JSON: scope, options, parts, models and `dry_run`; also which agent asked (`requester`), which is no part of `intent` |
| `routes` | JSON: for each part of the operation its model, why it is that one, where it runs, and a digest of its address. Never a key |
| `basis` | SHA-256 of the operation and its models. Index `analysis_requests_by_basis` finds earlier jobs whose times can be compared |
| `plan` | JSON with the `version` of its form (`analysis_plan.py`): the limits of each model when the overview was made, and for each kind of step how many there are and how long the longest request is. Empty for jobs from before (migration 27) |

### `analysis_sources`

The versions that a job reads, written down when it is asked for.

| Column | Meaning |
| --- | --- |
| `job_no`, `position` | Primary key |
| `asset_id`, `number` | The version, once in a job. No foreign key. Index `analysis_sources_by_asset` finds the jobs that use a document |
| `title` | Its title then |
| `sha256` | Of its DCLX file. Another file is not read. Empty for a table |
| `baseline` | JSON: the metadata that the operation may change, with the latest change of each field |
| `excluded` | Why it is not read, or empty |

### `document_analysis_items`

One row for each document of such a job, and for each step after them, beside its row in `job_items`.

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal` | Primary key |
| `position` | The document in `analysis_sources`. Empty for a step (migration 23) |
| `part` | `read` (a document), or a step after the documents: `combine` (puts results of others together) or `write` (makes the new document or table) |
| `label` | The name of a step, such as "Combine documents 1 to 8" |
| `coverage` | JSON: what of it can be read, and what not. Empty when it is skipped |

### `analysis_units`

The steps of a document, with their answers. A step with an answer is not asked for again.

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal`, `position` | Primary key: the document, and the step in it. Index `analysis_units_by_state` counts them |
| `stage` | The stage of the operation, such as `read`, or `finish` |
| `key`, `label` | Its name in the document, unique there, and for people |
| `selector` | JSON: what it reads |
| `state` | `waiting`, `answered` (the answer is kept, the document is not saved yet), `done`, `failed`, or `excluded` (no longer wanted) |
| `run_revision`, `generation` | The run and the attempt of the document that settled it |
| `result` | JSON: the answer, after its check |
| `seconds` | How long it took, without waiting for its turn |
| `code`, `reason` | Why it failed |
| `updated` | When it changed |

### `analysis_talks`

What a step said that is an agent of its own, such as for one map, so that a job that was stopped goes on where it was. It is written after each answer. The images are left out.

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal`, `position` | Primary key: the step |
| `run_revision` | The run in which it was written |
| `talk` | JSON: the messages after the first two, what the agent wants to save, and what it said at the end |
| `updated` | When it changed |

### `analysis_runs`

What was approved: one row for Start, and one for each Retry.

| Column | Meaning |
| --- | --- |
| `job_no`, `run_revision` | Primary key |
| `documents` | How many documents it was approved for |
| `max_calls` | The most requests that it may send |
| `calls` | Those that it took, counted before each is sent. One that the server turned away for its rate limit is given back |
| `approved` | When |

### `analysis_calls`

Every request that was sent to a model, also without an answer. What was asked and said is in the [session](sessions.md#sessions-of-jobs) of the document.

| Column | Meaning |
| --- | --- |
| `call_no` | Primary key |
| `job_no`, `ordinal`, `position` | The step. Index `analysis_calls_by_unit` counts its requests |
| `run_revision`, `generation` | The run and the attempt of the document |
| `role` | The part of the operation whose model it asked |
| `repair` | 1 when it asks again after an answer that could not be used |
| `started`, `ended` | When. Index `analysis_calls_open` has those without an end |
| `outcome` | `answered`, `invalid` (an answer that could not be used), `limited` (turned away), `failed`, or `uncertain`: sent, and nobody knows whether it was answered and paid for |
| `code`, `status` | Why, and the HTTP status |
| `seconds`, `input_tokens`, `output_tokens` | How long it took, and what the server counted |

### `analysis_findings`

One value that a job found in a version of a document (`analysis_results.py`). It never changes.

| Column | Meaning |
| --- | --- |
| `finding_id` | Primary key, a UUID |
| `job_no`, `ordinal`, `unit` | The document in the job, and the step that found it |
| `run_revision` | The approved run |
| `asset_id`, `number` | The version that was read |
| `field`, `position` | What it is about, such as `references`, and its place in the list, from 1. Unique in a document of a job |
| `value` | JSON |
| `method` | `transcribed`: the words are in the document. `inferred`: the model concluded it |
| `model`, `operation_revision` | Who found it: the name of the model, and the revision of the operation with its prompts |
| `created` | When |

### `analysis_finding_evidence`

| Column | Meaning |
| --- | --- |
| `finding_id`, `position` | Primary key |
| `evidence_id` | The place, in `analysis_evidence`. Index `analysis_finding_evidence_by_evidence` finds what cites a place |

### `analysis_changes`

What a job made of its findings for one field of a document. One row for each field.

| Column | Meaning |
| --- | --- |
| `change_id` | Primary key, a UUID |
| `job_no`, `ordinal`, `field` | Unique together |
| `asset_id`, `number` | The version that was read |
| `before`, `baseline` | JSON: what the document said, and the number of the latest change of the field then |
| `after` | JSON: what was found, or empty |
| `digest` | Of the value as it is compared. Index `analysis_changes_by_value` finds what was rejected before |
| `state` | `saved`, `unchanged`, `kept` (the document has another value, which stays; migration 21), `pending` (waits for the user, in a job that was asked to), `accepted`, `rejected`, `undone`, `unsavable` (too long, or too many), `none_found` or `found` (a label or a row that stays in the job; migration 22). `rejected` then means left out. Index `analysis_changes_by_state` |
| `reason` | Why it isn't saved, or what to know about it |
| `change_no` | The change in `metadata_changes` that it made |

### `analysis_result_revisions`

Counted up with each document that is saved and each decision. A view and a decision name the revision that they mean.

| Column | Meaning |
| --- | --- |
| `job_no`, `revision` | Primary key |
| `action` | `document`, or what the user did: `accept`, `reject`, `undo` or `reopen` |
| `action_id`, `asked`, `result` | For a decision: a UUID for the click, unique; the digest of what it asked; and what came out, as JSON, for a click that comes twice |
| `created` | When |

### `analysis_decisions`

| Column | Meaning |
| --- | --- |
| `job_no`, `revision`, `change_id` | Primary key: the decision and the result. Index `analysis_decisions_by_change` has the history of a result |
| `state_before`, `state_after` | Its states |
| `change_no` | The change in `metadata_changes` that it made, or empty |

### `analysis_receipts`

Written in the transaction that saves the results of a document, so that a document is saved once, also when the app stops right after.

| Column | Meaning |
| --- | --- |
| `operation_id` | Primary key, from `job_items` |
| `job_no`, `ordinal`, `revision` | The document, and the revision of the results that it made |
| `notes` | JSON: the fields that were not found, how the list of references was found, and whether the document could be read in full |
| `created` | When |

### `analysis_artifact_sources`

The documents behind a table or a document that an analysis job made (`analysis_tables.py`, `analysis_outputs.py`): every document of the job, also those that gave nothing. Each row of the table has the `change_id` of its result in the column **Result ID**.

| Column | Meaning |
| --- | --- |
| `asset_id`, `number`, `ordinal` | Primary key: the version of the table, and the document in the job |
| `job_no` | The job. Index `analysis_artifact_sources_by_job` finds the tables of a job |
| `revision` | The revision of the results that was saved |
| `disposition` | `used`, `none` (nothing was found, or everything was left out), `failed` or `excluded` (not read) |
| `rows` | How many of its results are in the table, or how many sentences cite it |

### `analysis_step_inputs`

What a step of a job needs before it can run (`analysis_steps.py`): items before it in the same job.

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal`, `input` | Primary key: the step, and the item that it needs. Index `analysis_step_inputs_by_input` finds the steps after an item |

### `analysis_gaps`

Documents that could not be read, and that the user chose to write without.

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal`, `run_revision` | Primary key: the document, and the run that the decision started |
| `reason` | Why it could not be read |
| `accepted` | When the user decided |
| `withdrawn` | When a later Retry did read it. The decision counts until then |

### `analysis_outputs`

What a job made of many documents (`analysis_outputs.py`), a row for each time that it wrote. The latest counts.

| Column | Meaning |
| --- | --- |
| `operation_id` | Primary key: `job_items.operation_id` of the step that wrote. The version has it in `storage_operations.job_item`, so a restart doesn't write twice |
| `job_no`, `ordinal`, `run_revision` | The job, the step and the run. Index `analysis_outputs_by_job` |
| `outcome` | `published`, `published_with_gaps` (without documents that could not be read) or `no_results` (nothing was made) |
| `asset_id`, `number` | The version that was made |
| `notes` | JSON: how many documents were used, and how many sentences or rows there are |
| `created` | When |

### `analysis_statements`

The sentences that a model wrote for a document, also those that were left out after the check.

| Column | Meaning |
| --- | --- |
| `statement_id` | Primary key, a UUID |
| `operation_id`, `position` | What it was written for, and its place there. Unique together |
| `heading`, `text` | Its section, and the sentence |
| `verdict` | `supported`, `contradicted` or `insufficient`. Only supported ones are in the document |
| `reason` | Why it was left out |
| `place` | JSON: where it is in the document that was saved, as `selector` in `analysis_evidence` |

### `analysis_statement_sources`

The passages behind a sentence. With `analysis_findings`, each sentence leads to exact places in the first documents, also when steps in between put them together.

| Column | Meaning |
| --- | --- |
| `statement_id`, `position` | Primary key |
| `finding_id` | What was found in the document |
| `evidence_id` | The exact place |

### `agent_tasks`

A task that an agent does by itself (`agent_task_jobs.py`), one row for each job (migration 28). `origin`, `request_id`, `intent` and `executor` are unique together, so the same request finds its job again.

| Column | Meaning |
| --- | --- |
| `job_no` | Primary key, the job |
| `origin`, `request_id`, `call_id` | As in `analysis_requests` |
| `intent` | SHA-256 of what was asked for, without the agent |
| `task`, `task_revision` | What it does (`agent_tasks.py`), and the revision that the overview was made with |
| `request` | JSON: the subject, the regions, the table, the title, `no_lookups`, `dry_run`, and who asked |
| `executor` | The agent that does it |
| `chosen` | How it was chosen: `only` (no other can), `default` (nobody chose), `chat` or `jobs` (the form) |
| `was_default` | 1 when a request without an agent got this one then. Such a request finds this job also when the default is another one later (index `agent_tasks_default`) |
| `profile` | JSON with all that it runs with, which Start approves: instructions, tools, services with their addresses, the model, and the limits. Never a key |
| `input` | JSON: the version of the saved table, its columns and its SHA-256. Empty without one |
| `run` | Goes up with each Retry. The limits are for all runs together |
| `outcome` | `published`, or `no_results` when there was nothing to put in a table |
| `asset_id`, `number` | The table that it made |
| `notes` | JSON: for each region the number of places, where they are from, and what was searched |

### `agent_task_events`

Everything that such a task did, in order (migration 28): written down before it starts, so the limits count it whatever happens next. What the model and its tools said is the conversation that Resume goes on with.

| Column | Meaning |
| --- | --- |
| `event_no` | Primary key |
| `job_no`, `run`, `generation` | The job, the run, and the attempt of its item |
| `position`, `place` | The step, and which of the tools that its answer called |
| `kind`, `name` | `model`, `tool` or `lookup`, and the name of the model, the tool or the service. Index `agent_task_events_by_job` counts them |
| `identity` | SHA-256 of what was asked |
| `started`, `ended` | When. Index `agent_task_events_open` finds those without an end at start, which become `uncertain` |
| `outcome`, `code`, `status` | As in `analysis_calls`; also `refused`, for a tool call that was not allowed or not valid, and did nothing |
| `seconds` | How long it took |
| `reserved` | The tokens that a request could take, which count until the server says what it took |
| `input_tokens`, `output_tokens` | What the server counted |
| `result` | JSON: the message of the model, or what the tool answered |

## Jobs

Background work of all kinds, such as adding a folder to the library. Written by `Jobs` (`jobs.py`). Each job waits for **Start** after its scan; see [the plan of the library](https://github.com/PeterStaar-IBM/earth-explorer/blob/main/.plans/completed/2026-12-25-library-add-v2.md), §5.

### `jobs`

| Column | Meaning |
| --- | --- |
| `job_no` | The number that `/jobs` shows, such as `#12`. Primary key, never used again |
| `name` | Its name for people, such as "Carbonate reservoir field reports": the chat model in use proposes it when the scan ends, from the given folder's name and the file names, if the model runs on this computer (not one of Ollama's cloud models) and the job is not a dry run; or else "8 PDFs from update111" (`job_names.py`). Empty until it is named |
| `job_id` | A UUID (version 4), unique: the number counts up in this catalogue, the UUID names the job anywhere. Migration 15 gave the jobs from before a random one |
| `kind` | What the job does, such as `library_add`. The kind adds its own tables for its options |
| `state` | `scanning` → `waiting_for_start` (or `dry_run`, `failed`, `cancelled`) → `running` → `done`, `done_with_errors`, `failed` or `stopped` |
| `title` | Such as the folder that is added |
| `session_id` | The session in which it was asked for, or empty |
| `created`, `updated`, `started`, `ended` | When |
| `revision` | Raised by each change of the overview. Start must name the revision that was shown |
| `approved_revision` | The revision that was started |
| `expires` | A job that still waits for Start then is cancelled (after 24 hours) |
| `message` | Why it failed or was cancelled, or "Nothing to do." |
| `hidden` | When **Clear finished jobs** hid it in the views. The job stays here |

Index `jobs_by_kind (kind, job_no DESC)` gives `/library jobs` its pages, and `jobs_by_state` has only the active jobs. `jobs_by_id` keeps the UUIDs unique. Two triggers make sure every job has one: `jobs_get_an_id` gives a job that is saved without one a random UUID, and `jobs_keep_their_id` refuses a change that takes it away or changes it.

### `job_items`

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal` | Primary key. The ordinal counts from 1 in the order of the scan |
| `state` | `planned` or `skipped` (with the reason) before Start; then `waiting` → `running` → `done`, `failed`, `stopped`, `retry_wait` or `needs_review` (it changed since Start) |
| `operation_id` | A UUID, the same for each attempt. In an analysis job it is also the UUID of the [session](sessions.md#sessions-of-jobs) of the document. The version that the item saves names it (`storage_operations.job_item`) |
| `attempts` | How often it was given out |
| `generation` | Raised each time it is given out: an answer of an older generation is not kept |
| `lease_until` | The runner extends it while the item runs. On restart, unfinished work returns to waiting under a running job or stopped under a stopped job. A committed version can restore the result without another conversion. Pending collection writes finish when the item runs again |
| `retry_at` | For `retry_wait`: not before then |
| `error_code`, `reason` | Why it failed or was skipped, such as `worker_stopped` and "Docling stopped on this file." |
| `updated` | Its last change |

Index `job_items_runnable` has only the items that wait; `job_items_by_state (job_no, state, ordinal)` gives "Only the failed" its pages.

### `job_attempts`

One row each time an item is given out.

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal`, `generation` | Primary key |
| `started`, `ended` | When |
| `worker` | `app`, `app_models` or `service` |
| `remote_task` | The task at Docling Serve, saved as soon as the server accepts the file |
| `outcome` | `done`, `failed`, `stopped`, or `lost` (it was running when the app stopped) |
| `message` | What went wrong |

### `library_add_options`

The request of a `/library add` job, written when it is made, with its filters and roots.

| Column | Meaning |
| --- | --- |
| `job_no` | Primary key |
| `flat`, `dry_run`, `again` | 0 or 1: `--flat`, `--dry-run`, `--again` |
| `via` | `app` or `service`, or empty |
| `collection` | The name of a collection, or empty |
| `service_url` | The address of Docling Serve that the scan found and the overview named (migration 10). Files of the job go only to it. Empty when no file goes to Docling Serve, or for a job planned before migration 10: such a job sends nothing |
| `model` | `--model`: the preset of Docling's vision-language model for PDFs and images, as Docling names it (migration 13). Empty: the standard pipeline |
| `model_engine`, `model_repo`, `model_revision` | The choice that the scan made for the model and Start approves: `mlx` or `transformers`, and the exact weights in the Hugging Face cache. Resume and retry use it. Empty engine with a model: the model can't run, and `model_problem` says why |
| `model_problem` | Why the model can't run on this computer, such as weights that are not downloaded |
| `model_install`, `model_needs` | 1: the job installs the dependency group `vlm` before its first conversion with the model, for at least the version `model_needs` of the engine. 0 once it is done |
| `model_fallback_repo`, `model_fallback_revision` | The transformers weights that the job uses if MLX can't be installed, or empty |

### `library_add_filters`

| Column | Meaning |
| --- | --- |
| `job_no`, `mode`, `format` | Primary key. `mode` is `only` or `skip`; `format` is Docling's name, such as `docx` |

### `library_add_roots`

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal` | Primary key |
| `given` | As typed, such as `~/papers` |
| `locator` | The absolute path |
| `kind` | `file`, `folder` or `web` |

### `library_add_items`

One row for each item of a `/library add` job, with its `job_items` row.

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal` | Primary key |
| `root` | The ordinal of its root |
| `locator`, `relative_path` | The absolute path, and the path below its root |
| `bytes`, `modified`, `sha256` | What the scan read. The SHA-256 of the original inside the new DCLX must be the same, or the item needs review |
| `format` | Docling's name of the format, or empty (index `library_add_items_by_format`) |
| `route` | `app`, `app_models`, `service`, `keep` (a DCLX), `link` (the same content is in the library), or empty when skipped |
| `selected` | 0 when a check box of the overview took its format out |
| `expected`, `expected_asset` | What the scan expects: `new`, `version`, `split`, `link` or `unchanged`, and the document |
| `outcome`, `result_asset`, `result_number` | What happened, and the version, once done |
| `pages` | The pages of a PDF or an image (migration 7): the overview estimates the time from them |
| `service_task`, `service_url` | The task on Docling Serve and its address (migration 8), saved as soon as the server takes the file: after a restart the job asks for this task, and doesn't send the file again |
| `service_sending` | Set before submitting to Docling Serve (migration 11). Saving the task ID or establishing that the request was refused clears it. An uncertain upload keeps 1 across restarts and review. Explicit Retry clears the reviewed marker and requeues the item in a single transaction |
| `download`, `final_url`, `content_type` | For an address (migration 6): the downloaded file in `staging/`, the address after redirects, and the content type that the site gave. The downloads of a finished job go to the trash |

### `library_reconvert_options`

| Column | Meaning |
| --- | --- |
| `job_no` | Primary key: a `library_reconvert` job of `/library reconvert` (migration 6) |
| `via` | `app` or `service`, or empty for the automatic choice |
| `service_url` | As in `library_add_options` (migration 10) |
| `model`, `model_engine`, `model_repo`, `model_revision`, `model_problem`, `model_install`, `model_needs`, `model_fallback_repo`, `model_fallback_revision` | As in `library_add_options` (migration 13) |
| `again` | 0 or 1: `--again`, convert also a version that was converted with this model before (migration 13) |

### `library_reconvert_items`

| Column | Meaning |
| --- | --- |
| `job_no`, `ordinal` | Primary key, with its `job_items` row |
| `asset_id`, `number` | The document, and the version whose original is converted again (index `library_reconvert_items_by_asset`) |
| `format`, `route` | The format of the original, and its converter, as in `library_add_items` |
| `extracted` | The original, taken out of the DCLX by the scan, in `staging/` |
| `result_number` | The new version, once done |
| `pages` | The pages of a PDF or an image (migration 7), for the time estimate |
| `service_task`, `service_url` | The task on Docling Serve and its address (migration 8), as in `library_add_items` |
| `service_sending` | The upload to Docling Serve (migration 11), as in `library_add_items` |

### `list_revisions`

| Column | Meaning |
| --- | --- |
| `list` | `assets`, `jobs` or `collections`. Primary key |
| `revision` | Raised in the same transaction as each change of the list. A page cursor holds it, so a page knows when its list changed |

## Collections

Named, flat groups of documents and tables (migration 5). A document or table can be in several collections, and
each member keeps its path, such as `2019/survey.docx` from a folder. A collection shows the current version of each
member. Its name, short description and topics are also a document of their own: an asset with the origin type
`collection`, with a new version for each change. That document shows only with its collection, not in the Library.
When it goes to the trash, the collection goes too; when it is restored, the collection comes back, with
“(restored)” after its name if another collection took the name.

### `collections`

| Column | Meaning |
| --- | --- |
| `collection_id` | A UUID. Primary key; its first 8 characters are unique too (index `collections_short_id`) |
| `name`, `name_key` | The name, 1 to 100 characters, and the same in lower case. A live name is unique (index `collections_by_name`) |
| `description_asset` | The description document (index `collections_by_description`) |
| `description` | A copy of the short description of its current version, at most 2000 characters, for the lists |
| `created`, `updated` | When it was made, and when it or its members last changed |
| `state` | `live` or `trash`: the state of its description document (index `collections_in_order`) |

### `collection_members`

| Column | Meaning |
| --- | --- |
| `collection_id`, `asset_id` | Primary key. The asset is a document or a table, never a description document (index `collection_members_by_asset`) |
| `path` | The path inside the collection, or empty |
| `added` | When it was put in the collection (index `collection_members_in_order`, latest first) |
| `added_by_job` | The `/library add` job that put it in, or empty when you did |

### `collection_topics`

| Column | Meaning |
| --- | --- |
| `collection_id`, `ordinal` | Primary key. At most 20 topics |
| `topic` | Free text, at most 100 characters (index `collection_topics_by_topic`, without case) |

## Sessions

The logs themselves are files (see [sessions.md](sessions.md)). These tables are their index, and can always be made again from the files. Written by `SessionStore`.

### `sessions`

One row for each log.

| Column | Meaning |
| --- | --- |
| `session_id` | The id in the first line of the log. Primary key. A log from before sessions had an id gets `file:<name>`, and the API shows its id as empty |
| `file` | The name of the log in `sessions/`. Unique |
| `title` | The first question, or else the first `/go`, or else the commands that were used. Commands that only open a view, such as `/library` or `/jobs list`, are left out, and paths in the home folder start with `~` (migration 9 made the index again for this) |
| `title_source` | `question`, `go` or `commands`: a better source replaces the title |
| `created`, `updated` | The time of the first and of the last entry |
| `model` | The model of the last answer |
| `entries` | The number of lines in the index |
| `indexed_bytes` | The bytes of the log that the index has read. At start, the index reads from here to the end |

Index `sessions_by_start (created DESC, file DESC)` gives the list its pages.

### `session_asset_events`

Each time a session made, changed, reused or showed a version of an asset: the `asset` entries of the logs.

| Column | Meaning |
| --- | --- |
| `session_id`, `seq` | Primary key. `seq` is the line of the log, from 0 |
| `asset_id`, `number` | The version. No foreign key: the asset can be gone |
| `action` | `created`, `updated`, `reused`, `used`, `shown`, `attached` or `detached` |
| `time` | The time of the entry |

Index `session_asset_events_by_asset (asset_id, number, session_id)` answers "which sessions use this version".

## The cache

### `places`

In `cache.sqlite`. Written and read by `PlaceCache`.

| Column | Meaning |
| --- | --- |
| `key` | The address of the service and the place name in lower case. Primary key |
| `saved` | When, in seconds since 1970 |
| `results` | The matches, as JSON compressed with zlib. Rows older than 30 days are deleted when a new one is saved |

## Pages

The lists of assets and sessions come in pages of 50 (at most 100). A page starts after the last item of the page before it, in the order of the index (keyset paging), so a page costs the same at the start and at the end of a long list:

```sql
SELECT asset_id FROM assets
WHERE kind = 'table' AND state = 'live' AND (updated, asset_id) < (:updated, :asset_id)
ORDER BY updated DESC, asset_id DESC
LIMIT 51;
```

The 51st row only tells that there is more. The cursor of the next page holds the list, the last item and the revision of the list: for assets and jobs, their counter in `list_revisions`; for sessions, the number of sessions and their last change. When the revision changed, the page says `changed`, and the app offers "New items · Refresh". See `store/pages.py`.

With 20,000 assets, the first page takes about 17 ms on a Mac (it also adds up the total size), and a later page or a lookup by reference under 1 ms. `tests/backend/test_pages.py` checks that the query uses the index and doesn't sort.

## Example queries

Open the catalogue read-only while the app is closed, or use Python while it runs (`sqlite3 -readonly` can't read a WAL file after a clean close).

```sql
-- The live tables, the latest first, with the size of their current version.
SELECT substr(a.asset_id, 1, 8) || '_v' || a.current_number AS reference, a.title, v.bytes
FROM assets a JOIN versions v ON v.asset_id = a.asset_id AND v.number = a.current_number
WHERE a.kind = 'table' AND a.state = 'live'
ORDER BY a.updated DESC LIMIT 10;

-- The sessions that used a table.
SELECT DISTINCT s.file, s.title
FROM session_asset_events e JOIN sessions s USING (session_id)
WHERE e.asset_id = :asset_id;

-- The tables made from a table.
SELECT DISTINCT r.asset_id, r.number FROM recipe_inputs r WHERE r.input_asset_id = :asset_id;

-- What is in the trash, and can be restored.
SELECT move_id, asset_id, number, moved, to_folder FROM trash_moves WHERE restored IS NULL;
```
