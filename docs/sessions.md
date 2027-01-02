# Session logs

Each session is saved as its own file in `.local/sessions/`, such as `2026-12-17_06-11-31.jsonl`. The name is the local time of its first entry. Type `/sessions` to see them, latest first and 50 at a time, and click one to see what happened, step by step. **Continue** opens the session again, without repeating its searches.

The files stay on your computer, and Git ignores them. The app never deletes them. A session without a question or a place doesn't get a file.

## How a line is written

The Electron app sends each entry to the backend (`src/frontend/main/session-log.js`, one queue for each session). The backend (`src/backend/earth_explorer/sessions.py`) writes, in this order:

1. **The data file** of the entry, if it has large data: a new file in `<name>.data/`, never over an old one.
2. **The line**, then `fsync`: the entry is on the disk before the app goes on.
3. **The index** in the catalogue, in one transaction (see [database.md](database.md#sessions)).

The answer goes back to the app only after the index. Each request has an id; a request that is sent again (after a time-out) is written once.

The index reads the log from the end of what it has read before (`indexed_bytes`), so it always agrees with the file, also when a transaction failed. At start, it catches up with each log. If the app stopped in the middle of a line, that cut-off line is moved to a file such as `2026-12-17_06-11-31.jsonl.damaged-1`, and the log ends at the last whole line.

**Held entries.** What happens by itself at the start of a session, such as the system prompt or loading the model, is held in memory. It is written before the first entry of your own, so a session that you never use gets no file.

At quit, the app waits for the writes of its sessions, for at most 3 seconds, before it stops the backend.

## Entries

Each line is one JSON object with `time` (UTC, ISO 8601) and `type`:

| Type | Contents |
| --- | --- |
| `session` | The session's UUID in `id`. Always the first entry. Logs from before December 2026 don't have it |
| `user` | What you typed, in `text` |
| `system` | The system prompt and the tools that the model gets. Saved when a model is chosen or the app starts, and again only when they change |
| `model_load`, `warm_up` | Ollama loaded the model, and the model read the prompt before the first question |
| `screen` | What was open left of the chat when you asked, once for each question: `outcome` (`absent`, `invalid`, `unsupported`, `missing`, `partial`, `resolved`, or `failed` when it could not be described: the question goes on without a note), and when known `view`, `mode`, `status`, the references that were found in `subject`, and the `note` that the model got. A payload that was rejected is never saved, only a fixed `reason` |
| `metadata` | At the end of an answer that changed titles or metadata: how many documents were `saved`, and how many `not_saved`, such as in an answer that also prepared a job |
| `model_request` | A request to the model. The complete request is in `data` |
| `thinking`, `answer` | What the model thought and wrote, as separate entries in the order they arrived |
| `model_response` | The end of the model's reply: the reason, whether its end arrived (`ended`), the duration and, if the server says so, the tokens used |
| `tool_call` | A tool that the model used, with its parameters |
| `api_request`, `api_response` | A request to a service such as Overpass, and the response exactly as it arrived, also for failed attempts |
| `api_cached` | A place that was already looked up, so no request was needed |
| `tool_result` | The result that the model got from the tool |
| `agent_request`, `agent_response`, `agent_tool_call`, `agent_tool_result` | The steps of an `agent` that another agent asked, between the `tool_call` and the `tool_result` of `ask_agent`. A request has its `model` and `url`, and not its whole text. `agent_history`, `agent_stopped` and `agent_incomplete` say that it left out steps, reached its last one, or broke off |
| `finished` | The end of the answer in `status`: `complete`, `incomplete` (the reply broke off, with the reason in `error`), `stopped` or `failed`, with the duration, the `agent` and its `model`. A whole answer also has its `destination`, the server that it came from, and in `references` the tables and documents that its tools worked with. Only a complete answer is given to the model again |
| `agent` | Another agent was chosen for the next questions |
| `incomplete` | Why a reply broke off, in `reason`, and how many of its tool `calls` did not run |
| `place` | A place shown on the globe, with its coordinates |
| `asset` | A table or document that was created, updated, reused or shown, with its `id`, `version` and `action` |
| `circle` | A circle drawn on the globe |
| `shapes` | What was placed on a map in a document, drawn on the globe: the `document` and `picture`, and its `features` with their positions |
| `navigation`, `navigation_result` | A view that a tool asked to open, with an `id`, and what became of it: `opened`, `deferred` (you got a button, with the `reason`), `failed` or `superseded`. It is not opened again with the session |
| `markers` | Results shown on the globe, with their source and number, and the assets they are in |
| `clear` | The map was cleared |
| `app` | Other messages from the app |

A question can take several steps, so `model_request` to `tool_result` can repeat. `model` and `tool` entries are from older sessions, which have less detail.

For example:

```json
{"time":"2026-12-25T09:47:16.522Z","type":"session","id":"71b936b4-5794-4f02-ab38-3ffb7fd51da9"}
{"time":"2026-12-25T09:47:28.101Z","type":"user","text":"/go Livigno"}
{"time":"2026-12-25T09:47:29.160Z","type":"place","name":"Livigno, Sondrio, Lombardy, Italy","lat":46.5381734,"lon":10.1359928,"data":"2.json.gz"}
```

## Large data

Large data is saved next to the log, in a folder such as `2026-12-17_06-11-31.data/`, as `<n>.json.gz`: complete model requests, API responses over 10,000 bytes, and the shapes of highlighted places. The `data` field of the entry has the file name. The map of a saved session needs this folder, and the assets that it used.

A search with many results can take several megabytes.

## What is not saved

API keys are not saved. Map tiles and the status checks in `/services` are not logged.

## Sessions of jobs

A job that asks a model about documents works on each document as an agent with a session of its own. Each has a UUID and one file: `.local/sessions/jobs/<UUID of the job>/<UUID of the session>.jsonl`. In Jobs, open the job and open **Session** under a document. **Resume** and **Retry** go on in the same file. `/sessions` doesn't list these files, as a job can have thousands.

The backend writes them (`src/backend/earth_explorer/job_sessions.py`): a request before it is sent, and an answer as soon as it is there. They have the text of your documents that was sent, and never the key of a server. The app never deletes them. Jobs from before 29 December 2026 have none.

| Type | Contents |
| --- | --- |
| `session` | Always first: the UUID in `id`, the `job`, its `number` and the `ordinal` of the document in it, the `document` with its version, its `title`, and the `operation` with its `options`. Also who asked (`requester`), whose kind of work it is (`specialization`) and the `models` by part |
| `attempt` | The app starts to work on the document. Another one follows after Resume, Retry, or a wait |
| `step` | A step starts, such as one part of a list of references |
| `request` | The complete request in `body`, with all messages. Of an image it has only the name and the SHA-256. `call` is its number in the catalogue, and `repair` says whether it asks again after an answer that could not be used |
| `answer` | The answer as it came in `text`, the `thinking` if the server gives it apart, how it ended, the seconds and the tokens |
| `check` | Whether the answer could be used (`usable`), and else the `reason` that the model got |
| `no_answer` | A request that failed or was stopped: `outcome`, `code`, the `status` of the server and what it said in `body` |
| `step_result` | What was kept of the step in `result`, or why it failed |
| `finished` | The end of the attempt: `done`, `failed`, `stopped`, or `again` when it is tried again later |

A task that an agent does by itself has one session too, with these entries besides:

| Type | Content |
| --- | --- |
| `tool` | A tool that the model called: its `name`, the `arguments` as the model gave them, whether it `worked`, and the `result` |
| `lookup` | A request to a service: the `service`, what was `asked`, the `outcome` and the `status` |
| `made` | The `table` that it made, with the number of places in each of the `regions` |

What its searches found is next to the session, in a folder with the same name: `r1.parquet`, `r2.parquet` and so on, and `saved.parquet` for the table that you gave. They are in no list of the app.
