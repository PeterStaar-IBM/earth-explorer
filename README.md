# 🌍 Earth Explorer

**Type a place name and fly there.** Earth Explorer is a desktop 3D globe that takes you from orbit to street level, and highlights countries, cities and rivers along the way.

![Earth Explorer after searching for Switzerland, with the country highlighted](docs/images/switzerland.jpg)

- **Fly by typing:** `show me Paris`, `go to Mount Everest`, or just `Switzerland`
- **Use commands:** type `/` to see them all
- **See shapes, not just pins:** borders and rivers are drawn on the globe when OpenStreetMap has them
- **Zoom all the way in:** OpenStreetMap detail from the whole planet down to single streets
- **No API keys needed:** maps and search use free, public services
- **Chat with your own model:** optionally connect Ollama, LM Studio or any OpenAI-compatible API
- **Ask for many places at once:** with a model, try `show the airports in Switzerland`
- **Mine PDFs for places:** optional command-line tools extract location names from documents

> [!WARNING]
> **This code depends on four pull requests that are not merged yet.** It is pinned to their branches or commits, so a forced push or a deleted branch upstream breaks `npm run setup`. Once each is merged, move its pin to a release (or the merge commit):
>
> | Pull request | What Earth Explorer needs from it | Pinned in |
> | --- | --- | --- |
> | [docling-project/docling#6042](https://github.com/docling-project/docling/pull/6042) | Flat documents, with the same inline content and section levels in all backends | `src/backend/pyproject.toml` (`docling`, `docling-slim`: branch `fix/flat-document-structure`) |
> | [docling-project/docling-core#1184](https://github.com/docling-project/docling-core/pull/1184) | Notes and paragraphs kept in place when a document is flattened, and the descriptions of tables read from DocLang | `src/backend/pyproject.toml` (`docling-core`: branch `fix/flatten-keep-heading-notes`) |
> | [doclang-project/doclang#189](https://github.com/doclang-project/doclang/pull/189) | The native engine that reads, edits and checks DocLang archives. There are no wheels yet, so setup compiles it | `src/backend/pyproject.toml` (`doclang`: `refs/pull/189/head`, at the commit in `uv.lock`) |
> | [doclang-project/viewer#62](https://github.com/doclang-project/viewer/pull/62) | The `reveal` message, to show a table or picture of a document, and answers to a host on a `file://` page | `src/scripts/fetch-doclang-viewer.sh` (`COMMIT`, branch `host-reveal`) |

## Quick start

You need [Node.js](https://nodejs.org/) 26.14 or a later 26.x release, and [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.13.13 or later. uv takes care of Python for you. Setup also compiles a part in C++: on a Mac, run `xcode-select --install` once.

```bash
git clone https://github.com/PeterStaar-IBM/earth-explorer.git
cd earth-explorer
npm run setup
npm start
```

Maps and search need an internet connection. For PDFs and images in the library, run `npm run setup -- --pdf` once (about 1.2 GB). See [docs/setup.md](docs/setup.md) for more.

**Your data** is in `.local/` in this folder: settings, tables, documents, sessions, and what you deleted. Git ignores it, and only you can read it. See [docs/data.md](docs/data.md).

If you used Earth Explorer before 25 December 2026, close it and run `src/scripts/move-legacy-data.sh`: the app no longer reads the old data. It is moved aside, not deleted.

## What you can do

- **Fly:** type a place name, `show me Paris`, or `/go Mount Everest`. Type `/` for all [commands](docs/commands.md).
- **Ask a chat model:** type `/model` to choose one, then ask *"What is the highest mountain in Switzerland? Show it to me."* The model uses [tools](docs/tools.md) to search and to change the map. See [chat models](docs/guide.md#chat-models).
- **Keep tables:** searches are saved as tables. Type `/assets` to open, edit, chart and query them, or show them on the globe. See [tables](docs/guide.md#tables).
- **Build a library:** type `/library add` with files, folders or addresses; Docling converts them, and their tables can become tables of your own. Put documents in `/collections`. See [library](docs/guide.md#library).
- **Work in sessions:** each session has its own chat and map, and continues after a restart. Type `/sessions` to see what happened, step by step. See [sessions](docs/guide.md#sessions).
- **Choose your services:** type `/services` to see them, and to use your own addresses or a web search key. See [services](docs/services.md).

## Documentation

| | |
| --- | --- |
| Using it | [Setup](docs/setup.md) · [Guide](docs/guide.md) · [Commands](docs/commands.md) · [Tools](docs/tools.md) · [Services and settings](docs/services.md) |
| How it works | [Architecture](docs/architecture.md) · [Data](docs/data.md) · [Database](docs/database.md) · [Session logs](docs/sessions.md) · [API](docs/api.md) · [Code](docs/code.md) |
| Changing it | [Development](docs/development.md): tests, and how to add a migration, a command or a tool |

The documentation is also a website: <https://peterstaar-ibm.github.io/earth-explorer/>.

Run the tests with `npm test`. They need no internet connection.

## Credits

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Globe by [CesiumJS](https://cesium.com/platform/cesiumjs/). Search by [Nominatim](https://nominatim.org/), [Open-Meteo](https://open-meteo.com/), [Overpass](https://overpass-api.de/) and [Wikidata](https://www.wikidata.org/). Molecules and crystals by [PubChem](https://pubchem.ncbi.nlm.nih.gov/), the [Open Materials Database](https://openmaterialsdb.se/), the [Materials Project](https://materialsproject.org/) and [OQMD](https://oqmd.org/), and [RDKit](https://www.rdkit.org/). The public services have usage policies ([tiles](https://operations.osmfoundation.org/policies/tiles/), [Nominatim](https://operations.osmfoundation.org/policies/nominatim/)), so use your own endpoints for heavy traffic.
