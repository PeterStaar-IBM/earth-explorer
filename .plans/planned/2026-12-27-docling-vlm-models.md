# Choose Docling's model for PDFs and images

27 December 2026 · Plan, version 2 · **Planned**

Version 2 adds what was asked on 27 December 2026: the app finds out whether it can use MLX on a Mac and installs `mlx-vlm` itself (§3.3), and each converted version records how it was made (§3.6).

**Goal:** `/library add` and `/library reconvert` can convert PDFs and images with a vision-language model (VLM) of Docling, such as `granite_docling_v2_2b`, instead of the standard pipeline. This works as `docling convert --vlm-model granite_docling_v2_2b` does. It works in the app and on Docling Serve.

**Summary**

- A new option, `--model <preset>`, takes the name of a Docling VLM preset. Without it, nothing changes: PDFs and images go through the standard pipeline (layout, TableFormer and OCR).
- In the app, only **local presets** are accepted, and only when their weights are **already downloaded**. Presets that need an API or vLLM are refused, with the reason.
- `npm run setup -- --vlm <preset>` downloads a model's weights. The worker stays offline.
- On a Mac with Apple Silicon, the app **uses MLX by itself** when the preset has an MLX export. It installs `mlx-vlm` when it is missing or too old, after your Start, and says so in the overview. Docling's own automatic choice would fall back to transformers without a word.
- On Docling Serve, the file is sent with the VLM pipeline and the preset.
- The overview names the model, and its time estimate uses a rate for that model.
- **Each converted version records how it was made**: the pipeline, the model with its repository and revision, and the engine (MLX, transformers, or Docling Serve). Documents converted before this plan are filled in as the standard pipeline or the simple pipeline.

---

## 1. Where we are

- `converter.converter_for()` builds `PdfPipelineOptions` with `do_ocr` and `do_table_structure`, so Docling runs `StandardPdfPipeline`. The models are read from `~/.cache/docling/models` (`pdf_models.models_dir()`), without a network.
- `serve_client.OPTIONS` sends the standard pipeline's options to `/v1/convert/file/async`.
- The installed Docling (2.159.1) lists 30 VLM presets (`VlmConvertOptions.list_preset_ids()`). The CLI's default is `granite_docling_v2_500m`. The presets use different engines:
  - `AutoInlineVlmEngineOptions` (MLX on Apple Silicon when `mlx_vlm` is installed, else transformers): `granite_docling`, `granite_docling_v2_500m`, `granite_docling_v2_2b`, `smoldocling`, `glm_ocr` and others.
  - `VllmVlmEngineOptions`: for example `dots_ocr`.
  - `ApiVlmEngineOptions`: for example `deepseek_ocr` (an Ollama model).
- On the computer this was written on, `transformers` and `torch` are installed and `mlx_vlm` is not. The weights of `granite-docling-v2-2b` and `granite-docling-v2-500m` are in the Hugging Face cache.
- `conversions` records the route (`converter`), the Docling versions and the Serve address, but **not the pipeline or the model**. Nothing in the catalogue says how a PDF was converted.
- Docling's `AutoInlineVlmEngineOptions` picks MLX on a Mac with Apple Silicon only if `mlx_vlm` can be imported, its version is high enough for the preset (for example 0.8.1 for `granite_docling_v2_2b`), and the preset has an MLX export. Otherwise it **falls back to transformers**, with only a log line.
- Limits that a VLM would hit:
  - The worker is ended above 6 GB of memory (`workers.MEMORY_LIMIT`).
  - A PDF gets 10 minutes (`library_add.TIME_LIMITS`).
  - The overview estimates 0.5 s for each page (`pdf_models.SECONDS_PER_PAGE`).

## 2. Decisions

Made on 27 December 2026:

