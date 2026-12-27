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
| Docling in the app | `docling_app` | Converting the documents that you add to the library, on this computer. Its line says whether it reads PDFs and images too (with `npm run setup -- --pdf`) |
| Docling Serve | `docling_serve` | Converting documents on a [Docling Serve](https://github.com/docling-project/docling-serve) server. **Off** until you turn it on. See [Docling Serve](#docling-serve) |

Changes are saved in `.local/config/services.yaml`, which Git ignores. See [`config/services.example.yaml`](config/services.example.yaml).

## Web search

Searching the whole web needs a key or a server of your own. Choose one in `/services` with **Change URL**:

| Search | URL | Key |
| --- | --- | --- |
| Wikipedia (default) | `https://en.wikipedia.org/w/api.php` | None. Searches only Wikipedia |
| [Brave Search API](https://brave.com/search/api/) | `https://api.search.brave.com/res/v1/web/search` | Yes, with **Add key**. It has a free plan |
| [SearXNG](https://docs.searxng.org/) | Your server, such as `http://localhost:8888/search` | No. JSON must be turned on in its settings |

The key is saved in `.local/config/services.yaml` and never shown. You can also write `api_key: ${MY_VARIABLE}` there, or set `EARTH_EXPLORER_WEB_SEARCH_KEY`.

## Docling Serve

[Docling Serve](https://github.com/docling-project/docling-serve) converts documents on a server: on this computer (the default address is `http://localhost:5001`), or on another one.

- **Which files go to it:** PDFs and images when Docling's models are not installed, formats that only it reads (old Office files, XBRL, audio and video, iWork), the text formats when **Docling in the app** is off, and everything with `/library add … --via service` or `/library reconvert … --via service`. With `--via app`, nothing goes to it.
- **The overview names the server** before you click Start, such as "with Docling Serve on this computer". The job keeps that address, and Start approves it: if `/services` has another address when a file is due, the file is not sent, and it needs review ("Docling Serve's address changed after the overview…"). Add it again to send it to the new address. A job that was planned before the app kept this address (migration 10) has no approved address: it sends nothing, and its files need review. Retry does not approve an address: only a new overview does.
- **What is sent is a checked copy.** Just before a file goes to the server, the app copies it and checks that the copy has the SHA-256 that the scan found. A file that changed after the scan is never sent: it needs review.
- **A server that is not on this computer** needs an address with `https://` and your approval: `/services` says "Files are sent to this server" and shows **Approve this server**. The approval is for that address only, and is saved in `services.yaml` under `approved`. A model's `read_webpage` never sends a PDF to Docling Serve.
- **Its key** goes in the `X-Api-Key` header. Add it with **Add key**, or set `EARTH_EXPLORER_DOCLING_SERVE_KEY`. Each service has its own key: the key of the web search is never sent to Docling Serve.
- **A restart usually doesn't send a file twice:** the job saves the server's task id as soon as the server takes the file, and after a restart it asks for that task again. If the server forgot the task, such as after its own restart, the file is sent once more. If the app stopped in the short time between the upload and the save of the task id, the server may have the file, but Docling Serve has no way to find a task by its file. So the app marks each upload before it starts, and such a file needs review ("The app stopped while it sent this file…"): only **Retry** sends it again.
- **A server that doesn't answer** during a job: its files wait and are tried again, 3 times, then they fail. The other files go on. At most 4 files are on the server at the same time.
- Each version records the converter, the server's Docling version and its address, so you can convert such documents again with `/library reconvert`.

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
| `EARTH_EXPLORER_DOCLING_SERVE_URL`, `EARTH_EXPLORER_DOCLING_SERVE_KEY` | Use Docling Serve at another address, and its key |
| `EARTH_EXPLORER_USER_AGENT` | Identify your app to the online services |
| `EARTH_EXPLORER_HOME` | Keep all data (settings, tables, documents, sessions) in another folder instead of `.local/`. An absolute path |
| `EARTH_EXPLORER_OLLAMA_URL`, `EARTH_EXPLORER_LM_STUDIO_URL` | Look for Ollama or LM Studio at another URL. Leave empty to turn detection off |

The public services have usage policies ([tiles](https://operations.osmfoundation.org/policies/tiles/), [Nominatim](https://operations.osmfoundation.org/policies/nominatim/)). The backend sends at most one request a second to Nominatim and remembers places for 30 days. For heavy use, run your own services and set their addresses.

A test checks that every service is in this document (`tests/backend/test_docs.py`).
