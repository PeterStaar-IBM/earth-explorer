# 🌍 Earth Explorer

**Type a place name and fly there.** Earth Explorer is a desktop 3D globe that takes you from orbit to street level, and highlights countries, cities and rivers along the way.

![Earth Explorer after searching for Switzerland, with the country highlighted](docs/switzerland.jpg)

- **Fly by typing:** `show me Paris`, `go to Mount Everest`, or just `Switzerland`
- **Use commands:** type `/` to see them all
- **See shapes, not just pins:** borders and rivers are drawn on the globe when OpenStreetMap has them
- **Zoom all the way in:** OpenStreetMap detail from the whole planet down to single streets
- **No API keys:** it works with free, public map services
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
| `/help` | List the commands |
| `/bye` | Close the app and its backend (also `/quit`, `/exit`) |

Suggestions appear as you type: use the arrow keys to choose and Tab to complete.

## How it works

```mermaid
flowchart LR
    UI["Globe and chat<br/>(CesiumJS)"] -->|IPC| Main["Electron main process"]
    Main -->|"localhost + token"| API["Geocoding service<br/>(FastAPI)"]
    API --> Nominatim
    API -.->|fallback| OpenMeteo["Open-Meteo"]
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

## Development

```bash
npm test
```

The tests check the commands and camera framing, and start the real backend against local stand-ins for the map services, so they need no internet connection.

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
| `backend/main.py` | Geocoding service |
| `backend/scripts/` | PDF and location extraction tools |
| `framing.js` | Decides what the camera shows for each place |
| `tests/` | Backend smoke test and command and framing tests |

</details>

## Credits

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Globe by [CesiumJS](https://cesium.com/platform/cesiumjs/). Search by [Nominatim](https://nominatim.org/) and [Open-Meteo](https://open-meteo.com/). The public services have usage policies ([tiles](https://operations.osmfoundation.org/policies/tiles/), [Nominatim](https://operations.osmfoundation.org/policies/nominatim/)), so use your own endpoints for heavy traffic.
