# The code

A test checks that every file of `src/` that Git knows is in this document (`tests/backend/test_docs.py`).

```
src/
  backend/     the Python backend (FastAPI), and the PDF tool
  frontend/
    main/      the Electron main process
    renderer/  the window: globe, chat and views
  scripts/     setup and maintenance scripts
tests/
  backend/     Python tests of the backend
  frontend/    tests of the window code, without Electron
  integration/ tests that start the real backend against local stand-ins for the services
docs/          this documentation
vendor/        the DocLang viewer, fetched by setup (Git ignores it)
.tools/        Node.js and uv for launch.sh, if you put them there (Git ignores it)
```

## Backend: `src/backend/`

| File | What it does |
| --- | --- |
| `src/backend/pyproject.toml` | The Python package, its dependencies and the optional groups (`pdf` for PDFs and images in the library, `documents` for the PDF tool) |
| `src/backend/.python-version` | The Python version that uv uses |
| `src/backend/uv.lock` | The exact versions of all Python packages |
| `src/backend/earth_explorer/__init__.py` | Makes `earth_explorer` a package |
| `src/backend/earth_explorer/main.py` | The HTTP API: its routes, the token check, and the start and stop of the backend |
| `src/backend/earth_explorer/settings.py` | Reads and saves the settings files, and `AppError`, the errors that the user sees |
| `src/backend/earth_explorer/paths.py` | The folders of the data home, and its lock |
| `src/backend/earth_explorer/geocoding.py` | Finds places by name, with Nominatim, Open-Meteo and Wikidata |
| `src/backend/earth_explorer/place_cache.py` | Remembers places and their borders for 30 days, in `cache.sqlite` |
| `src/backend/earth_explorer/models.py` | The chat models, `models.yaml`, the model of each task, and an answer with its tool steps |
| `src/backend/earth_explorer/screen_context.py` | What is open left of the chat: checks the payload of each view, looks its references up exactly, and writes the note for the model and the `screen` entry of the session log |
| `src/backend/earth_explorer/services.py` | The online services and `services.yaml` |
| `src/backend/earth_explorer/navigation.py` | Where `show_view` can go: checks the view and what it names |
| `src/backend/earth_explorer/permissions.py` | What one question may do: the groups of tools, what some of their arguments need, and advice that is only given to who may use the tools it names |
| `src/backend/earth_explorer/agents.py` | The agents of the chat: what is built in, what `agents.yaml` changes of it, and the agents that the user added |
| `src/backend/earth_explorer/prompts/common.v1.md` | What every agent is told. A line that starts with names of tools in brackets is only for who has them |
| `src/backend/earth_explorer/prompts/general.v1.md` | The prompt of General |
| `src/backend/earth_explorer/prompts/documents.v1.md` | The prompt of Documents |
| `src/backend/earth_explorer/prompts/geo.v1.md` | The prompt of Maps |
| `src/backend/earth_explorer/prompts/geographic-mapper.v1.md` | The prompt of Geographic mapper |
| `src/backend/earth_explorer/prompts/chart-mapper.v1.md` | The prompt of Chart mapper |
| `src/backend/earth_explorer/prompts/materials-expert.v1.md` | The prompt of Materials expert |
| `src/backend/earth_explorer/turns.py` | What the next request gets of the earlier questions: every step, only the answer, or nothing |
| `src/backend/earth_explorer/tools.py` | The tools for chat models |
| `src/backend/earth_explorer/trace.py` | Reports the requests to services, for the session log |
| `src/backend/earth_explorer/assets.py` | Saves and reads tables and documents, so that a crash never leaves half a version; the trash |
| `src/backend/earth_explorer/tables.py` | Reads and writes tables, and runs SQL on them in isolation (DuckDB) |
| `src/backend/earth_explorer/editing.py` | The kinds of column, the values that fit them, and edits |
| `src/backend/earth_explorer/charts.py` | Calculates the numbers behind a chart |
| `src/backend/earth_explorer/chart_reading.py` | Measures the lines, dots, bars and slices of a chart in its image |
| `src/backend/earth_explorer/georeference.py` | Calculates where the pixels of a map or a cross-section are on Earth |
| `src/backend/earth_explorer/chemistry.py` | Checks and draws molecules with RDKit, and counts the elements of a formula |
| `src/backend/earth_explorer/materials.py` | The materials of a document in its annotations: their mentions, values, compositions and formulations |
| `src/backend/earth_explorer/material_tools.py` | The tools that check molecules, and save and read the materials of a document |
| `src/backend/earth_explorer/material_databases.py` | Looks up molecules in PubChem, and crystals in databases with OPTIMADE |
| `src/backend/earth_explorer/picture_tools.py` | The tools that measure pictures of documents, and save the result in the document |
| `src/backend/earth_explorer/documents.py` | Reads web pages safely, converts them with Docling, and reads documents |
| `src/backend/earth_explorer/formats.py` | The formats of documents that the library reads, and how the format of a file is found |
| `src/backend/earth_explorer/converter.py` | The worker process that converts one document at a time with Docling, to DCLX with its original inside |
| `src/backend/earth_explorer/jobs.py` | Background jobs of any kind: the scan and the overview that waits for Start, the runner with its lanes, the event loop of the items that ask a model, Stop and the lock around each step that changes the library, and what a restart does |
| `src/backend/earth_explorer/doclang_io.py` | Opens DocLang archives with DocLang's native engine, with the limits and the errors of the app |
| `src/backend/earth_explorer/document_index.py` | The exact places in a document: each heading, text, list item, table cell and picture with its path in the markup, the search for a quote, and what could not be read |
| `src/backend/earth_explorer/evidence.py` | Evidence: places in versions of documents that were checked against the file, kept once each, and opened again only from the same file |
| `src/backend/earth_explorer/analysis_operations.py` | What an analysis can do: each operation with its stages, limits and options, and the check of a request for one |
| `src/backend/earth_explorer/extract_metadata.py` | The analysis that reads the metadata and the references of documents: how lists of references are found and cut into windows, the prompts, and the check of each answer against the document |
| `src/backend/earth_explorer/classify_documents.py` | The analysis that gives documents labels from a list |
| `src/backend/earth_explorer/classify_types.py` | The analysis that says what type of document each one is |
| `src/backend/earth_explorer/document_types.py` | The list of domains, families and types, with an ID for each that stays |
| `src/backend/earth_explorer/classify_pictures.py` | The analysis that gives pictures their class, and skips those that have one |
| `src/backend/earth_explorer/gather_metrics.py` | The analysis that gathers every value that documents report for one thing, in one new table |
| `src/backend/earth_explorer/summarize.py` | The analysis that writes one new document about many: notes, combining, writing and checking each sentence |
| `src/backend/earth_explorer/picture_agents.py` | The analyses in which every picture gets an agent of its own, with tools: the geographic mapper for maps, and the chart mapper for charts |
| `src/backend/earth_explorer/describe_pictures.py` | The analysis that describes pictures with a model that sees images, after a test that it does |
| `src/backend/earth_explorer/describe_tables.py` | The analysis that describes tables, long ones in parts, and leaves out numbers that the table doesn't print |
| `src/backend/earth_explorer/repair_headings.py` | The analysis that gives headings the level that they have in the contents, with the rules that a tree must follow |
| `src/backend/earth_explorer/contents.py` | The contents of a document, made from its headings each time |
| `src/backend/earth_explorer/archive_editor.py` | Has DocLang write descriptions, classes of pictures and levels of headings into a copy of a DCLX file, and checks that nothing else in it changed |
| `src/backend/earth_explorer/document_edits.py` | Saves them as one new version of the document, never over the work of another, and Accept and Undo of them |
| `src/backend/earth_explorer/analysis_steps.py` | Steps of a job that need the results of others: when they can run, documents that failed or may not be used any more, and writing without them |
| `src/backend/earth_explorer/analysis_outputs.py` | Saves the one table or document that a job makes, once, with its sources and its sentences |
| `src/backend/earth_explorer/extract_rows.py` | The analysis that collects rows with columns that the user chooses, and checks each value against the document |
| `src/backend/earth_explorer/document_windows.py` | The text of a document in windows for a model, and the check of the places that an answer names |
| `src/backend/earth_explorer/printed_units.py` | The unit that is printed after a number or in a header, and whether two units are the same |
| `src/backend/earth_explorer/printed_numbers.py` | What a printed number says, such as 1,234.5 or 1.2 × 10⁻³, and whether it is a limit or a range |
| `src/backend/earth_explorer/analysis_results.py` | What an analysis found and saved, and what the user decides about it: accept, reject, undo |
| `src/backend/earth_explorer/analysis_tables.py` | The rows of the table that a job makes, and the click that makes it for a job that made none |
| `src/backend/earth_explorer/analysis_jobs.py` | The jobs that ask a model about documents: the request and the versions that it means, the scan, the overview, the checks at Start, Resume and Retry, the steps of a document, and the progress |
| `src/backend/earth_explorer/analysis_calls.py` | Their requests to a model: within what was approved, written down before they are sent, asked again when that helps, and the reasons to stop a job |
| `src/backend/earth_explorer/agent_tasks.py` | What an agent can do by itself in the background, which agents can do it, and all that the user approves of it |
| `src/backend/earth_explorer/agent_task_inputs.py` | The version of a saved table that such a task may read, checked before each thing that it does |
| `src/backend/earth_explorer/agent_task_tools.py` | Its tools: the only way out to the approved services, its private tables, and the rows of the result |
| `src/backend/earth_explorer/agent_task_jobs.py` | Its job: the same request once, the checks at Start, Resume and Retry, the turns of the model and its tools within the limits, and the one table |
| `src/backend/earth_explorer/analysis_plan.py` | Whether their requests fit in their models: measured in the scan without sending them, and compared again before Start, Resume and Retry |
| `src/backend/earth_explorer/analysis_progress.py` | How long the rest of such a job takes, from the times of its steps and how many run at once |
| `src/backend/earth_explorer/document_metadata.py` | The title and metadata of documents (authors, year, countries, basins…) that a model or the user gives, never their content, with every change kept |
| `src/backend/earth_explorer/job_names.py` | A name for people for a job: the chat model in use proposes it from the given folder's name and the file names when it runs on this computer (not one of Ollama's cloud models) and the job is not a dry run, or the app says "8 PDFs from update111" |
| `src/backend/earth_explorer/collection_store.py` | Collections: their members, and the description document, written with docling-core |
| `src/backend/earth_explorer/library_add.py` | `/library add` and `/library reconvert`: the kinds of job that scan files, folders and addresses, make the overview, and convert each file |
| `src/backend/earth_explorer/local_pool.py` | The threads for the work of jobs on this computer, whose number can change while they work |
| `src/backend/earth_explorer/model_limits.py` | How much fits in one request to a model: its limits, the estimate of tokens, and what servers counted |
| `src/backend/earth_explorer/model_slots.py` | Whose turn it is at a model server: the chat first, then the jobs, as many as the server takes |
| `src/backend/earth_explorer/speed.py` | `app.yaml`: how many threads and agents the jobs use |
| `src/backend/earth_explorer/pdf_models.py` | Whether Docling's models for PDFs and images are installed, page counts, and the download that `npm run setup -- --pdf` runs |
| `src/backend/earth_explorer/vlm_models.py` | Docling's vision-language models: the presets, the engine that the app chooses (MLX on a Mac with Apple Silicon, else transformers), the exact weights that a job uses, and their download by setup |
| `src/backend/earth_explorer/serve_client.py` | A small client of Docling Serve's asynchronous API: send a file, wait for its task, and get Docling's JSON |
| `src/backend/earth_explorer/workers.py` | Starts the worker process, and ends it when it stops, takes too long or uses too much memory |
| `src/backend/earth_explorer/sessions.py` | Writes the session logs, and keeps their index in the catalogue |
| `src/backend/earth_explorer/job_sessions.py` | The session of each document in an analysis job: every request and answer, in a file named by its UUID |
| `src/backend/earth_explorer/store/__init__.py` | Makes `store` a package |
| `src/backend/earth_explorer/store/database.py` | The catalogue: its connections, its one writer, its migrations and backups |
| `src/backend/earth_explorer/store/pages.py` | Pages of a list, and their cursors |
| `src/backend/earth_explorer/store/sources.py` | Where documents come from: the same, changed and copied content of files (plan of the library, §6.2) |
| `src/backend/earth_explorer/store/__main__.py` | The trash command: `python -m earth_explorer.store trash` and `restore <move_id>` |
| `src/backend/earth_explorer/store/migrations/0001_catalogue.sql` | The tables of assets, tables and documents |
| `src/backend/earth_explorer/store/migrations/0002_sessions.sql` | The index of the session logs |
| `src/backend/earth_explorer/store/migrations/0003_jobs.sql` | Jobs, their items and attempts, and a revision counter for each list |
| `src/backend/earth_explorer/store/migrations/0004_library_add.sql` | Files in the library: sources, the requests and items of `/library add`, and the warnings of conversions |
| `src/backend/earth_explorer/store/migrations/0005_collections.sql` | Collections, their members and their topics |
| `src/backend/earth_explorer/store/migrations/0006_addresses_and_reconvert.sql` | Downloads of addresses in `/library add`, and the jobs of `/library reconvert` |
| `src/backend/earth_explorer/store/migrations/0007_pdf_pages.sql` | The pages of each PDF and image in a job, for the time estimate |
| `src/backend/earth_explorer/store/migrations/0008_docling_serve.sql` | The task of each file on Docling Serve |
| `src/backend/earth_explorer/store/migrations/0009_session_titles.sql` | Empties the index of the sessions, so that the next start makes it again with the new titles |
| `src/backend/earth_explorer/store/migrations/0010_approved_server.sql` | The address of Docling Serve that a job approved with Start |
| `src/backend/earth_explorer/store/migrations/0011_service_sending.sql` | The mark of an upload to Docling Serve whose task id is not saved yet |
| `src/backend/earth_explorer/store/migrations/0012_conversion_records.sql` | How each version was made: the pipeline, the model, its revision and the engine |
| `src/backend/earth_explorer/store/migrations/0013_model_choice.sql` | The model of a `/library add` or `/library reconvert` job: the preset, the engine and the weights that Start approves, the installation and its fallback; and `--again` for reconvert |
| `src/backend/earth_explorer/store/migrations/0014_installed_message.sql` | Takes "… is installed." away from the jobs that said it |
| `src/backend/earth_explorer/store/migrations/0015_job_ids.sql` | A UUID for each job, besides its number, and the triggers that make sure of it |
| `src/backend/earth_explorer/store/migrations/0016_job_names.sql` | A name for people for each job |
| `src/backend/earth_explorer/store/migrations/0017_document_metadata.sql` | The title and metadata of documents, and their changes |
| `src/backend/earth_explorer/store/migrations/0018_analysis_evidence.sql` | Exact places in versions of documents, for what jobs will find |
| `src/backend/earth_explorer/store/migrations/0019_analysis_jobs.sql` | The requests, versions, steps, approved runs and sent requests of the jobs that ask a model about documents |
| `src/backend/earth_explorer/store/migrations/0020_analysis_results.sql` | What these jobs found and where, what they changed, and the decisions of the user |
| `src/backend/earth_explorer/store/migrations/0021_kept_results.sql` | A value that a document already has stays, and the one that a job found is kept next to it |
| `src/backend/earth_explorer/store/migrations/0022_reusable_findings.sql` | Results that stay in the job, and the tables that are saved from them |
| `src/backend/earth_explorer/store/migrations/0023_synthesis.sql` | Steps of a job that need others, documents that it is written without, and what it made, with its sentences and their sources |
| `src/backend/earth_explorer/store/migrations/0024_document_edits.sql` | Versions that were made by changing an earlier one, and what changed |
| `src/backend/earth_explorer/store/migrations/0025_heading_levels.sql` | The levels of headings among these changes |
| `src/backend/earth_explorer/store/migrations/0026_picture_classes.sql` | The classes of pictures among these changes |
| `src/backend/earth_explorer/store/migrations/0027_analysis_plans.sql` | What the overview of an analysis job compared with the limits of its models |
| `src/backend/earth_explorer/store/migrations/0028_agent_tasks.sql` | The tasks that an agent does by itself, and everything that it did |
| `src/backend/earth_explorer/store/migrations/0029_picture_data.sql` | The data of pictures, as a change of a document |
| `src/backend/earth_explorer/store/migrations/0030_annotations.sql` | Annotations, such as materials, as a change of a document |
| `src/backend/earth_explorer/store/migrations/0031_analysis_talks.sql` | The conversations of agents that are steps of a job |
| `src/backend/scripts/process_pdf_docling.py` | Converts a PDF to Docling JSON |