| # | Question | Decision |
| --- | --- | --- |
| 1 | Which models are accepted? | **Local presets** of Docling whose weights are downloaded. API and vLLM presets are refused with a reason. |
| 2 | Docling Serve too? | **Yes**: the app and Docling Serve. |
| 3 | How are models downloaded? | With a **setup flag**, `npm run setup -- --vlm <preset>`. The worker never downloads. |
| 4 | Plan or code first? | **Plan first** (this file). |
| 5 | MLX on a Mac | The app **finds out by itself** whether it can use MLX, and **installs `mlx-vlm`** when it is missing or too old. |
| 6 | Records | **Each version records the pipeline and the model** it was converted with. |

Decisions that did not need a question (change them in the review if needed):

- **The option is `--model`**, not `--vlm-model`: shorter, and in the app the standard pipeline is the absence of a model choice. The CLI's names are accepted as values, with `-` or `_` (`granite-docling-v2-2b` is `granite_docling_v2_2b`).
- **The model is chosen for a whole job**, and is saved in the job's options. It is shown in the overview, and Start approves it, as it approves the server.
- **Only PDFs and images use the model.** Other formats in the same job convert as before.
- **`--model` without a converter for it is refused in the overview**, never silently converted with the standard pipeline. An example: the model is not downloaded, and `--via app` was given or Docling Serve is off.
- **Routing stays as it is:** the app first, then Docling Serve. When the model is not downloaded in the app, PDFs go to Docling Serve if it is on, and the overview says so.
- **The app chooses the engine itself**, with the rules of §3.3, and gives Docling explicit engine options (`MlxVlmEngineOptions` or `TransformersVlmEngineOptions`), never `AutoInlineVlmEngineOptions`. So the engine that ran is known, and it is recorded.
- **`mlx-vlm` is installed after Start**, never during the scan. Start is your approval, as for sending files to Docling Serve. If the installation fails, the job uses transformers, and the job and each version say so.
- **Doclang tasks** (`--doclang-tasks`) and `--vlm-max-new-tokens` are left out for now.

## 3. Design

### 3.1 The presets (new module `vlm_models.py`)

- `presets()`: the presets that the app accepts. Each has a name, its engine, its Hugging Face repository (the MLX one when that engine is used), and whether its weights are downloaded. It is read from `VlmConvertOptions`, so a new Docling brings new presets without a code change.
- `missing(preset)`: why a preset can't run in the app now, or None. This is like `pdf_models.missing()`. The reasons are: an unknown name (with the closest names), an API or vLLM engine, packages missing, or weights not downloaded (with the setup command). A missing `mlx-vlm` is not a reason: see §3.3.
- `engine_for(preset)`: the engine to use, `mlx` or `transformers`, and what MLX still needs (§3.3).
- Downloaded means a snapshot in the Hugging Face cache, found with `huggingface_hub.try_to_load_from_cache` or `scan_cache_dir`, without a network.
- `SECONDS_PER_PAGE` for each engine and model size, measured in step 2 on Apple Silicon, for the overview.
- `main()`, for setup: it downloads one preset with `snapshot_download`, and prints its size.

### 3.2 The worker (`converter.py`, `workers.py`)

- A request may have `"model": <preset>`. `converter_for(name, model)` is cached for each pair. With a model, it builds `VlmPipelineOptions` with `VlmConvertOptions.from_preset(model)`, page images at the app's scale, and `PdfFormatOption(pipeline_cls=VlmPipeline)` for PDFs and images.
- The answer adds `"pipeline": "standard" | "vlm"` and `"model": <preset> | null`, next to `docling` and `docling_core`.
- Memory: the limit becomes per request. It stays 6 GB for the standard pipeline. With a model, it is the model's size plus a margin, at most a set share of the computer's memory. The worker is ended after a VLM file when the next file uses no model or another model, so that two models are never loaded at once.
- Time: a PDF's limit with a model scales with its pages (the per-page rate times a margin, at least 10 minutes).
- `HF_HUB_OFFLINE` stays on. `HF_HOME` is already passed to the worker.

### 3.3 MLX on a Mac (`vlm_models.py`, `setup.sh`, the job)

**Can MLX be used?** `engine_for(preset)` answers, without importing Docling's engines. MLX is used when all of these are true:

