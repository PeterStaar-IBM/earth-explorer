# Development

## Tests

```bash
npm test
```

This runs all tests with `node --test`:

| Folder | What it tests |
| --- | --- |
| `tests/frontend/` | The window code (commands, charts, tables, the session log adapter, …), without Electron |
| `tests/integration/` | The real backend, against local stand-ins for the map services, the web and the chat models. No internet needed |
| `tests/backend/` | The backend in Python (`unittest`): the catalogue, crashes at each step of a save, the session logs, the pages, and these documents. `python.test.js` runs them |

To run only the Python tests:

```bash
uv run --project src/backend --no-sync python -B -m unittest discover -s tests/backend
```

The tests use a new data home in a temporary folder; they never touch `.local/`.

### The documentation tests

`tests/backend/test_docs.py` and `tests/frontend/docs.test.js` fail when the code has something that the documents don't have:

| Code | Must be in |
| --- | --- |
| Every table and column of the catalogue and the cache | [database.md](database.md) |
| Every HTTP route, and every IPC channel of `main.js` | [api.md](api.md) |
| Every command of `commands.js` | [commands.md](commands.md) |
| Every tool of `tools.py` | [tools.md](tools.md) |
| Every service, and every `EARTH_EXPLORER_…` variable | [services.md](services.md) (the test variables here) |
| Every file of `src/` | [code.md](code.md) |

They check names, not meanings: the reasons and the recovery steps are written by hand.

### A new DocLang or Docling

The places in a document (`document_index.py`) are what saved evidence points to, so a new version of DocLang or Docling must find the same ones. Before the update, save what the app reads in your own documents, and after it compare:

```bash
uv run --project src/backend --no-sync python src/scripts/check-doclang.py --save before.json
uv run --project src/backend --no-sync python src/scripts/check-doclang.py --compare before.json
```

It only reads the library. With 123 documents it takes about a minute. When something differs that is no mistake, raise `REVISION` in `document_index.py`; evidence of before is then shown as one to check again.

