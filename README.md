# 🌍 Earth Explorer

**Type a place name and fly there.** Earth Explorer is a desktop 3D globe that takes you from orbit to street level, and highlights countries, cities and rivers along the way.

![Earth Explorer after searching for Switzerland, with the country highlighted](docs/switzerland.jpg)

- **Fly by typing:** `show me Paris`, `go to Mount Everest`, or just `Switzerland`
- **Use commands:** type `/` to see them all
- **See shapes, not just pins:** borders and rivers are drawn on the globe when OpenStreetMap has them
- **Zoom all the way in:** OpenStreetMap detail from the whole planet down to single streets
- **No API keys needed:** maps and search use free, public services
- **Chat with your own model:** optionally connect Ollama, LM Studio or any OpenAI-compatible API
- **Mine PDFs for places:** optional command-line tools extract location names from documents

## Quick start

You need [Node.js](https://nodejs.org/) 26.14 or a later 26.x release, and [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.13.13 or later. uv takes care of Python for you.

```bash
git clone https://github.com/PeterStaar-IBM/earth-explorer.git
cd earth-explorer
npm run setup
npm start
```

Maps and search need an internet connection.

## Commands

Type a place name, `show me <place>`, `go to <place>` or `fly to <place>`, or use a command:

| Command | What it does |
| --- | --- |
| `/go <place>` | Fly to a place |
| `/zoom in`, `/zoom out` | Zoom in or out |
| `/home` | Return to the full globe |
| `/clear` | Remove the marker and shape |
| `/globe` | Show the globe |
| `/model` | Show and manage the [chat models](#chat-models) |
| `/model <name or number>`, `/model off` | Use a model, or stop using one |
| `/diagnostics` | Show the log |
| `/help` | List the commands |
| `/bye` | Close the app and its backend (also `/quit`, `/exit`) |

Suggestions appear as you type: use the arrow keys to choose and Tab to complete. Drag the divider to resize the chat, or double-click it to reset.

## Chat models

Connect a model to ask questions such as *"What is the highest mountain in Switzerland? Show it to me."* The model answers, and can move the globe.

Type `/model` to open the Models panel:

- **Choose a model** by clicking it, or type `/model` with its number or part of its name. Ollama and LM Studio appear by themselves when they are running.
- **Add any other OpenAI-compatible API** with **Add server**. You can edit and remove servers there too.
- **See what each model can do,** such as using tools or reading images, and **set how much it thinks**. Less thinking gives faster answers.

Good to know:

- Choose a model with **Tools**, or it can't move the globe.
- Ollama and LM Studio report what their models can do. For other servers, the panel says that this isn't known.
- While a model is in use, plain text goes to the model. `/go <place>` still searches directly.
- A new message stops the reply that is being written.
- Your conversation is sent to the server you choose.

<details>
<summary><b>Edit the settings file by hand</b></summary>

The app saves servers, thinking levels and the model in use in `models.yaml`. Git ignores this file. It can contain API keys, so to keep them out of it, refer to an environment variable instead. See [`models.example.yaml`](models.example.yaml).

```yaml
default: Gateway                  # the model in use

models:
  - name: Gateway
    url: https://gateway.example.com/v1
    model: my-model               # leave out to list every model on the server
    api_key: ${GATEWAY_API_KEY}   # read from an environment variable

thinking:                         # off, on, minimal, low, medium, high, xhigh or max
  Gateway: low
```

Type `/model` again after changing the file.

</details>

## How it works

```mermaid
flowchart LR
    UI["Globe and chat<br/>(CesiumJS)"] -->|IPC| Main["Electron main process"]
    Main -->|"localhost + token"| API["Geocoding service<br/>(FastAPI)"]
    API --> Nominatim
    API -.->|fallback| OpenMeteo["Open-Meteo"]
    API -.->|optional| LLM["Your chat models"]
    UI --> Tiles["OpenStreetMap tiles"]
```

Electron starts the Python service on a random local port, protected by a token that changes on every launch. The service limits Nominatim to one request per second and caches its results in memory for 15 minutes.

## Find places in PDFs

These tools run separately from the app. The first run installs large machine-learning libraries and downloads models.

**1. Convert a PDF to JSON** with [Docling](https://github.com/docling-project/docling):

```bash
uv run --project backend --locked --group documents \
  python backend/scripts/process_pdf_docling.py --input /path/to/report.pdf
```

This writes `backend/output/report.docling.json`.

**2. Extract the locations to CSV** with one of three scripts:

| Script | Model | Needs |
| --- | --- | --- |
| `extract_locations_gliner2.py` | `fastino/gliner2-base-v1` | Nothing extra |
| `extract_locations_nuextract2.py` | `numind/NuExtract-2.0-2B` | Nothing extra; runs code from the model repository |
| `extract_locations_gpt_oss_lmstudio.py` | `openai/gpt-oss-20b` | [LM Studio](https://lmstudio.ai/) server running with the model loaded |

```bash
uv run --project backend --locked --group documents \
  python backend/scripts/extract_locations_gliner2.py \
  --input-json backend/output/report.docling.json
```

The CSV is saved next to the input file. Run any script with `--help` for its options.

## Configuration

Set these environment variables before starting the app:

| Variable | Purpose |
| --- | --- |
| `EARTH_EXPLORER_NOMINATIM_URL` | Use another Nominatim search endpoint |
| `EARTH_EXPLORER_OPEN_METEO_URL` | Use another Open-Meteo geocoding endpoint |
| `EARTH_EXPLORER_USER_AGENT` | Identify your app to the geocoding providers |
| `EARTH_EXPLORER_MODELS_FILE` | Use another file instead of `models.yaml` |
| `EARTH_EXPLORER_OLLAMA_URL`, `EARTH_EXPLORER_LM_STUDIO_URL` | Look for Ollama or LM Studio at another URL. Leave empty to turn detection off |

## Development

```bash
npm test
```

The tests start the real backend against local stand-ins for the map services and chat models, so they need no internet connection.

<details>
<summary><b>Run the backend on its own</b></summary>

```bash
uv run --project backend --locked uvicorn backend.main:app --host 127.0.0.1 --port 8000

curl -X POST http://127.0.0.1:8000/api/query \
  -H 'Content-Type: application/json' \
  -d '{"action": "geocode", "q": "France"}'
```

The response holds the coordinates, the display name and, when available, a GeoJSON shape.

</details>

<details>
<summary><b>Project layout</b></summary>

| Path | Contents |
| --- | --- |
| `main.js`, `preload.js` | Electron window, security rules and IPC |
| `backend-process.js` | Starts, monitors and calls the Python service |
| `index.html`, `boot.js`, `app.js`, `styles.css` | Globe and chat interface |
| `commands.js` | The list of chat commands and the input parser |
| `layout.js` | The views and the chat divider |
| `model-panel.js` | The Models view |
| `backend/main.py` | Local API and geocoding |
| `backend/models.py` | Chat models and `models.yaml` |
| `backend/scripts/` | PDF and location extraction tools |
| `framing.js` | Decides what the camera shows for each place |
| `tests/` | Automated tests |

</details>

## Credits

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Globe by [CesiumJS](https://cesium.com/platform/cesiumjs/). Search by [Nominatim](https://nominatim.org/) and [Open-Meteo](https://open-meteo.com/). The public services have usage policies ([tiles](https://operations.osmfoundation.org/policies/tiles/), [Nominatim](https://operations.osmfoundation.org/policies/nominatim/)), so use your own endpoints for heavy traffic.