- the computer runs macOS on Apple Silicon (`platform.system() == "Darwin"` and `platform.machine() == "arm64"`), and PyTorch sees MPS;
- the preset has an MLX export (`model_spec.has_explicit_engine_export(VlmEngineType.MLX)`);
- the MLX weights are downloaded (the MLX repository when the preset has one, such as `granite-docling-258M-mlx`, else the preset's own repository).

Otherwise transformers is used.

**What if `mlx-vlm` is missing or too old?** The version that the preset needs is in its MLX override (`min_engine_version`). When `mlx_vlm` is missing, or older than that version:

- **Setup** (`npm run setup -- --vlm <preset>`) installs it on Apple Silicon without asking: the group `vlm-mlx` from the lock file, into the backend's `.venv`. Setup also downloads the MLX weights.
- **In the app**, the overview adds a line, for example `mlx-vlm 0.8.4 is installed first, for MLX on this Mac (about 40 MB)`. After Start, the job installs it first, as its first step. This runs the same command as setup, `uv sync --group vlm-mlx --inexact`, from the lock file so that the version is known. The worker is then started again so that it imports the new package.
- **If the installation fails** (no network, `uv` too old: this computer has 0.7.20 and the project needs 0.13.13 or later), the job goes on with transformers. The job's message says why, and each version records `transformers`.
- **If the MLX weights are missing** but the transformers weights are there, the job uses transformers, and the overview says so with the setup command that downloads the MLX weights. The job does not download weights by itself (decision 3).

`/services` shows, on a Mac, `MLX: ready (mlx-vlm 0.8.4)`, `MLX: not installed — installed by the first job with --model` or `MLX: not used on this computer`.

**To check in step 1:**

- that `uv sync --inexact` with one group leaves the other packages as they are;
- which `uv` the app can rely on (the `uv` of `PATH`, or one that setup puts next to the project);
- whether MPS must be checked in the worker (PyTorch) or can be checked from the platform alone.

### 3.4 Docling Serve (`serve_client.py`)

- With a model, `submit` adds `pipeline=vlm` and `vlm_pipeline_preset=<preset>` to the form.
- **To check in step 4:**
  - which field names the Serve versions in use accept (`vlm_pipeline_preset` in recent versions);
  - what Serve answers for a preset that it does not allow (its admin can limit them);
  - whether `/version` or another endpoint lists the presets.

  If presets can be listed, the scan checks the model against them. If not, a refused preset fails the item with Serve's reason (`docling_serve`), and the job goes on.

### 3.5 Jobs and overview

- Migration `0012_model.sql` adds `library_add_options.model TEXT` and `library_reconvert_options.model TEXT`, and the columns of §3.6.
- `read_request` checks `model` (a string of at most 100 characters). The scan resolves it with `vlm_models`, and `route_for` gets the model. A PDF or an image with a model goes to `app_models` only if `vlm_models.missing(model)` is None. Otherwise it goes to `service`, or is skipped with the reason.
- The overview line becomes, for example, `· 17 PDF: in the app with granite_docling_v2_2b`. The pages line uses the model's rate.
- The overview line names the engine when it is known, for example `· 17 PDF: in the app with granite_docling_v2_2b (MLX)`.
- `run` passes the model and the engine to the worker or to Serve.
- **Same content, another model:** a file whose content is already in the library is linked, as now. To convert it with a model, use `/library reconvert <id> --model <preset>`, or `/library add --again --model <preset>`. Both make a new version.

### 3.6 How a version was made (records)

Each conversion records **what made it**, in `conversions` (migration `0012_model.sql`):

| Column | Values | From |
| --- | --- | --- |
| `pipeline` | `standard`, `vlm`, `simple` (Word, HTML and other text formats), `import` (a DCLX that was kept) | the worker's answer; for Serve, the options sent |
| `model` | the preset, such as `granite_docling_v2_2b`; empty for the other pipelines | the request |
| `model_repo` | the Hugging Face repository that was loaded, such as `ibm-granite/granite-docling-v2-2b` or the MLX one | the worker, from the preset and the engine |
| `model_revision` | the commit of the weights in the cache (the snapshot's folder name), not `main` | the worker, from the cache |
| `engine` | `mlx`, `transformers`, or empty when Docling Serve converted it | the worker |
| `engine_version` | the version of `mlx-vlm` or `transformers` | the worker |

For the standard pipeline, `model_repo` and `model_revision` name the layout model (`docling-layout-heron`), so a change of Docling's own models is visible too.

- **Old rows:** the migration fills `pipeline` from what is known. `converter` `app_models` or `service` with the format `pdf` or `image` becomes `standard`, the other formats `simple`, and `import` stays `import`. Their other columns stay empty, because they were not recorded.
- **In the document:** where docling-core allows it, the same facts also go into the DCLX's `source-metadata.xml`, so that they travel with the file. If docling-core has no place for them, they stay in the catalogue only. This is checked in step 3.
- **Shown:**
  - the document's details list, for each version, `Converted with granite_docling_v2_2b (VLM, MLX), Docling 2.159.1`, or `Standard pipeline (layout and tables, OCR)`;
  - `/library` can filter on it (`--model`, `--pipeline`), so that you can find what to reconvert;
  - the model tools that read a document's versions get the same fields.
- **Reconvert:** `/library reconvert <id> --model <preset>` compares with these records. When the version was already made with the same pipeline, model and revision, the overview says so (`already converted with this model`), and it converts again only with `--again`.

### 3.5 Commands and setup

- `src/frontend/renderer/commands.js`: `--model <preset>` for `library add` and `library reconvert`, in the help and the errors. The completion lists the presets that the backend says are ready.
- `/services`: the "Docling in the app with models" line also lists the downloaded VLM presets.
- `src/scripts/setup.sh`: `--vlm <preset>` installs the group `vlm`, and on Apple Silicon the group `vlm-mlx` (§3.3). It then runs `python -m earth_explorer.vlm_models <preset>`, which downloads the weights for the engine that will be used. `--vlm` with no name downloads `granite_docling_v2_500m`.
- `pyproject.toml`: the groups `vlm` (`transformers`, `accelerate`) and `vlm-mlx` (`mlx-vlm`, with a marker for macOS on arm64), both in the lock file.

## 4. Steps

1. **Presets, engines and setup.** Add `vlm_models.py` with `presets`, `missing`, `engine_for` and `main`, the groups `vlm` and `vlm-mlx`, and `setup.sh --vlm`. Check the questions of §3.3. Tests: the listing, the reasons of `missing` with a fake cache, API and vLLM presets refused, and `engine_for` on a Mac and elsewhere (with the platform, the `mlx_vlm` version and the cache faked).
2. **The worker.** Add `model` and `engine` in the request, and the records of §3.6 in the answer (also `pipeline` for the standard and simple pipelines). Add `converter_for(name, model, engine)` with explicit engine options, the memory and time limits for each request, and ending the worker when the model changes. Measure the seconds per page of `granite_docling_v2_500m` and `granite_docling_v2_2b` on the PDFs of `CnC-Reservoirs/expansn101`, with MLX and with transformers. Tests: a fake worker for the limits, and a real conversion with `smoldocling` (the smallest), skipped when it is not downloaded.
3. **Records.** Add the migration with the columns of §3.6 and the filling of old rows. `publish_source` writes them for every conversion, also without `--model`, and they go into `source-metadata.xml` if docling-core allows it. Tests: the migration on a catalogue with old rows, and the records of a standard, a simple and a kept conversion.
4. **Jobs, overview and MLX installation.** Add `--model` in `read_request`, the scan and `route_for`, the overview lines (model, engine, MLX installation, estimate), the installation of `mlx-vlm` as the job's first step with its fallback, and `run`, for add and reconvert. Tests: routing with and without the model downloaded, `--via app` refused, the overview lines, an installation that succeeds and one that fails (with a fake `uv`), and the recorded model and engine.
5. **Docling Serve.** Send the VLM form fields and check the questions of §3.4 against a running Serve. Tests: the form fields with a fake server, and a refused preset.
6. **Commands and display.** Add `--model` in `commands.js`, the completion, the MLX line in `/services`, the records in the document's details, and `--model`/`--pipeline` in `/library`. Tests: the command parser.
7. **In the app.** On this Mac, without `mlx-vlm`, convert `expansn101` with `--model granite_docling_v2_2b`: the job installs `mlx-vlm` and uses MLX. Do the same on Docling Serve. Reconvert one document with another model, and check the versions and their records.

## 5. Open questions for the review

- Should a **default model** be settable in `/services`, so that `--model` is not needed each time? It is not in this plan, because a silent default makes conversions harder to compare.
- Should `/library add` of a file that is in the library **with another model** convert it again, instead of linking? This plan says no: use `--again` or `reconvert`.
- Should the **API presets** (Ollama, such as `deepseek_ocr`) be allowed later? They would send page images to a server, which needs the same approval as Docling Serve.

## 6. Follow-up review · 27 December 2026

### Resolve before implementation

1. **Test `--vlm` on a clean install.** The PDF backend is in the optional `pdf` group. `converter.convert_file()` also calls `pdf_models.missing()` for every PDF and image, which requires standard weights. Install the VLM runtime and format dependencies, check only the selected pipeline, and use `ImageDocumentBackend` for images as Docling's CLI does. Test an offline PDF and image without `--pdf`, then repeat after plain setup to catch removed groups.
2. **Make MLX fallback conditional.** Setup can download only MLX weights. If installation fails, use transformers only when its packages and complete weights are ready. Otherwise stop affected items with setup instructions. Never switch to Serve after Start. Run one locked install per job before local VLM work, coordinate access to the shared environment, restart the worker and verify the import. Test failure with and without fallback weights.
3. **Keep the approved choice stable.** A snapshot directory can be incomplete and `main` can move. Resolve and validate the engine, repository and exact revision for each available choice at scan time. Persist them for Start, resume and retry. Load that snapshot offline or report what changed. Record what actually loaded. Leave unknown revisions empty, including for standard layout weights. Test incomplete caches and a changed revision after scan.
4. **Verify Serve support.** A server could accept the upload while ignoring an unfamiliar field. Check the VLM and preset contract before sending. If support cannot be established, refuse the route. Distinguish requested settings from confirmed results and leave unreported facts unknown. Test ignored fields, rejected presets and resuming an existing task without resubmission.

### Complete the job and catalogue design

5. **Define when reconversion skips.** Preserve existing behavior without `--model`. For explicit models, compare the selected original's hash and a successful conversion's pipeline, preset, repository and known revision. A partial result or two unknown revisions should not suppress a retry. Define whether engine changes count. Add `--again` to the reconvert parser, help, backend and persisted options. Specify whether library filters match current or historical versions.
6. **Separate linking from conversion.** `LibraryAdd.examine()` checks the route before hashing, so missing weights can prevent linking known content. Decide links before requiring a converter and recheck at publication. Only selected PDF and image conversions should trigger installation or receive VLM options. Test a mixed job, a link-only job and `--again`.
7. **Cover both execution paths.** Apply page-based timeouts to the worker and Serve polling, with a bounded fallback for unknown page counts. Key worker reuse by engine and snapshot, and release cached models in both directions, including standard to VLM. Test PDF to image with the same preset for duplicate model loads.
8. **Use the shared catalogue writer.** Both publication paths reach `assets.write_document_facts()`. Update it and the version readers. Backfill by joining `document_versions` on asset ID and version number. Leave ambiguous historical pipelines unknown. Test add, reconvert, import and migration through the displayed version details.

### Recommendations on §5

Keep model choice explicit, keep linking known content by default, and defer API presets until the overview can identify and obtain approval for the destination receiving page images.

Renumber the second §3.5 to §3.7 and point §3.4's Serve checks to step 5.
