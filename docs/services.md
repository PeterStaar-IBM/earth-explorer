# Services and settings

A **service** is an online source that the app uses. A **tool** is something a chat model can do, often with a service. You can turn each of them on or off, and a model only gets the tools that are on.

Type `/services` to see whether each service works, or to use another URL:

| Service | Id in `services.yaml` | Used for |
| --- | --- | --- |
| OpenStreetMap tiles | `map_tiles` | The map. Always on |
| Nominatim | `nominatim` | Finding places, borders and rivers by name |
| Open-Meteo | `open_meteo` | Finding places when Nominatim can't |
| Overpass | `overpass` | Finding everything of one kind in an area |
| Wikidata | `wikidata` | Finding notable things of one kind, regions that Nominatim doesn't know, and SPARQL queries |
| Web search | `web_search` | Searching the web. See [web search](#web-search) |
| Web pages | `web_pages` | Reading the pages that you or a model ask for, and converting them with Docling |

Changes are saved in `.local/config/services.yaml`, which Git ignores. See [`config/services.example.yaml`](config/services.example.yaml).

## Web search

Searching the whole web needs a key or a server of your own. Choose one in `/services` with **Change URL**:

| Search | URL | Key |
| --- | --- | --- |
| Wikipedia (default) | `https://en.wikipedia.org/w/api.php` | None. Searches only Wikipedia |
| [Brave Search API](https://brave.com/search/api/) | `https://api.search.brave.com/res/v1/web/search` | Yes, with **Add key**. It has a free plan |
| [SearXNG](https://docs.searxng.org/) | Your server, such as `http://localhost:8888/search` | No. JSON must be turned on in its settings |

The key is saved in `.local/config/services.yaml` and never shown. You can also write `api_key: ${MY_VARIABLE}` there, or set `EARTH_EXPLORER_WEB_SEARCH_KEY`.

## Keys

- Keys are saved in `.local/config/`, which only you can read, and never shown in the app or written to a session log.
- To keep a key out of the file, write `api_key: ${MY_VARIABLE}`: the app reads the environment variable.
- Never commit the files in `.local/config/`. Git ignores `models.yaml` and `services.yaml` in any folder.

## Environment variables

Set these environment variables before starting the app:

| Variable | Purpose |
| --- | --- |
| `EARTH_EXPLORER_NOMINATIM_URL` | Use another Nominatim search endpoint |
| `EARTH_EXPLORER_OPEN_METEO_URL` | Use another Open-Meteo geocoding endpoint |
| `EARTH_EXPLORER_OVERPASS_URL`, `EARTH_EXPLORER_WIKIDATA_URL` | Use another Overpass or Wikidata endpoint |
| `EARTH_EXPLORER_WEB_SEARCH_URL`, `EARTH_EXPLORER_WEB_SEARCH_KEY` | Use another web search, and its key |
| `EARTH_EXPLORER_USER_AGENT` | Identify your app to the online services |
| `EARTH_EXPLORER_HOME` | Keep all data (settings, tables, documents, sessions) in another folder instead of `.local/`. An absolute path |
| `EARTH_EXPLORER_OLLAMA_URL`, `EARTH_EXPLORER_LM_STUDIO_URL` | Look for Ollama or LM Studio at another URL. Leave empty to turn detection off |

The public services have usage policies ([tiles](https://operations.osmfoundation.org/policies/tiles/), [Nominatim](https://operations.osmfoundation.org/policies/nominatim/)). The backend sends at most one request a second to Nominatim and remembers places for 30 days. For heavy use, run your own services and set their addresses.

A test checks that every service is in this document (`tests/backend/test_docs.py`).
