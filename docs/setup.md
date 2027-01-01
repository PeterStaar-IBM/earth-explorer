# Setup

## What you need

- [Node.js](https://nodejs.org/) 26.14 or a later 26.x release
- [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.13.13 or later. uv installs the right Python for you
- A C++ compiler: `npm run setup` compiles DocLang's engine, as there is no release of it yet. On a Mac, run `xcode-select --install` once. On Linux, install `build-essential` and `libxml2-dev` or what your system calls them. Only macOS with Apple Silicon was tested
- An internet connection for the map and the searches

## Install and start

```bash
git clone https://github.com/PeterStaar-IBM/earth-explorer.git
cd earth-explorer
npm run setup
npm start
```

`npm run setup` (`src/scripts/setup.sh`) installs everything from the lockfiles:

1. the npm packages (`npm ci`), and checks Electron and Cesium;
2. the Python backend (`uv sync --project src/backend --locked`). The first time, this compiles DocLang, in about half a minute;
3. the DocLang viewer, at a fixed commit, into `vendor/doclang-viewer/`.

Run it again after a `git pull` that changed `package-lock.json`, `src/backend/uv.lock` or the viewer commit. Close the app first. When the backend doesn't start because DocLang's native engine is missing, setup was not run after an update.

**`launch.sh`** starts the app like `npm start`, but first uses the Node.js and uv in `.tools/` if they are there. Use it if the Node.js or uv of your system is too old.

## Optional parts

| Part | How |
| --- | --- |
| Chat models | Start Ollama or LM Studio, or add any OpenAI-compatible server with `/model`. See [guide.md](guide.md#chat-models) |
| Web search on the whole web | A Brave Search key or a SearXNG server. See [services.md](services.md#web-search) |
| PDFs and images in the library | `npm run setup -- --pdf`: installs the dependency group `pdf` (PyTorch and Docling's models, about 1.2 GB) and downloads the models into `~/.cache/docling/models`. A later `npm run setup` keeps them. See [guide.md](guide.md#add-files-and-folders) |
| PDFs and images with a vision-language model | `npm run setup -- --vlm [preset]`: installs the dependency group `vlm` (Docling's PDF backend, transformers, and on a Mac with Apple Silicon mlx-vlm) and downloads the weights of the preset into the Hugging Face cache; without a preset, `granite_docling_v2_500m`. The CLI's names work too, such as `granite-docling-v2-2b`. It needs neither `--pdf` nor its models. A later `npm run setup` keeps the group |
| The PDF tool | `uv run --project src/backend --locked --group documents …`: the first run installs the `documents` group (Docling and PyTorch). See [guide.md](guide.md#convert-a-pdf-to-docling-json) |

## Where your data is

All data is in `.local/` in this folder: settings, the catalogue, tables, documents, sessions and the trash. See [data.md](data.md).

To keep it elsewhere, set `EARTH_EXPLORER_HOME` to the absolute path of a new or empty folder before you start the app. The app refuses a folder with other files in it:

```bash
EARTH_EXPLORER_HOME="$HOME/Earth Explorer" npm start
```

Only one Earth Explorer at a time can use the same data home. If another one uses it, `launch.sh` asks if it should close that one. The examples of the settings files are [`models.example.yaml`](config/models.example.yaml), [`services.example.yaml`](config/services.example.yaml) and [`app.example.yaml`](config/app.example.yaml).

## Data from an older version

If you used Earth Explorer before 25 December 2026, close it and run `src/scripts/move-legacy-data.sh`. See [data.md](data.md#data-from-before-25-december-2026).
