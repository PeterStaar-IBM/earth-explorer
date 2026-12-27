# Choose Docling's model for PDFs and images

27 December 2026 · Plan, version 3 · **Planned**

- **Version 2** added what was asked on 27 December 2026: the app finds out whether it can use MLX on a Mac and installs `mlx-vlm` itself, and each converted version records how it was made.
- **Version 3** takes in Astra's review of version 2 (§7). It also uses two facts found since:
  - The lock now has `transformers` 5.27.1 (commit `0506d79`), so the transformers engine can run the Granite Docling v2 models too.
  - Docling's extra `models-vlm-inline` already brings `mlx-vlm` on a Mac with Apple Silicon. So one dependency group is enough for both engines.

**Goal:** `/library add` and `/library reconvert` can convert PDFs and images with a vision-language model (VLM) of Docling, such as `granite_docling_v2_2b`, instead of the standard pipeline. This works as `docling convert --vlm-model granite_docling_v2_2b` does. It works in the app and on Docling Serve.

**Summary**

- **The option.** `--model <preset>` takes the name of a Docling VLM preset. Without it, nothing changes: PDFs and images go through the standard pipeline (layout, TableFormer and OCR).
- **Which presets.** In the app, only **local presets** are accepted, and only when an engine for them is ready. Presets that need an API or vLLM are refused, with the reason.
- **The engine.** The app **chooses it itself**, and is never left to Docling's silent fallback:
  - on a Mac with Apple Silicon, MLX when the preset has an MLX export;
  - else transformers.
- **Installation.** The packages come from one dependency group, `vlm`, which has `mlx-vlm` on a Mac.
  - `npm run setup -- --vlm <preset>` installs the group and downloads the weights.
  - When the packages are missing, a job installs the group itself after your Start, and says so in its overview.
  - The worker never downloads weights.
- **A stable choice.** The model that the overview shows is the one that runs: its engine, repository and exact revision are fixed at the scan.
- **On Docling Serve,** the file is sent with the VLM pipeline and the preset, but only to a server that is known to accept them.
- **Each converted version records how it was made:** the pipeline, the model with its repository and revision, and the engine. It records what the worker saw, and what was only requested from Docling Serve.
- **Linking known content needs no converter** (a fix for a present bug): a file whose content is in the library is linked even when no model is ready.

---

## 1. Where we are

