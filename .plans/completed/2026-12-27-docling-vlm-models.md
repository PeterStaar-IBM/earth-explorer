# Choose Docling's model for PDFs and images

27 December 2026 · Plan, version 3 · **Implemented**, steps 0 to 8, with the changes of the review in the app (27–28 December 2026); step 9 open. See [§8 Post-implementation](#8-post-implementation), ready for review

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

Done so far: steps 0 to 8 (27 December 2026). What was built, and what followed, is in §8.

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

---

## 8. Post-implementation

28 December 2026. Pull request [#3](https://github.com/PeterStaar-IBM/earth-explorer/pull/3), branch `fix/pdf-document-ingestion`, not merged yet. It holds a fix from before this plan, the plan's steps 0 to 8, and the changes you asked for after looking at the app (§8.2, §8.3). **Ready for review.**

**The way of working, for every step and change:**

1. Build it, with tests for the new parts.
2. Run the Python tests and the frontend tests. Since §8.4, also all of `npm test` (with the integration tests) and the Python tests in a virtual environment of the default groups only, as CI has.
3. Check it in the real app on a copy of the data home in the scratchpad, driven through the Chrome debugging port, with screenshots. Your catalogue was only read, never written.
4. Update `docs/` in the same commit.
5. Commit and push to the pull request, without the Astra reviews or `.references/`.

### 8.1 How each step was executed

| Step | Commits | What was done | How it was checked |
| --- | --- | --- | --- |
| **Before the plan** | `8414f96` | A log line of `docling_ibm_models` on the worker's stdout was read as the answer to a PDF, and every later file got the answer of the file before it ("The file changed since the scan"). The worker keeps stdout for answers; each request has a number that its answer repeats | `test_converter`, `test_library_add`, `test_docling_serve` |
| **0. The lock** | `0506d79`, `62d1353` | The NER scripts (GLiNER2, NuExtract 2.0, gpt-oss) removed, and with them the cap `transformers<5`: the lock has `transformers` 5.27.1. Docling's processing stays. Docling and docling-core at the heads of their pull-request branches (§8.6) | The tests, and a conversion in the app |
| **1. Linking before converting** | `5f2a6e3` | Known content is linked without asking for a converter | `test_pdfs` |
| **2. Records** | `6751e0d` | Migration `0012_conversion_records`: each version records its pipeline, model, repository, revision and engine; old rows filled through `document_versions` | `test_store`, `test_pdfs`, `test_library_more`, `test_docling_serve`, `library-panel.test.js` |
| **3. Presets, engines and setup** | `bef18af` | `vlm_models.py`, the group `vlm`, `npm run setup -- --vlm <preset>` | `test_vlm_models` |
| **4. The worker** | `1efa72b` | The VLM pipeline in the worker, with the engine chosen by the app, limits that follow the weights, and the worker ended when the models change. The Granite Docling v2 models are the default and what the tests use. Measured rates in §4, step 4 | `test_converter`, `test_pdfs`, `test_vlm_models`; a real conversion with `granite_docling_v2_500m` |
| **5. Jobs** | `660fc45` | Migration `0013_model_choice`: `--model` in the job's options, its choice at the scan, the installation as the job's first step | `test_vlm_jobs`; a real job with MLX (§4, step 5) |
| **6. Reconvert** | `a99b47e` | What the same model already made is skipped, unless `--again` | `test_vlm_jobs` |
| **7. Docling Serve** | `a2423af` | The VLM pipeline and preset sent to a server known to take them (`/v1/capabilities`, else `/openapi.json`); records marked `request` | `test_docling_serve` with a fake server; Docling Serve 1.43.0 |
| **8. Commands and display** | `c33cb96`, `de800a9` | `--model` and `--again` in the commands, the suggestions after `--model`, the models in `/services`, the filters of `/library` | `commands.test.js`, `library-panel.test.js`, `test_vlm_jobs`, `test_vlm_models` |

### 8.2 After the review in the app: views and jobs

| Commit | What you asked | What was done | How it was checked |
| --- | --- | --- | --- |
| `8036aff` | A cleaner job view | Progress in pages when every file has them, else in files; one bar and one line; the overview folds away after Start; one quiet row per file | `job-card.test.js`, `test_vlm_jobs`, `test_library_more`; in the app |
| `f0fa227` | No repeated headers, one way back, reuse the Library's code | `detail-view.js`: rows, the ⋯ menu, first-page pictures, and a bar with ← on the left. ←, Escape, ⌘[, Alt+← and the mouse's back button | `detail-view.test.js`; in the app |
| `eccc149` | No line when an engine is installed; the job's number | A row starts with `#3`. Migration `0014_installed_message` removes the old line | `test_vlm_jobs` |
| `aca0c68`, `87617a3`, `d80b165` | Assets, Sessions, Models, Services and Tools as the Library | One row per table, session, model, service or tool, with its page | In the app |
| `ec60a85` | Details and IDs everywhere | A folded Details below every detail, and the ID first in every row | In the app |
| `97bc40d`, `3f48cac` | "I want that every job gets a UUID" | Migration `0015_job_ids`: a UUID for every job, with triggers so that no insert lacks one and none changes | `test_jobs`, `test_docling_serve` |
| `db1763a` | Job commands by UUID, names for people, Details as a table | Commands take a number, a UUID or its first 8 characters. Migration `0016_job_names`: the chat model names a job from the folder and up to 40 file names. Details only to read | `test_jobs`, `test_vlm_jobs`, `commands.test.js` |

### 8.3 After the review in the app: the chat and the documents

| Commit | What you asked | What was done | How it was checked |
| --- | --- | --- | --- |
| `331f70c` | Session 21505aa8: the model could not use a job's UUID | `identify`, `list_jobs` by number or UUID, `propose_collection_change` (the chat shows Add or Remove and Cancel) | `test_jobs`, `test_collections` |
| `70cca70` | "Can the model also start, stop and retry jobs by UUID?" | `propose_job_action`: the chat shows a button and Cancel; nothing changes without the click | `test_jobs` |
| `5b311b2`, `f69c58b` | The session's UUID and the model's facts in the header; no "Try:" line | "Session 21505aa8-…" and "Using … · 56.8B nvfp4 (MLX) · context 1M · temperature 1 · thinking: medium"; the empty box says "Type / for commands" | `test_model_facts`, `detail-view.test.js`; in the app |
| `358d5de` | "The model can add and edit metadata, never the content" | `edit_document_metadata`, for up to 50 documents. Migration `0017_document_metadata`; every change kept in `metadata_changes` with the value before and after | `test_document_metadata`, `test_store`, `test_collections` |
| `5d7c8c1` | Rename and metadata editing in the Library | Edit in the bar, and Rename… and Edit details… in the ⋯ menu, through `POST /api/library/metadata` | `test_document_metadata`, `library-panel.test.js` |
| `fcae54e`, `e73d07f` | A long message does not wrap; the fields should be those of BibTeX; then "the Enter does not send it" | The message box is a textarea; Enter sends, also with the suggestions open; Shift+Enter starts a line. The fields are those of a BibTeX entry, and Details shows the entry. The geology fields are no longer offered; their values stay, unseen | `test_document_metadata`, `library-panel.test.js`; in the app |
| `13ffc6c` | The document view: metadata by default, no file name, Both for PDFs; session d4d32c01: the model's edit did not show; affiliations and references | The metadata below the bar. An open document is drawn again when the model edits it (it was saved before; the view did not follow). References, up to 1000 | `test_document_metadata`, `library-panel.test.js`; in the app, with the model |
| `9f8b38d` | Four folds next to each other; Edit beside Metadata; authors as in PubMed | ▸ Metadata [Edit], ▸ N tables, ▸ N pictures, ▸ Details. Authors as objects: last and first name, ORCID, their own affiliations, equal contribution, corresponding; helpers for the list of names and of affiliations | `test_document_metadata`, `library-panel.test.js`; in the app: the model filled the authors of a paper with their own affiliations |
| `814fa74` | Tables and pictures as clean tables | Tables: number, page, rows × columns, caption, columns, Save as table. Pictures: number, page, thumbnail, caption, the classifier's labels | In the app |
| `8469721`, `2d57bed` | A thumbnail should show the picture; then: "a derived document view", not a viewer over the whole app, that the chat can ask about | A table or picture opens on its own in place of the document, made from it when opened and never saved: ←, Show in the document, Save as table. The chat is told which one is open; "this picture" means it | `test_library_more`; in the app: "What does this picture show?" made the model read picture 2 and describe it correctly |
| `f0fd86b`, `9ce0d56` | Show in the document should select it, as a click; a picture centred and not too small | The viewer goes to the page and selects the table or picture; the list folds. A picture is centred, at least 40rem wide or the room there is, its shape kept | In the app: table 4 on page 18, picture 5 on page 30, a logo enlarged |
| `1b13712` | Session 5d07f180: "the metadata is not updated" | Cause: the model reached the 10 steps of an answer while reading; its last call was dropped and the app said "Done.". Now 100 steps (`tool_steps` in `models.yaml`, 1 to 1000); an answer that reaches them says so, with **Continue** | `test_tool_steps` (5 tests); in the app with `tool_steps: 1` |
| `62d0418`, `adaf90a` | A `reveal` message in the viewer instead of running code in it; then the `"null"` origin in the same pull request | [doclang-project/viewer#62](https://github.com/doclang-project/viewer/pull/62), cloned in `.references/viewer`: `doclang-viewer:reveal {kind, number, page}`, answered with `revealed {ok}`, API version 2; and answers to a host with the origin `"null"`. The app posts `reveal`; the code that ran in the viewer's frame and the fetch script's patch are gone | In the app: a table, a picture, and a page link from Text only, with the viewer exactly as fetched |
| `d803915` | A warning in the README about the pull requests not merged yet | A warning above Quick start with the three pull requests, what each brings and where each is pinned (§8.6) | — |

### 8.4 Found while writing this section

The checks of this section found two problems in what was pushed before. Both are fixed.

| Commit | Problem | Fix |
| --- | --- | --- |
| `4d1bf89` | Only the frontend tests in `tests/frontend` were run, not all of `npm test`. Three integration tests were older than the branch's changes: 24 tools instead of 20, a page for each table, and the end of an answer at the most steps | The expectations updated; the test of the most steps now sets `tool_steps: 10` and checks the note and the `stopped` event |
| `6713b2b` | CI installs no optional group, and the Python tests failed there (4 failures, 3 errors) since the VLM steps. One is a bug in the app: `vlm_models` compared versions with `packaging`, which only the groups bring, so `--model` and `/api/vlm-models` failed on a plain install. Also, without `pypdfium2` the pages of a PDF are not counted, and the overview then left out what the job installs first | Versions compared without `packaging` (with a test). The overview says what is installed also without pages. Two tests follow the environment: progress in pages is skipped without `pypdfium2`, and the installation check expects "not importable" where a new process can't import `transformers`. Checked in a virtual environment of the default groups only, and with the groups |

CI on `62d0418` and `1b13712` failed for these reasons; it had not been looked at after each push.

### 8.5 State at the end

- **Python tests:** 221 tests pass, 1 skipped, with the groups `pdf` and `vlm`. With the default groups only, as CI has: 221 pass, 5 skipped.
- **npm tests:** 63 pass, the integration tests included.
- **Documentation site:** the strict build passes.
- **CI** on `b7f9591` (with `6713b2b`): Desktop checks and Documentation site pass.
- **The pull request description** lists the changes and the three pull requests it depends on.

### 8.6 Depends on three pull requests not merged yet

The README says so above Quick start. Once each is merged, move its pin to a release or to the merge commit, and take its line out of the README.

| Pull request | What Earth Explorer needs from it | Pinned in |
| --- | --- | --- |
| [docling-project/docling#6042](https://github.com/docling-project/docling/pull/6042) | Flat documents, with the same inline content and section levels in all backends | `src/backend/pyproject.toml`: `docling` and `docling-slim`, branch `fix/flat-document-structure` |
| [docling-project/docling-core#1184](https://github.com/docling-project/docling-core/pull/1184) | Notes and paragraphs kept in place when a document is flattened | `src/backend/pyproject.toml`: `docling-core`, branch `fix/flatten-keep-heading-notes` |
| [doclang-project/viewer#62](https://github.com/doclang-project/viewer/pull/62) | `reveal`, and answers to a host whose origin is `"null"` | `src/scripts/fetch-doclang-viewer.sh`: `COMMIT`, at `dcd665b` of branch `host-reveal` |

### 8.7 Changes from the plan

| The plan | As built | Why |
| --- | --- | --- |
| Step 9: check in the app the installation by a job, Docling Serve, and reconversion with another model and engine | Not done as a whole (§8.9). Parts were checked in steps 4, 5 and 7 | The review in the app turned to the views, the chat and the documents |
| The plan was about Docling's models only | The same pull request also holds §8.2 and §8.3 | Your requests while reviewing |
| The viewer was used as fetched, with a patch for the `"null"` origin | The viewer has a pull request of its own, and the patch is gone | Your request |
| An answer had at most 10 steps | 100, set with `tool_steps`, with Continue | Session 5d07f180 |

### 8.8 Limitations, as built

- **A plain install** (without `--pdf` or `--vlm`) counts no pages: the overview of a job with `--model` has no time, and its progress counts files until the job installs the group `vlm`.
- **Show in the document** needs version 2 of the viewer's API. With an older viewer it does nothing, without an error.
- **The numbers of tables and pictures** in the viewer are those of the `<table>` and `<picture>` elements of the markup, in document order. They matched `read_document`'s numbers in the documents checked, but nothing compares them.
- **Continue** asks the model to go on in a new answer: the call that was dropped at the last step is not run, and the model decides again what to do.
- **The model's metadata edits** are applied at once and logged in `metadata_changes`; there is no undo in the app, only Edit.
- The geology fields (regions, countries, basins, fields, formations, ages) and the old affiliations field stay in the catalogue, unseen.

### 8.9 Left open

- **Step 9 of this plan** in the app: a job that installs the group `vlm` itself on a Mac without `mlx-vlm` (`expansn101` with `granite_docling_v2_2b`), the same on Docling Serve, and a reconversion with another model and with the other engine.
- **Sign-off:** none of the commits of this branch has a `Signed-off-by` line, unlike those on `main`. Adding them means rewriting the branch and pushing it with force: your decision.
- **The three pull requests of §8.6**, and then their pins and the README warning.
- **Merge pull request #3:** your decision.
- The Astra reviews in `.plans/planned/` stay untracked.

### 8.10 Implementation review

Four findings to address before merging. All paths below are relative to `src/backend/earth_explorer/` unless stated otherwise.

1. **High — A dry run can send filenames to the default chat server.** `Jobs.scan()` schedules naming even for `--dry-run` and jobs awaiting Start. The request includes every supplied root’s basename and up to 40 filenames. With a remote default chat model, even `--via app --dry-run` can disclose those names before approval. Use the local name for dry runs and defer remote naming until Start. See `jobs.py:337` and `job_names.py:75`.

2. **High — The OpenAPI fallback can approve an explicitly unsupported preset.** When `/v1/capabilities` returns 404, `model_field()` checks that `vlm_pipeline_preset` exists but ignores its allowed values. A server advertising only preset A passes the check for preset B, so the app uploads the document before discovering the rejection. Resolve the field’s schema and check any declared preset list before upload. Add a fake-server test that asserts zero uploads for an excluded preset. See `serve_client.py:127` and `tests/backend/test_docling_serve.py:79` from the project root.

3. **Medium — A broken MLX installation can bypass the approved transformers fallback.** The post-install subprocess calls `installed_version()`, which checks module discovery and distribution metadata. An installed `mlx_vlm` with a broken native dependency can pass both checks. The job then clears `model_install`, and the actual import fails during conversion, after the fallback decision. Import the engine in the subprocess and check its exit status. The current test uses the same probe to determine its expected result. See `vlm_models.py:265`, `library_add.py:1084` and `tests/backend/test_vlm_models.py:22` from the project root.

4. **Medium — A resumed Serve task can lose its preset on resubmission.** When a saved task exists, the client skips `model_field()`. If Serve returns `TaskGone`, the retry uploads using the default field name, even if the server previously advertised a different one. A server that ignores unknown fields could run its default model while the catalogue records the requested preset. Recheck capabilities before each fresh upload, including after `TaskGone`. See `library_add.py:1175`.

This review covered source code and tests. The reviewer did not run the suites or the outstanding step 9 app checks listed in §8.9.

### 8.11 Results of Claude's review of §8.10

Checked against commit `b7f9591`, by reading the code and with a regression test for each finding that failed before its fix. Fixed in `24218cd`. The tests ran with the groups `pdf` and `vlm`, and in a virtual environment of the default groups only, as CI has.

| # | Review | Claude | Result | Decision | Regression test | Fix |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | High | High | Confirmed: `scan()` calls `name_later()` for every job, a dry run and a job waiting for Start included, and `ask_model()` sends the given names and up to 40 file names to the default chat server wherever it is. Reproduced: a dry run asked the model; with the check taken out, the names went to `https://models.example.com` | Fix now, stricter than the review asks: a dry run is never named by a model; and the names go only to a model on this computer (`services.on_this_computer`), also after Start, as nothing in the overview asks to send them elsewhere. A model elsewhere gives the plain name | `test_no_file_name_goes_to_a_model_for_a_dry_run_or_to_one_elsewhere`, `test_a_dry_run_is_named_without_a_model`; `test_a_job_gets_a_name_for_people_when_its_scan_ends` updated | `jobs.name_later` passes `dry_run`; `job_names.name_for` and `ask_model` check it and the server's place. The guide, `database.md` and `code.md` say so |
| 2 | High | High | Confirmed and reproduced: a server without `/v1/capabilities` whose form lists only `granite_docling_v2_500m` was approved for `granite_docling_v2_2b` (the item was planned) | Fix now: when the form's field lists values, the preset must be among them. A plain string is still taken; the server then refuses an unknown preset at the upload with 422, which the item reports | `test_an_older_server_that_lists_its_presets_in_its_form`: refused and nothing sent; taken when listed. The fake server can describe its presets as an enum behind `$ref` and `anyOf` | `serve_client.enum_values` follows `$ref`, `anyOf`, `oneOf` and `allOf`; `model_field` checks it. `services.md` says so |
| 3 | Medium | Medium | Confirmed: `--version` was documented as "the version that imports", but only looked for the modules and the metadata. The job's own check before installing used the same probe in its process. Reproduced at the job: an `mlx-vlm` that is there but does not import was trusted, nothing was installed, and the fallback was dropped | Fix now: an engine is ready when its packages and the PDF backend import in a new process | `test_the_check_after_the_installation_imports_the_engine` (a fake `mlx_vlm` with its metadata, that imports and then raises); `test_an_engine_that_is_there_but_does_not_import_is_installed_first` (the job installs, then falls back to transformers). The installation test no longer uses the probe it tests to decide its expectation | `vlm_models.imported_version` and `checked_version`; `install()` and the job's check before installing use `checked_version`. On this Mac: `mlx` 0.8.6 and `transformers` 5.27.1 import |
| 4 | Medium | Medium | Confirmed and reproduced: with a saved task the field check is skipped; after `TaskGone`, the file went again with the default field, so a server that names it otherwise got no preset (`asked` was `[None]`) and would run its default model | Fix now: the check runs before each upload, also the one after `TaskGone` | `test_a_forgotten_task_is_sent_again_with_the_field_that_the_server_names_now`. The fake server reads the preset only from the field it names | The check moved into the upload loop of `library_add`. `services.md` says so |

**Also found:**

- `test_jobs.JobsTest.test_lists_in_pages` fails about 2 times in 20 (`hide_finished()` returns 2, not 1), before these fixes too (checked 20 runs on `b7f9591` and 20 after). It is not caused by this work, and is left for now.
- CI on `b7f9591` passes (Desktop checks and Documentation site), with the fixes of §8.4.

**State after the fixes:** 227 Python tests pass, 1 skipped with the groups, 5 skipped with the default groups only; 63 npm tests pass; the strict build of the documentation site passes.

### 8.12 Reply to the implementation review

28 December 2026. **All four findings of §8.10 are addressed**, each with a regression test that failed before its fix. Checking them again for this reply found that finding 3 was only half fixed in `24218cd` (§8.11), and a fifth problem, in the scans of jobs. Both are fixed too.

| # | Finding | Status | Commits |
| --- | --- | --- | --- |
| 1 | A dry run can send file names to the default chat server | Addressed, stricter than asked | `24218cd` |
| 2 | The OpenAPI fallback can approve a preset that the server does not list | Addressed | `24218cd` |
| 3 | A broken MLX installation can bypass the approved transformers fallback | Addressed, in two parts | `24218cd`, `58b7e82` |
| 4 | A resumed Serve task can lose its preset when it is sent again | Addressed | `24218cd` |
| 5 | Found here: a scan that is given out again fails a job waiting for Start | Fixed | `dd0255c` |

All paths below are relative to `src/backend/earth_explorer/`, and the tests to `tests/backend/`.

#### Finding 1 — file names to a chat model

**What the review said.** `Jobs.scan()` names every job when its scan ends, dry runs and jobs waiting for Start included, and `job_names.ask_model()` sends the given folders' last names and up to 40 file names to the default chat server. With a model on another computer, even `--via app --dry-run` discloses those names before anything is approved.

**What we found.** Correct. `scan()` called `name_later()` for every job, whatever its state; `ask_model()` resolved the default model and posted to `{server.url}/chat/completions`, with no check of where that server is. The test with the fix taken out shows the request going to `https://models.example.com/v1/chat/completions`.

**What changed.**
- `jobs.py:378`: `name_later()` passes `dry_run` (the job's state is `dry_run`) to the namer.
- `job_names.py:110`: `name_for()` gives a dry run the plain name ("1 PDF from update111") and asks no model.
- `job_names.py:83`: `ask_model()` asks only a model whose server is on this computer (`services.on_this_computer`: `localhost`, a loopback address, `*.localhost`), as Ollama and LM Studio are by default. A model elsewhere gets nothing, and the job gets the plain name.

**How this differs from the suggestion.** The review proposed to defer remote naming until Start. We don't send the names to a model elsewhere at all, also after Start: the overview that Start approves says what is converted and where, but nothing about sending file names to a chat model. If you want names from a remote model after Start, it is a small change: name the job again when it starts, if its model is elsewhere.

**Tests.**
- `test_vlm_jobs.test_no_file_name_goes_to_a_model_for_a_dry_run_or_to_one_elsewhere`: a dry run never calls `ask_model`; a server at `https://models.example.com` gets no request and the name is the plain one; a server at `127.0.0.1` is asked. With `on_this_computer` forced to true, the test fails (the remote request is made), so it guards the check.
- `test_vlm_jobs.test_a_dry_run_is_named_without_a_model`: a real dry-run job hands `dry_run: true` to its namer.
- `test_jobs.test_a_job_gets_a_name_for_people_when_its_scan_ends`: updated for `dry_run: false`.

**Docs.** The guide (Jobs), `database.md` (`jobs.name`) and `code.md` (`job_names.py`) say when a model names a job.

#### Finding 2 — the OpenAPI fallback and the presets that a form allows

**What the review said.** When `/v1/capabilities` answers 404, `model_field()` checks that the form has `vlm_pipeline_preset` but not the values it allows, so a server that allows only preset A is approved for preset B, and the file is uploaded before the server refuses it.

**What we found.** Correct, and reproduced: the fake server described its preset field as an enum with only `granite_docling_v2_500m`; a job with `granite_docling_v2_2b` was planned for it.

**What changed.**
- `serve_client.py:63`: `enum_values()` collects the values that a schema allows, through `$ref`, `anyOf`, `oneOf` and `allOf` (as FastAPI writes an optional enum), to a depth of 10.
- `serve_client.py:155`: when the field lists values, the preset must be among them, else `Rejected("it does not allow the preset …")`, which the scan shows as the reason and the job's check before an upload turns into `needs_review`. A field that is a plain string is still taken: the server then refuses an unknown preset at the upload with 422, which the item reports (checked against Docling Serve 1.43.0 in step 7).

**Tests.** `test_docling_serve.test_an_older_server_that_lists_its_presets_in_its_form`: a form that lists only the 500m preset refuses the 2b one, the item is skipped with the reason, and **nothing is uploaded** (`FakeServe.received == []`); when the form lists both, the overview routes the PDF to the server with the preset. The fake server now describes its preset as an enum behind `anyOf` and `$ref`, as a real one does.

**Docs.** `services.md`, Docling Serve with `--model`.

#### Finding 3 — an engine that is there but does not import

**What the review said.** The check after the installation runs `installed_version()` in a new process, which only finds the modules and the distribution's metadata. An `mlx_vlm` with a broken native library passes it; the job clears `model_install`, and the import fails during the conversion, after the fallback was decided. The test used the same probe to decide what to expect.

**What we found.** Correct: `--version` was documented as printing "the version that imports", and imported nothing. The job's own check before installing (`library_add.py`) used the same probe, in the app's process. Reproduced at the job: an `mlx-vlm` that is found but doesn't import was trusted, nothing was installed, and the MLX conversion ran.

Checking the fix for this reply found a second way in, which `24218cd` did not close: the job's check ran only when the scan had planned an installation. The scan decides that with `choose()`, which still only finds the modules (it serves `/services` and the completion too, where a new process for each preset would be too slow). So an `mlx-vlm` that was already there, broken, at the scan made the scan plan no installation, and the job never checked it.

**What changed.**
- `vlm_models.py:292`: `imported_version()` imports the engine's packages and the PDF backend, and gives the version only when they import. `python -m earth_explorer.vlm_models --version <engine>` uses it.
- `vlm_models.py:306`: `checked_version()` runs that in a new process, as the worker will import the engine, with a limit of 120 s. `install()` checks with it after `uv sync` (`vlm_models.py:269`).
- `library_add.py:1053` and `1061` (`58b7e82`): every job with a model checks its engine **once**, in a new process, before its first conversion with the model, also when the scan planned no installation. An engine that doesn't import is installed as if the scan had found none; if it still doesn't import, MLX falls back to the transformers weights that Start approved, else the items need review. A job whose engine imports is checked once and installs nothing. Retry checks again. The fallback to transformers applies only to MLX (`library_add.py:1101`), so a broken transformers can't "fall back" to itself.

**Tests.**
- `test_vlm_models.test_the_check_after_the_installation_imports_the_engine`: a fake `mlx_vlm` package with its `dist-info`, first importable (version 0.8.6), then raising `ImportError` (none).
- `test_vlm_jobs.test_an_engine_that_is_there_but_does_not_import_is_installed_first`: the scan planned an installation; the job installs, the check still fails, and the PDF is converted with transformers.
- `test_vlm_jobs.test_an_engine_that_was_there_at_the_scan_but_does_not_import_is_checked_at_start`: the scan planned none (`model_install` 0); at Start the engine doesn't import; the job installs once and converts with transformers, never with MLX. It failed before `58b7e82` (no installation, no check).
- `test_vlm_jobs.test_an_engine_that_imports_is_checked_once_and_not_installed`: one check for the job, no installation, MLX runs.
- `test_vlm_models.test_the_installation_with_the_uv_that_runs_the_app` now decides what to expect with `checked_version()`, the check that imports.

On this Mac, `checked_version` finds `mlx` 0.8.6 and `transformers` 5.27.1.

**Cost.** One new process for each job with a model, at its first PDF or image: importing MLX or PyTorch takes a few seconds, against minutes of conversion.

#### Finding 4 — the form field after the server forgot a task

**What the review said.** With a saved task, the client skips `model_field()`. If Serve answers `TaskGone`, the file is sent again with the default field name, even if the server names it otherwise; a server that ignores unknown fields would then run its default model, while the catalogue records the requested preset.

**What we found.** Correct, and reproduced: with a saved task that the server forgot, and the server naming its field `vlm_preset`, the file went again without a preset (`asked` was `[None]`).

**What changed.** `library_add.py:1188`: the check runs inside the upload loop, before each upload: the first one, and the one after `TaskGone`. If the server no longer takes the preset, the item needs review and the file is not sent.

**Tests.** `test_docling_serve.test_a_forgotten_task_is_sent_again_with_the_field_that_the_server_names_now`: the file is sent once more, with the preset in the field that the server names now. The fake server reads the preset only from the field it names, as a real one ignores others.

**Docs.** `services.md`: the check runs before each upload, also when a forgotten task is sent again.

#### Finding 5 — found here: a scan given out twice

**What happened.** `test_jobs.test_lists_in_pages` failed about 2 times in 20, before this work too. Its message showed the cause: a job ended `failed` with "The scan failed: IntegrityError: UNIQUE constraint failed: job_items.job_no, job_items.ordinal".

**Cause.** `Jobs.give_out()` reads the jobs that are scanning, then skips those whose scan is in progress (`self.scanning`). A scan that ends between the two is no longer in progress, so it is given out again: the second scan plans the items again, fails on the unique key, and its error handler set the job to `failed`, over `waiting_for_start`. In the app, a quick scan could fail this way, rarely.

**What changed** (`dd0255c`, `jobs.py:326`): a scan leaves a job that is no longer scanning alone, and a failed scan fails only a job that is still scanning (one that was cancelled, or scanned already, keeps its state). The fake work of the tests also waits for its request, which a test gives right after `create()`.

**On CI.** The run on `be38a10` failed on the same race, slower machines making it likelier: `test_jobs.test_cancel` read `failed` for a cancelled job (the second scan's error overwrote the cancel), and `test_docling_serve.test_a_server_that_stops_taking_the_model` found its second job `failed` after its scan. Neither fails locally in 40 runs, with or without the fix; both are the case that the fix removes.

**Tests.** `test_jobs.test_a_second_scan_of_a_scanned_job_changes_nothing`: a second scan of a job waiting for Start, and a failing one, change neither its state nor its items; it failed before the fix. `test_lists_in_pages` then passed 60 times in 60.

#### State after the reply

- **Python tests:** 230 pass, 1 skipped, with the groups `pdf` and `vlm`; 230 pass, 5 skipped, with the default groups only, as CI has.
- **npm tests:** 63 pass. **Documentation site:** the strict build passes.
- **CI** on `be38a10` failed on finding 5 (above); on `dd0255c`, with all the fixes, Desktop checks pass.
- **Not done here**, as in §8.9: step 9 in the app (an installation by a job, Docling Serve with a model, a reconversion with another model and engine). The fixes of findings 2 to 4 are covered by tests with fake servers and fake packages, not yet by a real broken MLX or a real older Docling Serve.