DocLang comes from its pull request [#189](https://github.com/doclang-project/doclang/pull/189), at the commit in `uv.lock`, and `npm run setup` compiles it. To take a newer commit of the pull request:

```bash
uv lock --project src/backend --upgrade-package doclang
```

The code calls DocLang's native API directly, as its [guide for Python](https://github.com/doclang-project/doclang/blob/5c3b247f2a127e8cb65c5e421ac0534a87d6041e/docs/api/native-py-api.md) shows. Open an archive with `read_dclx` of `doclang_io.py`, which has the limits of the app.

## The documentation site

`docs/` is also a website, built with [MkDocs Material](https://squidfunk.github.io/mkdocs-material/) from `mkdocs.yml`. To build it and look at it on your computer:

```bash
uvx --from mkdocs-material==9.8.3 mkdocs serve
```

`.github/workflows/docs.yml` builds it on every push and pull request, and stops on a broken link or anchor. From `main`, it publishes the site to GitHub Pages: <https://peterstaar-ibm.github.io/earth-explorer/>. A new document must also go into `nav` in `mkdocs.yml`; a test checks that.

## Run the backend on its own

```bash
cd src/backend
uv run --locked uvicorn earth_explorer.main:app --host 127.0.0.1 --port 8000

curl -X POST http://127.0.0.1:8000/api/query \
  -H 'Content-Type: application/json' \
  -d '{"action": "geocode", "q": "France"}'
```

Without `EARTH_EXPLORER_BACKEND_TOKEN`, it needs no token. It uses the same data home as the app, so close the app first, or set `EARTH_EXPLORER_HOME` to another folder.

| Variable | For |
| --- | --- |
| `EARTH_EXPLORER_BACKEND_TOKEN` | The token that every request must send. The app sets it |
| `EARTH_EXPLORER_TEST_LOCAL_PAGES` | `1` lets the backend read web pages on `127.0.0.1`. Only for the tests |

## Look inside the app

Start it with a debugging port, and connect Chrome DevTools to `http://127.0.0.1:9333`:

```bash
./launch.sh --remote-debugging-port=9333 --remote-allow-origins=http://127.0.0.1
```

With `EARTH_EXPLORER_HOME` set to a test folder, it runs beside your normal app.

## Add a migration

1. Add a file `src/backend/earth_explorer/store/migrations/NNNN_name.sql`, with the next number. Use `STRICT` tables, and comment each column whose meaning isn't clear from its name.
2. **Never change a migration that is in a release.** The backend stops if an applied file changed. Fix a mistake with a new migration.
3. Add the new tables and columns to [database.md](database.md). The documentation test fails until you do.
4. Add a test in `tests/backend/` that uses the new tables.

The backend applies the new file at start, after a backup of the catalogue (see [database.md](database.md#migrations)).

## Add a command

1. Add it to `COMMANDS` in `src/frontend/renderer/commands.js`, with its argument and description. `/help` and the suggestions use this list.
   - A command with subcommands has `subcommands` (each with its name, argument and description) instead of an argument, and `defaultSubcommand`, which runs when none is typed. `/sessions` is an example. Parsing, suggestions and `/help` handle subcommands by themselves.
2. Add what it does to `actions` in `src/frontend/renderer/app.js`. For a command with subcommands, the action is an object with one function for each subcommand.
3. Add it, and each subcommand, to [commands.md](commands.md), and a test to `tests/frontend/commands.test.js` if it has an argument or subcommands.

## Add a tool

1. Add a `Tool(...)` to `TOOLS` in `src/backend/earth_explorer/tools.py`: its name, title, summary for `/tools`, description and parameters for the model, the services it needs, and the function that runs it.
2. A tool that fails in a way that the model can fix raises `ToolError` with a sentence for the model.
3. A tool that saves rows uses `AssetStore.add_table`, or `AssetStore.add` for a search, so that the table is in the catalogue. Its result has the reference of the table, so that the chat can link to it and the session log has it.
4. Add it to [tools.md](tools.md), and a test to `tests/integration/tools.test.js` with a stand-in for its service.

## Rules for the data

- Only `paths.py` knows the folders of the data home.
- Only the backend writes the data home. Change the catalogue only with `Catalogue.write`, in one transaction.
- Never write into a version folder after it is published. A change is a new version.
- Never delete: move to the trash.

## The estimate of tokens

The app has no tokenizer. `model_limits.py` counts one token for three bytes of text, one for each digit and for what separates digits, 4 around each message and 3,300 for an image (1,600 by 1,600 pixels in patches of 28). 10% of the context stays free. These are assumptions to start with. From the first longer reply on, the count of the server corrects them for that model, within 0.4 and 3 times, until the app closes or its server changes.

`src/scripts/check-token-estimate.py` compares the estimate with a model of yours. On 1 January 2027, estimate divided by tokens:

| Sample | granite-4.1-3b (LM Studio) | nuextract-2.0-2b (LM Studio) | minimind-3 (Ollama 0.40.21) |
| --- | --- | --- | --- |
| English text | 1.56 | 1.45 | 0.97 |
| Chinese text | 0.85 | 1.56 | 1.06 |
| Russian text | 1.22 | 1.47 | 0.59 |
| Table of numbers | 1.59 | 0.99 | 0.96 |
| System prompt of General | 1.36 | 1.39 | 1.05 |
| Tool definitions | 1.27 | 1.28 | too long for its context of 8,192 |

So the real count can be higher than the estimate, and as low as 0.63 of it (1 / 1.59). That is why an estimate alone never stops a request: one is only held back when half of the estimate, or 0.9 of a corrected one, does not fit. A server that doesn't count gets the uncorrected estimate. What an image counts for was not measured.

## The agents side by side

`src/scripts/check-agent-profiles.py` asks each agent the same seven questions about a made-up document and table, each as its own conversation, with one model server and no other address. On 1 January 2027, with models in LM Studio loaded with a context of 24,000, one run each:

| Agent | Tools | Definitions | granite-4.1-3b: done, tokens in, time | granite-4.1-8b: done, tokens in, time |
| --- | --- | --- | --- | --- |
| General | 25 | 29,684 bytes | 3 of 7, 241,259, 24 s | 5 of 7, 222,079, 45 s |
| Documents | 11 | 15,898 bytes | 2 of 5, 147,293, 18 s | 3 of 5, 201,255, 60 s |
| Maps | 17 | 17,327 bytes | 4 of 5, 135,699, 17 s | 4 of 5, 123,768, 30 s |

"Done" counts only questions that the agent has tools for. The models are small, and one run says little about how good an agent is: in an earlier run General did 4 of 7 with both, and Documents used 131,354 tokens with the larger model. What holds in each run is that Documents and Maps send about half of the definitions, and fewer tokens in all than General. No call of a tool that wasn't offered did anything. Most failed calls gave the name of a table where its ID is needed; the answers to those now say where the ID is.

## Windows that fit in a model

An operation that reads a document in windows can have smaller ones for a model with little room: `windows` of its `Operation` has the sizes in characters, from the usual one down, and a stage with `least_output` says how little room the answer about a small window needs. The scan makes the requests of a document with the first size, and with the next one while any does not fit. Each step keeps its window and its room in the catalogue, so Resume and Retry do the same work as the overview said.

| Operation | Smaller windows | Checked with |
| --- | --- | --- |
| `extract`, `gather_metrics` | 8,000, 5,000 and 3,000 characters instead of 12,000 | The same rows and places from each size (`test_window_fit.py`) |
| `summarize` | The same, only for reading. Combining, writing and checking stay as they are | `test_window_fit.py` |
| `extract_metadata` | References: 6,000, 4,000 and 2,500 instead of 9,000, with the same overlap | The same references from each size, also when an entry crosses a border (`test_extract_metadata.py`) |
| `repair_headings` | None: its plan needs all headings at once. A document that is too long for the model is said before Start | `test_analysis_plan.py` |
| The others | None: they read a part of fixed size, one picture or one table | |

These tests use a model that is made up and finds everything. Whether a real model finds as much in small windows was not measured.

## Background tasks of an agent

`agent_tasks.py` says what an agent can do by itself. On 1 January 2027 the first one, `compare_regions` by Maps, was compared with the same search written by hand: `power=plant` with `plant:source=geothermal` in Iceland and Italy, through the same job. The model was gpt-oss-20b in LM Studio, on a Mac with 64 GB.

| | By hand | Agent, public servers | Agent, local copy of the map |
| --- | --- | --- | --- |
| Runs that made the table | 1 of 1 | 1 of 2 | 3 of 3 |
| Places in Iceland and Italy | 11 and 24 | 11 and 24 | 11 and 24, each time |
| With a link and a position | all 35 | all 35 | all 35 |
| Requests to the model | 0 | 12 | 5, 7 and 16 |
| Lookups | 4 | 12 | 6, 6 and 15 |
| Time | 2 s | 95 s, of which 61 s waiting for Overpass | 10, 14 and 40 s |
| Tokens | 0 | 23,251 | 6,703 to 34,141, on this computer |

- The copy had all power plants of Iceland, but of Italy only the 24 geothermal ones, so a broad search there was easier than in reality.
- A first run, before these numbers, used all 16 requests on guessed tags and made no table. Since then a search says which tags its places have, SQL can use the names of the tables, and each answer says how many requests are left.
- In the run that failed, Overpass turned requests away and then refused connections. The agent made no table, and didn't say that there were no plants, but it used up its requests. Since then a service that doesn't answer two searches in a row stops the job, and Resume goes on with what is left.
- **What it is for:** somebody who knows the tags is faster by hand. The agent finds the tags, and gives the same places with the same sources. One question and one small model are no proof for other questions. That was enough to add a second executor with a table as its source, which needs no lookups, and not more tasks.

### Which agent a model chooses

With a saved table, General and Maps can both do it. `test_agent_choice.py` checks the whole way from the chat to the table with a made-up model. These are real models on 1 January 2027, with a local copy of the map. No question named an agent. gpt-oss-20b got each question 5 times, with small changes of the descriptions after the first 2; Qwen 3.6 35B A3B got each once.

| The question | Right | gpt-oss-20b | Qwen 3.6 |
| --- | --- | --- | --- |
| How many does my table have in each region? | General | 2 of 5. 2 chose Maps, 1 answered without a job | 1 of 1 |
| Check my table against the map, and add what it misses | Maps | 5 of 5 | 1 of 1 |
| Compare with my table, look nothing up | General | 5 of 5 | 1 of 1 |
| Compare the regions. I have this table | Either, or ask | 1 General, 4 Maps, 1 of these without the table. It never asked | Maps |
| Compare the regions, without a table | Maps, the only one | 5 of 5 | 1 of 1 |

- **A wrong choice costs lookups and time,** and nothing else: on the first question General took 2 requests, no lookups, 2,382 tokens and 8 s, and Maps 8 requests, 8 lookups, 14,014 tokens and 36 s. With Maps as the only agent, each such question would cost that. The overview shows the choice before Start.
- **A table that was to be checked was left out.** Maps once made its table from the map alone. Since then the app refuses a result in which a region misses the saved table or the map. After that Qwen and gpt-oss both gave 12 places in Iceland and 24 in Italy, and found 8 of 9 and 15 of 15 places of the table on the map. The ninth was made up for this test.
- **Too much was counted.** gpt-oss once took all 111 power plants of Iceland for geothermal ones. The app can't know that, so it now says under the numbers what was counted.
- These are few runs of one kind of question. That is why there are no more tasks or agents to choose from yet.