- **The pipeline.** `converter.converter_for()` builds `PdfPipelineOptions` with `do_ocr` and `do_table_structure`, so Docling runs `StandardPdfPipeline`. The models are read from `~/.cache/docling/models` (`pdf_models.models_dir()`), without a network. `convert_file()` calls `pdf_models.missing()` for every PDF and image, so a PDF needs the standard weights even when it would use a VLM.
- **Docling Serve.** `serve_client.OPTIONS` sends the standard pipeline's options to `/v1/convert/file/async`, without naming a pipeline. The server's default decides it.
- **Docling.** The app uses 2.159.2 at `26f8f4a4` of `fix/flat-document-structure` (docling#6042), and docling-core at `f9cd3a14` (docling-core#1184).
  - It lists 30 VLM presets (`VlmConvertOptions.list_preset_ids()`). The CLI's default is `granite_docling_v2_500m`.
  - Engines of the presets:
    - **Auto inline** (`AutoInlineVlmEngineOptions`): most presets, such as `granite_docling`, `granite_docling_v2_500m`, `granite_docling_v2_2b`, `smoldocling` and `glm_ocr`.
    - **MLX only:** `gemma_12b`, `gemma_27b`, `unlimited_ocr2_mlx`.
    - **Transformers only:** `got_ocr`.
    - **vLLM:** `dots_ocr`, `dots_mocr`.
    - **API:** `deepseek_ocr`, `unlimited_ocr`, `unlimited_ocr2`.
  - Some presets need a minimum engine version. For example, `granite_docling_v2_*` need transformers 5.23 or mlx-vlm 0.8.1.
- **Docling's automatic engine choice.** `AutoInlineVlmEngineOptions` picks MLX only if `mlx_vlm` imports, is recent enough, and the preset has an MLX export. Otherwise it **falls back to transformers** with only a log line.
- **Packages.** Docling's extra `models-vlm-inline` has `transformers`, `accelerate`, `peft`, `timm`, `einops`, `open-clip-torch` and `qwen-vl-utils`, and on macOS arm64 `mlx-vlm>=0.7,<1`.
  - Tried in a copy of the lock: it resolves to `mlx-vlm` 0.8.6 and `mlx` 0.33.0, and keeps `transformers` 5.27.1 and `torch` 2.10.0.
  - It also brings `opencv-python` next to the `opencv-python-headless` of the `pdf` group. Both install the module `cv2`, and that must be checked (step 3).
- **This Mac.** `transformers` 5.27.1 and `torch` are installed; `mlx_vlm` is not. The weights of `granite-docling-v2-2b` and `granite-docling-v2-500m` are in the Hugging Face cache. `granite_docling_v2_500m` converted a page of a PDF with transformers, offline, in 42 s with the loading of the model.
- **Records.** `conversions` records the route (`converter`), the Docling versions and the Serve address, but **not the pipeline or the model**. `assets.write_document_facts()` writes them for every way of saving: add, reconvert and import.
- **The scan.** `LibraryAdd.examine()` asks for a converter **before** it hashes a file. A PDF without a converter is skipped as `no_converter`, even when its content is already in the library and would only be linked.
- **Limits that a VLM would hit:**
  - The worker is ended above 6 GB of memory (`workers.MEMORY_LIMIT`).
  - A PDF gets 10 minutes, in the worker and on Docling Serve (`library_add.TIME_LIMITS`).
  - The overview estimates 0.5 s for each page (`pdf_models.SECONDS_PER_PAGE`).

## 2. Decisions

Made on 27 December 2026:

| # | Question | Decision |
| --- | --- | --- |
| 1 | Which models are accepted? | **Local presets** of Docling with an engine that is ready. API and vLLM presets are refused with a reason. |
| 2 | Docling Serve too? | **Yes**: the app and Docling Serve. |
| 3 | How are models downloaded? | With a **setup flag**, `npm run setup -- --vlm <preset>`. The worker never downloads. |
| 4 | Plan or code first? | **Plan first** (this file). |
| 5 | MLX on a Mac | The app **finds out by itself** whether it can use MLX, and **installs `mlx-vlm`** when it is missing or too old. |
| 6 | Records | **Each version records the pipeline and the model** it was converted with. |
| 7 | `transformers` below 5? | **No.** The cap came only from `gliner2`, which was removed with the NER scripts. Docling's requirements decide. |

Decisions that did not need a question (change them in the review if needed):

- **The option is `--model`**, not `--vlm-model`: shorter, and in the app the standard pipeline is the absence of a model choice. The CLI's names are accepted as values, with `-` or `_` (`granite-docling-v2-2b` is `granite_docling_v2_2b`).
- **The model is chosen for a whole job.** It is saved in the job's options with its engine, repository and revision (§3.5). It is shown in the overview, and Start approves it, as it approves the server.
- **Only PDFs and images that are converted use the model.** Other formats in the same job convert as before. Links and unchanged files need no converter (§3.5).
- **`--model` without a converter for it is refused in the overview**, never silently converted with the standard pipeline.
- **Routing at the scan:** the app first, then Docling Serve, as now. **After Start, the route never changes**: a job never sends a file to Docling Serve that the overview put in the app.
- **The app chooses the engine itself** (§3.2) and gives Docling explicit engine options (`MlxVlmEngineOptions` or `TransformersVlmEngineOptions`), never `AutoInlineVlmEngineOptions`. So the engine that ran is known, and it is recorded.
- **A different engine is a different conversion.** MLX and transformers can give different output, so a reconvert that only changes the engine is not skipped (§3.7).
- **Old conversions on Docling Serve have an unknown pipeline.** The app never sent one, so the server's default decided it (§3.6).
- **Kept out for now:**
  - a default model in `/services`: the choice stays explicit, so that conversions can be compared;
  - API presets, until the overview can name and approve the server that would receive the page images;
  - doclang tasks (`--doclang-tasks`) and `--vlm-max-new-tokens`.

## 3. Design

### 3.1 The presets (new module `vlm_models.py`)

- **`presets()`:** the presets that the app accepts, with their name, their engines, and their repositories. Each engine can have its own repository, such as `granite-docling-258M-mlx`. The list is read from `VlmConvertOptions`, so a new Docling brings new presets without a code change.
- **`choose(preset)`:** the choice that a job saves, or why there is none. A choice has:
  - the preset, the engine and the repository;
  - the **exact revision**: the commit of the snapshot in the Hugging Face cache, read from the cache's `refs/`, never `main`;
  - **complete weights**: the snapshot has `config.json` and every file that its `*.safetensors.index.json` lists, or its single `*.safetensors`, and no `.incomplete` file in the repository's `blobs/`.
  
  The reasons why there is no choice are:
  - an unknown name (with the closest names);
  - an API or vLLM engine;
  - no engine whose packages and weights are ready (with the setup command).
  
  Missing packages that a job can install are not a reason: see §3.2.
- **The cache** is read without a network, with `huggingface_hub`'s cache functions and the files themselves.
- **`SECONDS_PER_PAGE`** for each engine and model size, measured in step 4, for the overview and the time limits.
- **`main()`, for setup:** it downloads one preset for the engine that will be used (`snapshot_download`), and prints the size and the revision.

### 3.2 Packages, engine and installation

**The group.** `vlm` in `pyproject.toml`:

```toml
vlm = [
  "docling-slim[format-pdf,models-vlm-inline]==2.159.2",
  "opencv-python-headless",
]

[tool.uv]
override-dependencies = ["opencv-python; sys_platform == 'never'"]
```

It does not need the `pdf` group or the standard weights. On macOS arm64 it brings `mlx-vlm` (0.8.6 in the lock).

**The engine.** `engine_for(preset)` answers, without importing Docling's engines.

- **MLX** is used when all of these are true:
  - the computer runs macOS on arm64;
  - the preset has an MLX export (`model_spec.has_explicit_engine_export(VlmEngineType.MLX)`), or only an MLX engine;
  - the installed `mlx-vlm` is at least the preset's `min_engine_version`, or it can be installed (below);
  - the MLX weights are complete.
- **Transformers** is used otherwise, when the installed `transformers` is at least the preset's `min_engine_version`, and the weights are complete.
- **Neither:** there is no choice, with the reason and the setup command.

**Installation by a job.** When the job's choice is MLX, and `mlx-vlm` is missing or too old:

1. The overview says so, for example: `mlx-vlm 0.8.6 is installed first, for MLX on this Mac`.
2. After Start, before its first local VLM conversion, the job installs once with `uv sync --project src/backend --locked --inexact --group vlm`. This uses the lock, so the version is known, and `--inexact` keeps the packages of the other groups.
3. It installs while **no conversion runs**: it takes the worker's lock, which add and reconvert share, and ends the worker.
4. Then it starts the worker again, and checks there that `mlx_vlm` imports with the needed version.

If the installation fails (no network, `uv` missing or too old):

- **Transformers is ready** for that preset (packages, version and complete weights): the job uses it. The job's message says why, and each version records `transformers`.
- **It is not:** the items that need the model stop with the reason and the setup command (`needs_review`). The other items go on. The job never switches them to Docling Serve.

**Setup.** `npm run setup -- --vlm <preset>`:

- installs the group `vlm`;
- downloads the weights for the engine that will be used;
- keeps the group in a later plain `npm run setup`, as it keeps `pdf`. It does so when `mlx_vlm` or `peft` is installed.

`--vlm` with no name downloads `granite_docling_v2_500m`.

**`/services`** shows, on a Mac:

- `MLX: ready (mlx-vlm 0.8.6)`;
- `MLX: not installed — installed by the first job with --model`;
- `MLX: not used on this computer`.

**Checked in step 3:**

- **`uv sync --inexact`** with the group `vlm` removes nothing from the app's environment. Without `--inexact`, it would remove 7 packages of the group `pdf`.
- **MPS:** the platform is enough (macOS on arm64). Every Apple Silicon Mac has the GPU that MLX uses.
- **OpenCV:** `mlx-vlm` asks for `opencv-python`, and the groups `pdf` and `vlm` have `opencv-python-headless`. Both install the module `cv2`, so one would overwrite the other.
  - The lock leaves `opencv-python` out (`override-dependencies`), and the group `vlm` asks for `opencv-python-headless` directly.
  - It does not go through `docling-ibm-models`, because setup tells the group `pdf` by `docling_ibm_models`.
- **A clean install of the group `vlm` alone,** without `pdf`, with an empty `DOCLING_CACHE_DIR` and offline: `granite_docling_v2_500m` with MLX converted a page of a PDF, and then an image, with the model loaded once (6 s and 4 s, with the model loaded and warm).
- **Side effects of the lock:**
  - `filelock` 3.23 → 4.7 and `fsspec` 2026.2 → 2026.9 for the group `pdf`. The tests and a standard conversion pass with them.
  - With the group `vlm`, macOS warns that `libavdevice` is in both `cv2` and `av` (PyAV, which `mlx-vlm` brings), which can cause rare crashes. The conversions were not affected; step 4 watches for it.
  - Docling's `VlmConvertModel.__del__` raises an exception at the end of the process. It is harmless, because the worker never ends during a conversion.

**Checked in step 5: which `uv`.** The app starts the backend with `uv run`, which gives the backend the path of that `uv` in `UV`. The job uses it, and only without it the `uv` of `PATH`. On this Mac they differ: `UV` is `~/.langflow/uv/uv`, which is not the first `uv` on `PATH`.

### 3.3 The worker (`converter.py`, `workers.py`)

- **The request.** It may have `"model": {"preset", "engine", "repo", "revision"}`, the job's choice.
- **The converter.** With a model, the worker builds `VlmPipelineOptions` with `VlmConvertOptions.from_preset(preset)`, the explicit engine options, the repository and the revision, and page images at the app's scale.
  - **One `DocumentConverter`** has both `InputFormat.PDF` (`PdfFormatOption(pipeline_cls=VlmPipeline)`) and `InputFormat.IMAGE` (with `ImageDocumentBackend`, as Docling's CLI does). They share the same options, so a PDF and then an image load the model once.
  - The converters are cached by `(pipeline, engine, repo, revision)`.
- **Offline.** `HF_HUB_OFFLINE` stays on, and the model is loaded from the saved revision. If that snapshot is not there any more, the file fails with "The model changed since the overview" (`needs_review`, like a changed file).
- **Ready checks.** `pdf_models.missing()` is checked only for the standard pipeline. For a VLM, the worker checks the choice instead (§3.1).
- **The answer** adds the records of §3.6, as the worker saw them. This includes the revision of the layout model for the standard pipeline, when the cache knows it.
- **Memory.** The limit becomes per request:
  - 6 GB for the standard pipeline;
  - with a model, the size of its weights plus a margin, at most a set share of the computer's memory.
- **One model at a time.** The worker is ended when the next file uses another pipeline, engine, repository or revision, in both directions (standard to VLM, and back), so that two models are never loaded at once.
- **Time.** A PDF's limit with a model is its pages times the model's rate times a margin, and at least 10 minutes. With an unknown page count, it is a fixed, bounded limit (60 minutes). The same limit applies to waiting for Docling Serve (§3.4).

### 3.4 Docling Serve (`serve_client.py`)

- **The form.** With a model, `submit` adds `pipeline=vlm` and `vlm_pipeline_preset=<preset>`.
- **Checked before sending.** A server could take the upload and ignore an unknown field. So before the first upload of a job, the app reads the server's `/openapi.json`, and checks that the convert form has `pipeline` with the value `vlm` and a field for the preset. If the server lists its allowed presets, the preset must be in the list.
  - If support can't be established, the overview refuses the route for those files: `Docling Serve at <host> can't be shown to accept --model`.
  - A server that refuses the preset when the file is sent fails that item with the server's reason (`docling_serve`), and the job goes on.
- **A resumed task is never sent again**, as now: the saved task id is asked for.
- **Records.** A Serve conversion records what was requested, marked as **requested** (§3.6), unless the result says what ran. The engine and the revision stay empty.
- **Time.** Waiting for a task uses the limit of §3.3.
- **To check in step 7:**
  - which field names the Serve versions in use accept (`vlm_pipeline_preset` in recent versions);
  - what Serve answers for a preset that it does not allow;
  - whether the result reports the pipeline and the model.

### 3.5 Jobs and overview

- **Migration `0013_model_choice.sql`** (0012 became the records of §3.6). It adds to `library_add_options` and `library_reconvert_options`:
  - `model`, `model_engine`, `model_repo` and `model_revision`: the choice that Start approves, used by Start, resume and retry;
  - `again` for reconvert (§3.7);
  - the columns of §3.6.
- **The request.** `read_request` checks `model` (a string of at most 100 characters).
- **Linking before converting.** `examine()` first detects the format, then hashes the file, and decides links and unchanged files with `sources.decide`. Only after that does it ask for a converter, and only for new documents, new versions and changed copies.
  - A link needs no converter.
  - When the content changes after the scan, saving decides again, as now. If the item then needs a conversion without a converter, it fails with the reason.
  - This also fixes the present bug of §1.
- **The choice.** The scan calls `vlm_models.choose()` once, and saves the choice in the options. `route_for` gets it: a PDF or an image that is converted goes to `app_models` only with a choice. Otherwise it goes to `service`, if that server is checked (§3.4), or is skipped with the reason.
- **Overview lines:**
  - `· 17 PDF: in the app with granite_docling_v2_2b (MLX)`;
  - `mlx-vlm 0.8.6 is installed first, for MLX on this Mac` (§3.2);
  - the pages line, with the model's rate.
- **Run.**
  - The installation runs once, before the first local VLM item.
  - Each item passes the saved choice to the worker, or the preset to Serve.
  - **Only the items that are converted** trigger the installation or get the model. A job of links installs nothing.
- **Same content, another model.** A file whose content is already in the library is linked, as now. To convert it with a model, use `/library reconvert <id> --model <preset>`, or `/library add --again --model <preset>`. Both make a new version.

### 3.6 How a version was made (records)

Each conversion records **what made it**, in `conversions` (migration `0012_model.sql`). `assets.write_document_facts()` writes it for add, reconvert and import, and the readers of versions return it.

| Column | Values | From |
| --- | --- | --- |
| `pipeline` | `standard`, `vlm`, `simple` (Word, HTML and other text formats), `import` (a DCLX that was kept), or empty when unknown | the worker; for Serve, the request |
| `model` | the preset, such as `granite_docling_v2_2b`; empty for the other pipelines | the request |
| `model_repo` | the repository that was loaded, such as `ibm-granite/granite-docling-v2-2b`, or `docling-project/docling-layout-heron` for the standard pipeline | the worker |
| `model_revision` | the commit of the weights, or empty when unknown | the worker, from the cache |
| `engine` | `mlx`, `transformers`, or empty (Docling Serve, or the standard pipeline) | the worker |
| `engine_version` | the version of `mlx-vlm` or `transformers` | the worker |
| `reported` | `app` when the worker saw it; `request` when it is only what was asked of Docling Serve; `server` when Serve's result reported it | |

- **Old rows.** The migration joins `document_versions` on the asset and the version number, for the format. It fills `pipeline` only where it is certain:
  - `converter` `app_models` with `pdf` or `image`: `standard`;
  - `app`: `simple`;
  - `import`: `import`.
  
  Conversions on Docling Serve stay **empty** (unknown), and so do all the other columns.
- **In the document.** Where docling-core allows it, the same facts also go into the DCLX's `source-metadata.xml`, so that they travel with the file. If docling-core has no place for them, they stay in the catalogue only. This is checked in step 2.
- **Shown:**
  - in the document's details, for each version, for example `Converted with granite_docling_v2_2b (VLM, MLX 0.8.6, revision 1a2b3c4), Docling 2.159.2`, `Standard pipeline (layout and tables, OCR)`, or `Pipeline unknown (converted before 27 December 2026 on Docling Serve)`;
  - in the model tools that read a document's versions, with the same fields.

### 3.7 Reconvert and filters

- **Without `--model`,** reconvert does what it does now: it always converts again.
- **With `--model`,** reconvert skips a version when an earlier conversion of the same document matches all of these:
  - the hash of the original;
  - the status `success` (not `partial`);
  - the same pipeline, preset, repository and engine;
  - the same revision, known on both sides.
  
  The overview says `already converted with this model` for the skipped versions. An unknown revision, on either side, never skips.
- **`--again`** converts anyway. It is added to the reconvert parser, the help, the backend and the saved options.
- **Filters.** `/library --model <preset>` and `/library --pipeline <name>` match the **current** version of each document. Earlier versions are shown in the document's details.

### 3.8 Commands and setup

- **`src/frontend/renderer/commands.js`:**
  - `--model <preset>` for `library add` and `library reconvert`, and `--again` for `library reconvert`, in the help and the errors;
  - `--model` and `--pipeline` for `/library`.
  
  The completion lists the presets that the backend says are ready, or can be made ready by a job.
- **`/services`:** the "Docling in the app with models" line also lists the ready presets, and the MLX line of §3.2.
- **`src/scripts/setup.sh`:** `--vlm [preset]` (§3.2).
- **`pyproject.toml`:** the group `vlm` (§3.2), in the lock file.
- **Docs:** `guide.md`, `setup.md`, `services.md`, `api.md` and `data.md` (the new columns).

## 4. Steps

Done so far: steps 0 to 8 (27 December 2026).

0. **Done:** the lock (commits `0506d79` and `62d1353`).
   - `transformers` 5.27.1, without the cap of `gliner2`;
   - Docling 2.159.2 and docling-core at the heads of their pull-request branches.
1. **Linking before converting** (§3.5): reorder `examine()`. Tests:
   - a link and an unchanged file without a converter for PDFs;
   - a mixed job;
   - `--again`;
   - content that changes after the scan.
2. **Records for the pipelines that exist now** (§3.6):
   - the migration with the columns, and the filling of old rows through `document_versions`;
   - the worker reports `pipeline` (`standard` or `simple`) and the layout model's repository and revision;
   - `write_document_facts()` writes them, and the readers and the document's details show them;
   - the check of `source-metadata.xml`.
   
   Tests: the migration on a catalogue with old rows (the Serve rows stay unknown), and the records of add, reconvert and import through the shown details.
3. **Presets, engines, the group and setup** (§3.1, §3.2): `vlm_models.py` with `presets`, `choose`, `engine_for` and `main`, the group `vlm`, `setup.sh --vlm`, and the checks of §3.2. Tests, with the platform, the versions and the cache faked:
   - the listing;
   - the reasons;
   - API and vLLM refused;
   - incomplete caches;
   - `engine_for` on a Mac and elsewhere.
   
   Then an offline PDF and an image after `--vlm` alone, without `--pdf`; then again after a plain `npm run setup`.
4. **The worker** (§3.3): the request's choice, explicit engine options, one converter for PDFs and images, the converter cache and the ending of the worker by key, and memory and time for each request.
   - Measure the seconds per page of `granite_docling_v2_500m` and `granite_docling_v2_2b` on `CnC-Reservoirs/expansn101`, with MLX and with transformers.
   - Tests: a fake worker for the limits and the key; a real conversion with `granite_docling_v2_500m`, the default (skipped when it is not downloaded, or when only transformers can run it, as that takes minutes; `EARTH_EXPLORER_TEST_VLM=1` runs it then); a PDF and then an image with the same preset load the model once; a changed revision fails with `needs_review`.

   **Done.** The Granite Docling v2 models are the default and what the tests use; `smoldocling` is not tested.
   - The worker ends itself when the next PDF or image needs other models (the standard pipeline, or a VLM at other weights), and keeps them for the same models and for formats that load none.
   - Weights that are gone fail with the code `model_changed`, which the job marks as needing review. The standard pipeline is never used in their place.
   - The limits of one file follow the size of the weights: memory, three times the weights and 4 GB, at most 75 % of the computer's; time, three times the load and the pages at the measured rate, at least 10 minutes. Step 5 passes them for each file.
   - Measured on patos, pages 2 to 11, on an Apple M-series computer with 64 GB (warm: the second 5 pages, after loading):

     | Preset | Engine | Load | Warm s/page | Peak memory | Limit |
     |---|---|---|---|---|---|
     | `granite_docling_v2_500m` | MLX | ~7 s | 2.7 | 2.0 GB | 7.2 GB |
     | `granite_docling_v2_500m` | transformers | ~14 s | 28.7 | 3.1 GB | 7.2 GB |
     | `granite_docling_v2_2b` | MLX | ~9 s | 6.4 | 5.5 GB | 19 GB |
     | `granite_docling_v2_2b` | transformers | ~76 s | 115.6 | 7.7 GB | 19 GB |

     MLX is 10 to 18 times faster: the overview must say when a job will run with transformers, and how long it may take.
   - The warning of macOS about `libavdevice` in both `cv2` and `av` caused no crash in about 40 minutes of conversions.
5. **Jobs** (§3.5, §3.2): `--model` in `read_request`, the choice in the scan and the options, `route_for`, the overview lines and the estimate, the installation as the job's first step with its fallback, and `run`, for add and reconvert. Tests:
   - routing with and without a choice;
   - `--via app` refused;
   - the overview lines;
   - a job of links that installs nothing;
   - an installation that succeeds, and one that fails with and without ready transformers weights (with a fake `uv`);
   - resume and retry with the saved choice.

   **Done.**
   - The options keep the preset, the engine and the weights of the scan, what to install, and the transformers fallback. Start, resume and retry use them, also when the cache changed since; an unknown name is refused when the job is made.
   - With a model, PDFs and images go to the app with its choice, or are skipped with the reason (shown in the overview), never with the standard pipeline or to Docling Serve in its place. `--via service` with a model is refused until step 7.
   - The overview: `· 1 PDF: in the app with granite_docling_v2_500m (MLX)`, the pages with the model's rate, and `mlx-vlm 0.8.6 is installed first, for MLX on this Mac, else it runs with transformers, which is slower.`
   - The installation runs once for a job, before its first conversion with the model, holding the worker's lock with the worker ended. It is checked in a new process. When it fails: the fallback with a message on the job, or the items need review (`no_model`), and Retry installs again.
   - A real job on this Mac, in an environment with the group `vlm`: patos (45 pages) with `granite_docling_v2_500m` and MLX in 86 s (the overview said about 3 minutes). Its version records `vlm`, the preset, the commit `54ee2770`, `mlx` 0.8.6 and `app`.
6. **Reconvert** (§3.7): the skipping rules and `--again`. Tests: same model, another engine, unknown revisions, a partial result, `--again`.

   **Done** in the backend and the API (`again`). The skipped versions are counted as `already converted with this model`, with the version that the model made in the reason. A version in the trash never counts. `--again` in the command line comes with step 8.
7. **Docling Serve** (§3.4): the form fields, the check of `/openapi.json`, the records marked `request`, and the time limit for waiting. Check the questions of §3.4 against a running Serve. Tests, with a fake server:
   - a server that ignores the fields;
   - one that refuses the preset;
   - resuming a task without sending again.

   **Done.** Checked against Docling Serve 1.43.0 (with Docling 2.159.2), run in a scratch environment:
   - **The fields:** `pipeline` (`legacy`, `standard`, `native`, `vlm`, `asr`) and `vlm_pipeline_preset`. `vlm_pipeline_model` is deprecated.
   - **`/v1/capabilities`** answers better than `/openapi.json`: the allowed pipelines (`standard` and `vlm`), the form field of the preset (`stages.vlm_pipeline.option`), the allowed presets, and the server's default (`granite_docling_v2_500m`). The app reads it, and `/openapi.json` only for a server without it.
   - **An unknown preset** is refused at the upload with 422 and the list of allowed presets; the item fails with that reason. **An unknown field is taken silently**, so the check before sending is needed.
   - **The result** says nothing of the pipeline, model, weights or engine: the records are marked `request`. The server ran `granite_docling_v2_500m` with MLX, at the revision `main`, as only its log says.
   - A real job with `--via service`: 5 pages in 18 s, recorded as `vlm`, `granite_docling_v2_500m`, `request`.
   - The check runs at the scan and again before the first upload of each file; a saved task is asked for without a check or a new upload. The wait uses the rate of transformers, as the server's engine and computer are not known.

8. **Commands and display** (§3.8): `commands.js`, the completion, `/services`, and the filters of `/library`. Tests: the command parser.

   **Done.**
   - `--model` for `/library add`, `/library reconvert` and `/library list`; `--again` for reconvert; `--pipeline` for `/library list`. Options right after `/library` are for `list`: `/library --model granite_docling_v2_2b`.
   - The suggestions after `--model` list the presets of `GET /api/vlm-models` (weights downloaded; engine installed, or installed by a job), the Granite Docling v2 models first, loaded at the start and again with `/services`. The CLI's spelling (`granite-docling-v2-2b`) completes too.
   - `/services`: under Docling in the app, the models for `--model` with their engine, and the MLX line. On this Mac now: nine presets, and `MLX: not installed — installed by the first job with --model`.
   - The filters match the current version; the Library shows what it filters by, with **Show all**.

9. **In the app.**
   - On this Mac, without `mlx-vlm`, convert `expansn101` with `--model granite_docling_v2_2b`: the job installs the group and uses MLX.
   - Do the same on Docling Serve.
   - Reconvert one document with another model and with the other engine, and check the versions and their records.

## 5. Open questions

None from the review: Astra's recommendations on the questions of version 2 are taken (§7). The points that this plan decided without a question are in §2.

## 6. Version 2's open questions, as answered

| Question | Answer |
| --- | --- |
| A default model in `/services`? | **Not now.** The choice stays explicit. |
| Convert again a file that is in the library with another model, instead of linking? | **No.** It is linked; use `--again` or `reconvert`. |
| API presets later? | **Later**, when the overview can name and approve the server that receives the page images. |

## 7. Astra's review of version 2 · 27 December 2026

Astra's review, as appended to version 2, with how version 3 takes each point.

| # | Point | How version 3 takes it |
| --- | --- | --- |
| 1 | **Test `--vlm` on a clean install.** The PDF backend is in the optional `pdf` group, and `convert_file()` calls `pdf_models.missing()` for every PDF and image. Install the VLM runtime and format dependencies, check only the selected pipeline, use `ImageDocumentBackend` for images. Test an offline PDF and image without `--pdf`, then after plain setup. | Taken. The group `vlm` has `format-pdf` (§3.2). `pdf_models.missing()` is checked only for the standard pipeline, and images use `ImageDocumentBackend` (§3.3). Setup keeps the group. The tests are in step 3. |
| 2 | **Make MLX fallback conditional.** Use transformers only when its packages and complete weights are ready; otherwise stop affected items with setup instructions. Never switch to Serve after Start. One locked install per job, coordinated access, restart the worker and verify the import. | Taken (§3.2). With `transformers` 5.27.1 in the lock, the fallback can run the Granite Docling v2 models too, when their weights are there. The tests are in step 5. |
| 3 | **Keep the approved choice stable.** Resolve the engine, repository and exact revision at the scan, persist them for Start, resume and retry, load that snapshot offline or report what changed, and record what loaded. Leave unknown revisions empty, also for the standard layout weights. | Taken: `choose()` (§3.1), the options' columns (§3.5), loading by revision and `needs_review` (§3.3), and the records (§3.6). The tests are in steps 3 and 4. |
| 4 | **Verify Serve support.** Check the VLM and preset contract before sending; refuse the route if it can't be established. Distinguish requested settings from confirmed results. Test ignored fields, rejected presets and resuming. | Taken: the check of `/openapi.json` (§3.4), and the column `reported` (§3.6). The tests are in step 7. |
| 5 | **Define when reconversion skips.** Keep the behaviour without `--model`. Compare the hash and a successful conversion's pipeline, preset, repository and known revision. Decide about engines. Add `--again` to reconvert. Say whether filters match current or past versions. | Taken (§3.7). A different engine is a different conversion. The filters match the current version. |
| 6 | **Separate linking from conversion.** `examine()` checks the route before hashing. Decide links before requiring a converter, and check again when saving. Only selected PDF and image conversions trigger installation or get VLM options. | Taken (§3.5). This fixes a present bug too, so it is step 1. |
| 7 | **Cover both execution paths.** Page-based timeouts for the worker and Serve, with a bounded fallback. Key worker reuse by engine and snapshot, and release models in both directions. Test PDF then image with the same preset. | Taken (§3.3, §3.4). |
| 8 | **Use the shared catalogue writer.** `write_document_facts()` and the version readers. Backfill through `document_versions`. Leave ambiguous pipelines unknown. Test through the shown version details. | Taken (§3.6). The conversions on Docling Serve stay unknown. It is step 2, so that every conversion is recorded before the first VLM one. |
| — | **Recommendations on §5.** Keep the model choice explicit, keep linking known content, defer API presets. | Taken (§6). |
| — | **Numbering.** The second §3.5, and the step of the Serve checks. | Done: the sections are §3.1 to §3.8, and §3.4's checks are in step 7. |