## Main process: `src/frontend/main/`

| File | What it does |
| --- | --- |
| `src/frontend/main/main.js` | Opens the window with its security rules, answers the IPC calls, keeps the open sessions, and quits |
| `src/frontend/main/preload.js` | Gives the window `window.earthExplorer` |
| `src/frontend/main/backend-process.js` | Starts, watches and calls the backend, and finds the data home |
| `src/frontend/main/pending-writes.js` | The session writes still on their way, also of closed windows: the quit waits for them |
| `src/frontend/main/session-log.js` | Sends the entries of a session to the backend, one after the other |
| `src/frontend/main/session-recorder.js` | Turns the steps of an answer into session log entries |
| `src/frontend/main/viewer-protocol.js` | Serves the DocLang viewer at `doclang-viewer://viewer/`, from `vendor/doclang-viewer/` only |

## Window: `src/frontend/renderer/`

| File | What it does |
| --- | --- |
| `src/frontend/renderer/index.html` | The page, its Content-Security-Policy, and the order of the scripts |
| `src/frontend/renderer/styles.css` | All styles |
| `src/frontend/renderer/boot.js` | Loads the app, and shows the diagnostics log and errors at start |
| `src/frontend/renderer/app.js` | The globe, the chat input, the commands and the views |
| `src/frontend/renderer/commands.js` | The list of commands and the input parser, and how the chat shows a command: one line for a command that only opens a view, short paths, and quotes for a dropped path |
| `src/frontend/renderer/navigator.js` | Opens a view for a tool, or keeps it for a button when the user went elsewhere or is editing |
| `src/frontend/renderer/layout.js` | The views, which one is shown, and the chat divider |
| `src/frontend/renderer/screen-context.js` | What is open left of the chat, for each question: one provider for each view, which reports from its panel |
| `src/frontend/renderer/conversation.js` | One session: its chat, answers and memory |
| `src/frontend/renderer/session-menu.js` | The menu to switch between sessions |
| `src/frontend/renderer/session-restore.js` | Rebuilds a session from its log |
| `src/frontend/renderer/results.js` | The results on the globe and the list beside it |
| `src/frontend/renderer/hexagons.js` | Groups many results into hexagons |
| `src/frontend/renderer/map-view.js` | Changes between the globe and the flat map, and keeps the map sharp |
| `src/frontend/renderer/framing.js` | Decides what the camera shows for each place |
| `src/frontend/renderer/chart-view.js` | Draws charts |
| `src/frontend/renderer/table-view.js` | Shows and edits the rows of a table |
| `src/frontend/renderer/list-pager.js` | "Show more" below a list, and "New items · Refresh" when it changed |
| `src/frontend/renderer/detail-view.js` | What the views share, as the Library first did it: the ID in a row, the folded Details of a detail, the bar of a detail with ←, rows with a picture, a title, one line and a ⋯ menu, the menu, the pictures of first pages, and the way back (← , Escape, ⌘[ or Alt+←, the back button of a mouse) |
| `src/frontend/renderer/panels/model-panel.js` | The Models view: a heading for each server, and one row for each model, as in the Library |
| `src/frontend/renderer/panels/agent-panel.js` | The Agents view: who answers in this session, and the form of each agent |
| `src/frontend/renderer/panels/settings-panel.js` | The Settings view: threads and agents, and what the jobs do now |
| `src/frontend/renderer/panels/service-panel.js` | The Services and Tools views: one row for each with its switch, as in the Library, and a page for each |
| `src/frontend/renderer/panels/asset-panel.js` | The Assets view: one row for each table with a ⋯ menu, as in the Library, and the page of a table with its Details |
| `src/frontend/renderer/panels/analysis-form.js` | The form in Jobs that prepares an analysis, shown when this version has one |
| `src/frontend/renderer/panels/task-form.js` | The form in Jobs for a comparison of regions, and which agents can do it |
| `src/frontend/renderer/panels/analysis-results.js` | The results of an analysis in Jobs: values before and after, their places in the document, Accept, Reject and Undo |
| `src/frontend/renderer/panels/job-session.js` | The session of a document of a job: the requests, the answers and what became of them; and the list of them under a job in the chat |
| `src/frontend/renderer/job-card.js` | A job in the chat: its overview with Start and Cancel, its progress, and its end |
| `src/frontend/renderer/panels/job-panel.js` | The Jobs view: the list, one job with its progress in pages or files and its files as rows of the Library, and Start, Stop, Resume and Retry |
| `src/frontend/renderer/panels/collection-panel.js` | The Collections view, and the collections and **Add to collection…** of each card |
| `src/frontend/renderer/panels/library-panel.js` | The Library view: one row for each document with the picture of its first page and a ⋯ menu, the filter, and the DocLang viewer |
| `src/frontend/renderer/panels/session-panel.js` | The Sessions view: one row for each session with a ⋯ menu, as in the Library, and the timeline of one |
| `src/frontend/renderer/viewer/doclang-viewer-config.js` | The settings of the DocLang viewer. Setup copies it over the viewer's own `config.js` |

## Scripts: `src/scripts/`

| File | What it does |
| --- | --- |
| `src/scripts/setup.sh` | `npm run setup`: installs everything from the lockfiles; with `-- --pdf` also Docling's models for PDFs and images |
| `src/scripts/check-analysis.py` | By hand: a whole analysis job with a model server of yours and made-up documents, with Stop, Resume, a failed step and Retry, compared with what its overview and its progress said |
| `src/scripts/check-extraction.py` | By hand: 27 made-up papers read by a model server of yours, compared with their known metadata and references |
| `src/scripts/check-collecting.py` | By hand: 27 made-up papers classified and collected into a table by a model server of yours, compared with what they say |
| `src/scripts/check-synthesis.py` | By hand: every value of a model gathered from 27 made-up papers, and a summary of them, with separate models to read and write, compared with what they say |
| `src/scripts/check-token-estimate.py` | By hand: compares the estimate of tokens with what a model of yours counts |
| `src/scripts/check-headings.py` | By hand: the headings of two made-up documents ordered by a model server of yours, compared with their right levels |
| `src/scripts/check-descriptions.py` | By hand: the pictures and tables of a made-up report described by a model server of yours, compared with what they show |
| `src/scripts/check-classes.py` | By hand: the classes of made-up pictures and the types of made-up documents by a model server of yours, compared with what they are, and one document with one agent and with eight |
| `src/scripts/check-doclang.py` | By hand: compares how two versions of the app or of its packages read every document of a library |
| `src/scripts/check-agents.py` | By hand: 50 agents on 4 threads with a model server of yours and made-up questions, fewer agents while they run, Stop and Resume |
| `src/scripts/check-agent-profiles.py` | By hand: asks General, Documents and Maps the same questions about made-up data with a model of yours, and counts requests, tokens and results |
| `src/scripts/fetch-doclang-viewer.sh` | Fetches the DocLang viewer at a fixed commit into `vendor/` |
| `src/scripts/move-legacy-data.sh` | Moves data from before 25 December 2026 aside (see [data.md](data.md)) |

`launch.sh` at the top starts the app with the Node.js and uv in `.tools/` if they are there. If another Earth Explorer uses the same data, it asks if it should close it.
