# Left-pane context for chat

28 December 2026 · Proposed plan · Earth Explorer

**Recommendation.** Refactor the code that describes the left pane. Keep the chat pipeline, panels, view switching and session model. At send time, every question should carry a small snapshot of the visible view, its subject and any confirmed selection. The model should know the difference between viewing one collection, browsing collections and reading a document that happens to belong to one.

This plan stands alone. [Background document analysis](../planned/2026-12-28-document-analysis-jobs.md) consumes these references but can also work with explicit IDs.

## 1. What happened in session `788a6663-6d3c-4725-bd94-c5425ba39020`

I checked the local session log dated 28 December at 15:54:25 Zurich time and both compressed model requests. Times below are UTC. The screenshot establishes the open collection. The log alone cannot establish which row was clicked.

| Time | Observed evidence |
| --- | --- |
| 14:54:28 | The user entered `/collections`. This is a UI command. |
| 14:59:59 | The user requested extraction of metadata and references from “this collection” as a backend job. The screenshot shows **ocr-models**, UUID `594f977b-0f9f-4a60-954d-68551f7d2840`, 27 documents and zero tables. |
| 15:00:00 | Request 1 contained the system message and the question. No screen note, collection identity or selection was present. There is no `screen` event for this turn. |
| 15:00:05 | `list_collections({})` returned both ocr-models and Oil & Gas papers and reports (18 documents). Request 2 included the call and result. Nothing marked either collection as active. |
| 15:00:09 | The model asked which collection and offered direct work. Its tools included `edit_document_metadata`, `list_jobs` and `propose_job_action`. None could create the requested analysis job. |

The ambiguity was real for the model. Changing the prompt alone cannot recover a missing ID. Fixing scope alone would still leave the model unable to launch this operation.

## 2. Code review

| Priority | Finding | Consequence and remedy |
| --- | --- | --- |
| High | [whatIsOnScreen](../../src/frontend/renderer/app.js#L653) checks CSS visibility and two panel getters. [layout.showView](../../src/frontend/renderer/layout.js#L13) already chooses the active view. [Collection detail](../../src/frontend/renderer/panels/collection-panel.js#L256) stores the full ID in `shown`, clears it on [load](../../src/frontend/renderer/panels/collection-panel.js#L147), and [exports](../../src/frontend/renderer/panels/collection-panel.js#L350) only load and open. | Collections and every other unhandled view return null. Give layout one active view key and panels a uniform way to report what they rendered. |
| High | [screen_note](../../src/backend/earth_explorer/models.py#L94) understands documents and saved tables only. The key `table` doubles as a number within a document and a standalone table reference. A positive part number is accepted without checking existence. | Introduce a tagged, validated representation. Keep legacy decoding at one boundary. |
| High | [Standalone part](../../src/frontend/renderer/panels/library-panel.js#L552) sets `shownPart` before the read finishes. [Reveal](../../src/frontend/renderer/panels/library-panel.js#L526) sends a request into the iframe. The [viewer bridge](../../vendor/doclang-viewer/viewer.js#L1440) returns `revealed.ok` but does not continuously report a user's page or selection. | A failed load can be described as visible. A clicked figure inside the viewer can be missed. Distinguish pending, rendered and unknown. |
| Medium | [Jobs](../../src/frontend/renderer/panels/job-panel.js#L268) sets `opened` before job and item requests finish. [Session switching](../../src/frontend/renderer/app.js#L441) shows the globe. The globe remains laid out while hidden. | Requested IDs, cached panels and existing DOM nodes cannot establish visibility. Commit state alongside the winning render. |
| Preserve | [conversation.ask](../../src/frontend/renderer/conversation.js#L493) already samples once. [Preload](../../src/frontend/main/preload.js#L66), [Electron](../../src/frontend/main/main.js#L99), [backend client](../../src/frontend/main/backend-process.js#L182) and [API](../../src/backend/earth_explorer/main.py#L522) forward `screen`. [models.chat](../../src/backend/earth_explorer/models.py#L903) builds one temporary system prompt and emits a trace. | Preserve this route. No continuous server-side UI state, screenshot capture or transcript reconstruction is necessary. |

## 3. One contract per question

Have `layout.showView(name)` validate the view and update a read-only active key in the same synchronous step as the CSS change. Initialize from the initially visible globe. Register a provider for every `.view` in [index.html](../../src/frontend/renderer/index.html#L18). Each returns a small plain object from the panel's own state. Assemble a fresh, bounded copy for the active session at send time. No DOM scraping. In tests, fail when a new view lacks a provider. In production, an unknown view has no target.

Example payloads for the existing `screen` field follow. Document references use synthetic IDs.

```jsonl
{"v":1,"view":"collections","mode":"detail","status":"ready","collection_id":"594f977b-0f9f-4a60-954d-68551f7d2840"}
{"v":1,"view":"collections","mode":"list","status":"ready"}
{"v":1,"view":"library","mode":"document","status":"ready","document":"12345678_v2","part":{"kind":"picture","number":3,"display":"standalone"}}
{"v":1,"view":"assets","mode":"table","status":"ready","asset":"abcdef01_v1"}
{"v":1,"view":"jobs","mode":"detail","status":"loading"}
```

Use a tagged union with permitted keys per view and mode. Use exact IDs and versions where possible. Validate types, bounds and allowed combinations on the backend. While older clients exist, translate legacy `{document, picture?}`, `{document, table?}` and `{table: reference}` inputs. An invalid versioned shape must never fall through to a different legacy subject.

### Ownership and coverage

| View | Ready state reported by its owner | Boundary |
| --- | --- | --- |
| Collections | List, optional topic filter, or detail with full collection ID. Edit mode may keep its persisted parent. | No draft text. Loading another page keeps the same collection. A list with one row is still a list. |
| Library | List with applied collection and conversion filters, or exact open document version, reading mode and confirmed part. | A filter is scope for “this collection” when explicit. Membership alone never implies a collection. Preserve the historical version. |
| Assets | List with applied filters, or saved table ID and version. Include a bounded applied sort/filter or selection only when supported. | Separate a saved table from a numbered table in a document. Do not attach rows or pending edits. |
| Jobs | Kind filter or displayed job ID, overview revision, item filter and selected item if present. | Obtain safe counts and state from the server. If the revision changed, label it and require fresh review for actions. |
| Globe | Active session's displayed place, visible result asset versions, selected marker or feature, stable camera bounds when available and active layers. | Observe renderer state after success. Omit pending flights, hidden or failed layers and unbounded points. Follow [map display and acknowledgement](../planned/process-geological-maps.md#4-tool-2--show_map_overlay) as layers arrive. |
| Sessions | List or inspected session ID, distinct from the session asking. | Never include another transcript or switch the target session implicitly. |
| Models, Services, Tools | Each reports its own list or detail mode and a safe public identifier when one exists. | Omit credentials, endpoint URLs, paths, test responses, and unsaved form values. |
| Diagnostics | View name only. | No logs or exception text. |

For “these results”, distinguish all matching rows from a page and an explicit selection. A bounded summary is context only. Use a server-resolved filter or selection handle for bulk actions, or ask for scope when no such handle exists. Never silently expand the first screenful to the library.

### Rendering and navigation

1. Track `loading | ready | error` for each replacement. Clear a previous subject on replacement or Back. If the old pane stays visible during loading, report the transition and suppress implicit actions. Quiet refresh and pagination may retain the same displayed subject while it remains visible.
2. Reuse the panels' request counters. Only the winning response may publish a subject. Capture the click's session and document generation for asynchronous callbacks. Ignore stale completions, including those from a hidden iframe. Switching sessions follows the existing return to globe.
3. For an isolated picture or table, commit the part only after successful rendering. Clear on close or failure. For embedded selection, add a versioned viewer event with document generation, page, selection kind, ordinal and clear events. Check origin, source window, generation and bounds. A successful reveal can fall back to a page, so `ok` alone cannot confirm a particular figure. Until the event exists, report the document and only independently confirmed details. Update the viewer through the project's vendor workflow.
4. Freeze the snapshot for every model step of this turn. A later navigation affects the next question. Tool results describe any changes made during this turn. A restored conversation samples the live view again. No old screen note becomes a user message or a global field on the shared toolbox.

## 4. Resolve references before prompting

Move normalization, lookup and formatting into a small backend module. Keep `models.screen_note` as a compatibility wrapper during rollout. Produce both a typed resolved scope for tools and a compact prompt note from the same object. Pass the scope explicitly per invocation, never by parsing the note.

- Resolve collection IDs by exact live UUID and use [CollectionStore.described](../../src/backend/earth_explorer/collection_store.py#L118) for authoritative counts and name. Avoid the name-first ambiguity in [row](../../src/backend/earth_explorer/collection_store.py#L97) for typed IDs. Only include the fields needed. Never send the description document or the full member list.
- Resolve the precise asset kind and version, preserve `version_title`, and validate page and part against that version. Prefer stored counts or a cached index. If a part cannot be verified, retain only the verified parent. No fallback to the latest version, similarly named asset or first match.
- Reuse [job_for_model](../../src/backend/earth_explorer/tools.py#L1627) for job facts. Bound prompt size, quote names as untrusted data, remove control characters and exclude raw UI content. Keep the same limits in the trace. The [session recorder](../../src/frontend/main/session-recorder.js#L43) also saves model requests, so redact before prompt assembly.
- Give explicit user IDs or names priority. Otherwise resolve “this” to the confirmed subject of the appropriate kind. For a loading, missing, deleted or ambiguous target, explain what is missing or ask. No implicit writes from screen context. Check again at action time.
- Log the normalized view, mode, status, safe reference and resolution outcome as a `screen` event. Distinguish absent, invalid and unsupported payloads for debugging without logging raw rejected data. Preserve old sessions.

Expected meaning of the first request in the reported case

> The user is viewing collection “ocr-models” (collection_id 594f977b-0f9f-4a60-954d-68551f7d2840, 27 documents, 0 tables). “This collection” refers to that ID. Use it directly unless the user names a different target.

## 5. Delivery and verification

1. **Reproduce and fix collection detail first.** Add a failing renderer test and a fake-model integration test with two synthetic collections. Implement the active key, provider interface, collection and legacy document/table support, resolver and trace. Verify the very first outgoing request names only the intended collection. Go Back and verify its ID is absent from the next screen note.
2. **Cover every view.** Add the provider coverage test, job detail and all list/filter modes, globe, sessions and safe settings views. Exercise a failed load, reversed responses, edit/cancel, pagination, deleted target, simultaneous sessions and switching during a multi-step call. Confirm a sentinel API key and draft never appear in requests or events.
3. **Confirm fine selections.** Test the viewer protocol with an old viewer and one sending new events. Test reveal fallback, manual selection, deselection, part failure, stale events and map visibility acknowledgements. Extend [existing backend tests](../../tests/backend/test_library_more.py#L250) and [chat integration tests](../../tests/integration/documents.test.js#L232). Preserve historical-version and invalid-input coverage.
4. **Acceptance in Electron.** With a scratch library open the second of two collections by clicking, issue the original question, inspect request 1 and the trace, navigate during the call, then ask again. Repeat via slash command and a collection chip. Verify both transport and actual model behavior separately. A model may still ask unnecessarily even with a correct request. With the companion plan installed, the proposed job targets the selected collection and no other.

Document the payload and limits in the API and session guides. Keep local logs, screenshots, files and private content out of fixtures.

## 6. Claude's review · 28 December 2026

### 6.1 What I verified

Every code link in §2 is accurate. `layout.showView` toggles CSS only and records no active view. The collection panel keeps `shown` in a closure and exports only `load` and `open`. `openJob` sets `opened` before its requests finish. `goToPage` posts a reveal and gets no selection back. `CollectionStore.row` tries the name before the ID. `screen_note` knows documents and saved tables only. The route preload → Electron → backend client → `/api/chat` → `models.chat` forwards `screen` unchanged. The snapshot is already taken once per question (`conversation.js:493`) and the note built once per turn (`models.py:903`).

The diagnosis holds: request 1 carried no screen context, so no prompt change could have recovered the collection.

### 6.2 Gaps and decisions

| # | Gap | Decision |
| --- | --- | --- |
| 1 | §5 starts with a failing renderer test, but the frontend tests cover only pure exported helpers. Panel state (`shown`, `opened`, `shownPart`) lives in closures. Only `job-card.test.js` fakes `document`. | Each panel keeps its displayed subject in a small pure reporter, testable without a DOM. A coverage test reads the `.view` ids from `index.html` and fails when one has no provider. No jsdom. *Revised in §10: the reporter is a pure function of the state the panel draws from.* |
| 2 | The embedded-selection event needs a viewer change. `vendor/` is ignored by Git and fetched at a fixed commit by `src/scripts/fetch-doclang-viewer.sh`, so this is an upstream change and a commit bump. | Deferred to a follow-up plan. This plan reports the document and an isolated part only after it rendered. |
| 3 | The globe row depends on [map display and acknowledgement](../planned/process-geological-maps.md#4-tool-2--show_map_overlay), which is not built. | The globe reports what exists today: displayed place, visible result assets, selected marker. Layers come with the map plan. |
| 4 | “Pass the scope explicitly per invocation”: `Toolbox.run(name, arguments, notify)` has no such parameter, and no tool in this plan consumes it. | Add an optional `scope` to `Toolbox.run`, resolved from the same object as the note. No tool reads it yet; the [analysis jobs plan](../planned/2026-12-28-document-analysis-jobs.md) is its first consumer. Existing write tools never act on screen scope. *Revised in §10: no change to `Toolbox.run` in this plan.* |
| 5 | Legacy translation “while older clients exist”: renderer and backend ship together, nothing else calls `/api/chat`, and restored sessions sample the live view again. Only two tests send the old shape. | Drop the legacy shapes. Migrate `tests/integration/documents.test.js` and `tests/backend/test_library_more.py` to the versioned payload. One shape, one code path. *Revised in §10: the backend accepts both shapes in step 1; step 2 removes the old one.* |
| 6 | §4 spells out the note for collection detail only. Without the others the model still cannot tell browsing collections from viewing one. | Write the note for every view and mode, including the collections list (“browsing, none selected”), a library filtered by collection, and loading or error (“say what is missing”). Tested as text. |

### 6.3 Smaller points

- Models, Services, Tools and Diagnostics report view and mode only. The effort goes into collections, library, assets and jobs.
- Jobs report job, revision and selected item. Requiring a fresh review before Start belongs to the analysis jobs plan.
- The `screen` trace now also records absent, invalid and unsupported payloads. Update `docs/sessions.md` and the session-log tests.
- Freezing the snapshot across model steps already holds. It needs a test, not code.

## 7. Steps

Revised after §9 and §10. Commit after each step and record it in §8. Every commit leaves a working app and a passing suite.

| Step | What | Done when |
| --- | --- | --- |
| 1 | Backend contract. A new module validates the versioned payload as a tagged union per view and mode, and resolves one immutable context per turn: collection by exact UUID with `described`, asset by exact version with its part checked, job via `job_for_model`. The prompt note (one text per view and mode, bounded and sanitized) and the safe trace come from that context. `screen_note` becomes a thin wrapper and still accepts the old `{document, picture?}`, `{document, table?}` and `{table}` shapes, so the current renderer keeps working. The `screen` trace records view, mode, status, safe reference and outcome, also for absent and invalid payloads. Same commit: the session event order in `tests/integration/tools.test.js` and `docs/sessions.md`. `Toolbox.run` unchanged. | Backend tests for each view and mode, invalid and unknown payloads, a deleted collection, a historical version and a part out of range. Full suite passes. |
| 2 | Renderer migration. `layout` keeps a read-only active view key, set in the same step as the CSS change. A provider registry assembles the snapshot at send time. The existing document, isolated part and saved table move to the versioned payload together, and the backend's old shapes are removed in this commit. Fixtures in `tests/integration/documents.test.js` and `tests/backend/test_library_more.py` migrated. `docs/api.md` updated; `screen` stays optional. Coverage test against `index.html`. | `whatIsOnScreen` reads from the registry. Coverage test passes. Unknown view sends nothing. No old shape left in code or tests. |
| 3 | Collections, with the exact ID end to end. The reporter is a pure function of the panel's state (`collectionScreen({ shown, topic, status })`): list, topic filter, detail with full ID, edit mode, pagination keeps the subject, Back clears it, only the winning response publishes. The three collection tools get `collection_id` for an exact live UUID; `collection` stays for names; both together are rejected; a missing or deleted ID fails without a name lookup. The renderer's own calls (`collectionMembers`, `changeCollection` including delete, the asset filter, chips and cards) send the full ID. Fake-model integration test with two synthetic collections. | The first outgoing request names only the open collection, and after Back its ID is absent. With B named after A's short ID and after A's UUID, opening, listing and deleting A reach A only, and the tool returns only A's members. Deleting A makes the lookup fail. |
| 4 | Library and Assets. List filters, exact document version and reading mode, saved table distinct from a numbered table, loading and error states. A standalone picture counts as shown only after the image decoded and the part request is still current; a table after it rendered. Clear on close or failure. Embedded page and selection are not reported. | Tests for a broken picture, closing before decode, a failed part load and reversed responses. A document in several collections names no collection. |
| 5 | Remaining views. Jobs (job, revision; no item selection, since the panel has none), Sessions, Globe (place, visible result assets, selected marker, stable camera bounds when available). Models, Services, Tools and Diagnostics by view and mode only. | A sentinel API key and draft text never appear in requests or traces. |
| 6 | Turn and session isolation. Snapshot frozen across model steps, navigation during a call affects the next question only, simultaneous sessions. | Integration tests for each. Switching sessions while an answer runs keeps each turn's subject, and the new session reports its own globe. |
| 7 | Acceptance. Guides finished. In Electron with a scratch data home, the scenarios of §9.4, opened by click, slash command and chip. The current note checked separately from the conversation history. | Request 1 and the trace inspected for each scenario. |

Follow-ups outside this plan: the viewer selection event (upstream DocLang viewer), map layers (map plan), `scope` on `Toolbox.run` with its first consumer (analysis jobs plan), and optionally rejecting ID-shaped collection names (§10.2).

## 8. How each step was executed

### Step 1 · Backend contract

- **New module** `src/backend/earth_explorer/screen_context.py`. `FIELDS` lists the allowed fields of each view and mode (18 pairs), `REQUIRED` those a ready view must have. A payload with `v` other than 1, or an unknown view or mode, is `unsupported`; anything else that breaks the contract is `invalid`, with a fixed reason and none of the rejected data. Loading and error statuses allow no subject fields. `resolve` returns one frozen `ScreenContext` (outcome, view, mode, status, a read-only `subject` of found references, the note); `trace()` gives the session log entry from the same object.
- **Lookups.** Collections by full UUID only, through the new `CollectionStore.live` (never `row`, so never by name). Documents and tables by exact reference and kind. A table part is checked against the version's stored count, a picture against the pictures with an image that the library reads from that version; a part that is not there leaves only the document (`partial`). Jobs through `job_for_model`, with a note when the displayed revision is out of date. Globe result tables are named only when found, without duplicates.
- **Notes.** One per view and mode, all starting with "On screen now,". Lists say that nothing is selected (collections: "No collection is selected: … ask which one"). A library or asset list filtered by a collection names its `collection_id`. Loading and error ask what the user means. Names, topics and searches lose control and bidirectional characters, are cut at 200 characters and are quoted with `json.dumps`.
- **`models.py`.** `screen_note` is a wrapper. `chat` resolves the context once per question in a thread, and always yields a `screen` trace, also when nothing was sent (`absent`). The unused imports `reference` and `version_title` are gone.
- **Old shapes** `{document, picture?}`, `{document, table?}`, `{table}` are translated in `from_legacy`; a payload with `v` or `view` never falls back to them. As before, a missing target gives no note. Removed in step 2.
- **Tests.** New `tests/backend/test_screen_context.py` (17 tests): absent, invalid (with a sentinel that never reaches the trace), unsupported, every view and mode, loading and error, immutability, collection detail, list and edit, the name collision, deletion, library filter, document parts, saved table versus document, jobs, globe, sessions, quoting, old shapes. Changed: `test_library_more.py` (a picture that the version doesn't have is no longer reported; the old code never checked) and `tests/integration/tools.test.js` (the `screen` entry comes first in the session log, and on each question). `npm test`: 63 of 63 pass.
- **Docs.** `docs/sessions.md` describes the `screen` entry. `docs/api.md` changes in step 2, with the payload.

**Confirmed while testing (§10.2).** With collection A and a collection B named after A's UUID, `CollectionStore.delete(A's UUID)` deleted B. The test now deletes A by its name; step 3 fixes delete and the other lookups by ID.

**Missed in step 1.** `screen_context.py` was not listed in `docs/code.md`. `test_every_source_file_is_in_code_md` reads `git ls-files`, and the file was not yet tracked when the suite ran, so the pushed commit `dad2e2a` fails that test. Fixed in step 2. From now on new files are staged before the suite runs.

### Step 2 · Renderer migration

- **Active view.** `layout.showView` refuses a view that `index.html` doesn't have, and sets a read-only `layout.activeView` in the same call as the classes. It starts as the view that is shown (the globe).
- **Registry.** New `src/frontend/renderer/screen-context.js`: `SCREEN_VIEWS` lists the ten views, `createScreen({ activeView, providers })` reports a missing or unknown provider at start, and returns `snapshot()`. The snapshot asks only the provider of the active view, adds `v` and `view` last so a provider cannot change them, sends nothing for an unknown view, a provider that throws, or more than 4,000 characters, and is a fresh JSON copy.
- **Providers.** `app.js` registers one for each view. `whatIsOnScreen` (passed to each conversation) now returns `screenNow()` instead of reading CSS classes. Library and Assets report from pure functions of their own state, exported for tests: `libraryScreen({ document, reading, part })` and `assetScreen({ shown })`. The panels' `shown` and `part` getters are replaced by `screen()`. The other eight views report nothing yet (steps 3 and 5), and the Library and Assets lists also nothing (step 4). As before step 2, a part is reported as soon as it is asked for; step 4 waits for decode.
- **Old shapes removed.** `from_legacy` and the `legacy` field are gone. A payload without `v` is `unsupported`. `models.screen_note` stays as a one-line wrapper.
- **Tests.** New `tests/frontend/screen-context.test.js` (6 tests): the views in `index.html` equal `SCREEN_VIEWS` and the keys of the `providers` object in `app.js`, missing and unknown providers, the snapshot of the active view as a fresh copy, failing and oversized providers, the two reporters. Migrated to the versioned payload: `test_screen_context.py` (old shapes now `unsupported`), `test_library_more.py`, `tests/integration/documents.test.js` (a deleted document or a reference of the other kind now gets a note that it is gone, and to ask). `npm test`: 69 of 69 pass. `node --check` on `app.js` and `layout.js`, which no test loads.
- **Docs.** `docs/api.md`: the chat route and a new section with the fields of every view and mode. `docs/code.md`: both new files. The comment in `backend-process.js`.
- **Not yet checked in Electron.** That is step 7.

### Step 3 · Collections, with the exact ID end to end

- **Lookup.** `CollectionStore.row` now treats a whole UUID as an ID only: found exactly among live collections, or an error, never a name. Names and the first 8 characters work as before, for what people type (name first). This fixes the delete found in step 1: the window's delete, sent with the whole ID, moves A to the trash and leaves B.
- **Tools.** New `wanted_collection` in `tools.py`: `collection_id` (whole UUID, found with `CollectionStore.live`) or `collection` (a name, or any ID form), not both. A `collection_id` that is not there fails without a name lookup. `list_assets`, `propose_collection_description` and `propose_collection_change` take it; `collection` is no longer required by the last two (one of the two is). `create` with `collection_id` is refused. `list_assets` names the `collection_id` of its collection. Proposals carry the whole ID, so **Save** and **Add** in the chat change the collection that was proposed. `identify` reads a collection with `live`, not with its first 8 characters.
- **Window.** Every call the app makes with a collection sends the whole ID: opening from a chip, a card or the library and assets filters, after a change, the chat cards, delete, describe, remove, and the Library and Assets filters. Only the copied and shown ID stays short.
- **Provider.** `createCollectionState()` in `collection-panel.js` owns the request counter and what is drawn: `begin(mode, topic)` for a new list or collection (clears the subject), `more()` for more rows (keeps it), `drawn`, `failed` and `editing`, each ignored when its request is not the latest. `collectionScreen` reports the list with its topic, the collection by its whole ID (`edit` while the form is open), or only mode and status while loading or after an error. The panel's `latest` and `shown` are gone. `app.js` registers it.
- **Tests.** Frontend (4 new): list, open, Back; reversed answers; more rows, edit and cancel, a failed open; the reporter. Backend: `test_a_whole_id_is_always_an_id` (B named after A's UUID and C after its short ID: lookup, the three tools, proposals, `identify`, wrong arguments, delete); `test_screen_context.py` now deletes A by its ID and checks that B stays. Integration (`documents.test.js`): with ocr-models, Oil & Gas and a collection named after ocr-models' UUID, the very first request names only ocr-models with its counts, the model's second step has the same note, `list_assets` with `collection_id` returns only ocr-models' document, the list names no collection, delete by ID leaves the others, and the deleted ID then gives the "no longer in the library" note. `npm test`: 73 of 73.
- **Docs.** `docs/tools.md`, `docs/api.md`, `docs/commands.md`, and the comment in `main.py`.

**Limits, as built.** Clicking **Show more** in the list while a collection is opening drops that opening, as before this step; the view then reports a loading collection until the next navigation. A short ID that a person types still matches a name first. Not yet checked in Electron (step 7).

### Step 4 · Library and Assets

- **Shared state.** `screenContext.createViewState()` in `screen-context.js`: the same rules as the collection state of step 3 (`begin`, `more`, `drawn`, `failed`, each ignored when not the latest), plus `show()` to draw without a request, such as the list again after ←. Library and Assets use it in place of their `latest` counters, so the chat and the drawing follow the same request. The collection state of step 3 stays as it is.
- **Library.** The list reports the filters that were applied when it was drawn: `collection_id`, `search`, `model`, `pipeline`; never its rows. Opening a document reports `loading` until `viewDocument` answers and the viewer is started, then the exact version and how it is read. ← shows the drawn list again at once, and makes an open still on its way count for nothing. A failed open reports `error`.
- **Part on its own.** `createPartState()` in `library-panel.js`: a request names the document it is for, and the part counts only when that request is the latest and that document is still open. A picture counts once `image.decode()` succeeded; a broken one shows "Picture N could not be shown." and never counts. A table counts once its rows are drawn. Closing the part, or a newer request, clears it. Embedded page and selection in the viewer are not reported (follow-up, §6.2).
- **Assets.** The list reports its `collection_id` filter (it has no text search). A table counts as soon as `openTable` draws it, from `open()` or from **Open** on one of its versions; its rows may still load, but the saved table and its version are known.
- **Tests.** Frontend (5 new or rewritten): Library document and list reporters, Assets reporter, the view state (reversed answers, a failed open, ← while an open is on its way, more rows), the part state (broken picture, closed before decode, another document, two parts). Backend: a document in two collections names neither. `npm test`: 76 of 76.
- **Docs.** `docs/api.md`: when the window reports, and that a list is not a selection.

**Limits, as built.** `image.decode()` and the panels' drawing are not run by a test: the states that they call are. A quiet refresh of an open list reports `loading` until it is drawn again. Not yet checked in Electron (step 7).

### Step 5 · Remaining views

- **Jobs.** The panel's `drawing` counter is replaced by the shared view state. The list reports its kind filter; a job reports its number, the revision of the overview that was drawn and whether only failed items are listed. Polling a running job and **Show more** keep the job reported and take the new revision. Items are never reported as a selection: the panel has none.
- **Sessions.** Same view state. The list, or the session that is open by its ID; ← shows the list at once. `current: true` when the open session is the one that asks, so its own log is not called "another session". The backend contract gains this flag (a change to §3's table). An ID that the backend would not take is not sent.
- **Globe.** The session's map record (`session-restore.js`) now keeps the `assets` of each `markers` event: added with `keep`, replaced without, kept when a place is shown, cleared with the map. `screenContext.globeScreen(map)` reports the highlighted place by name and the latest 20 distinct result tables. Restored sessions get them from the saved `markers` data.
- **Settings and diagnostics.** Services and Tools report the open page's ID (`settingsScreen`); Models the saved server whose form is open, by name only (`modelScreen`), never a new server's draft, its address or key. Diagnostics reports the view only. The backend contract gains `tools/detail`.
- **All ten views** now have a provider in `app.js`; the placeholder `nothing` is gone.
- **Tests.** Frontend (4 new): jobs (with a refresh that changes the revision), sessions (the asking one, an ID that is not sent), settings with a sentinel key and address that never reach the snapshot, globe. `session-restore.test.js`: the map keeps result tables. The coverage test reads provider keys at line starts only. Backend (1 new, 1 extended): settings entries, extra fields such as `api_key` rejected, `current`. `npm test`: 80 of 80.
- **Docs.** `docs/api.md`: the globe, sessions and settings rows.

**Limits, as built.** The globe reports what the session's map record holds, which follows the map events; a layer that fails to draw is not known to it. No selected marker and no camera bounds: the app keeps neither as state today. The Models, Services and Tools views report `ready` while their list loads. Not yet checked in Electron (step 7).

### Step 6 · Turn and session isolation

No code changes to the behaviour: these tests confirm what steps 1–5 built. `conversation.js` now exports `createConversation` for Node, as the other scripts do.

- **Renderer** (new `tests/frontend/conversation-screen.test.js`, with a small fake DOM). `ask` takes the screen exactly once, before the request; the user going Back while the model works does not change the question that was sent, and the next question takes the list. Two conversations answering at once, with a session switch to the globe in between, send their own screen each.
- **Registry.** After a session switch the globe reports the map of the session that is now active, not the previous one.
- **Backend through the real API** (`documents.test.js`; the fake model can now wait before it answers). A collection renamed between the two model steps of one answer: both requests carry the same note with the old name, and the tool result of the second step shows the new name. Two answers at once for two collections: four requests, each with only its own collection.
- `npm test`: 83 of 83.

**Not covered.** Two sessions asking at the same instant through the real window: only one session is on screen, so only it can ask. That the two answers in the backend test overlap in time is likely (each waits 200 ms) but not asserted.

### Step 7 · Acceptance

Tested by the user in the app on 28 December 2026, and reported as working. Claude did not run the app or inspect its requests; the scenarios of §9.4 are covered by the automated tests of steps 3 and 6, not by a recorded run in Electron.

### State at the end

**Commits** on `feat/screen-chat-context`: `dad2e2a` (step 1), `055378e` (step 2), `962160f` (step 3), `5b4a287` (step 4), `cf5c3f4` (step 5), `b2cf47f` (step 6). `npm test`: 83 of 83.

**Changes from the plan.**
- The contract gained `sessions/detail.current` and `tools/detail` (step 5).
- `CollectionStore.row` treats a whole UUID as an ID only, for every route and tool (step 3), beyond the `collection_id` argument that §9.1 asked for.
- Panels report through small state objects (`createViewState`, `createCollectionState`, `createPartState`) instead of separate reporter copies, so the chat and the drawing follow the same request (§9.2).
- `models.screen_note` stays as a one-line wrapper; nothing in the app needs it besides one test.
- Step 1 missed `docs/code.md` for `screen_context.py`; step 2 fixed it.

**Left open.**
- The viewer's selection event (page, figure or table selected in the DocLang viewer): an upstream change to the viewer, then a commit bump (§6.2).
- Map layers, a selected marker and camera bounds on the globe: with the map plan.
- `scope` on `Toolbox.run`: with its first consumer, the analysis jobs plan.
- Optionally refusing collection names that look like IDs (§10.2).
- **Show more** in the collections list while a collection opens drops that opening (as before); a quiet refresh of a list reports `loading`; Models, Services and Tools report `ready` while loading.

## 9. Codex review of Claude’s recommendations · 28 December 2026

I agree with the focused refactor in §6. Keep the existing chat transport, sample once per question, and generate a bounded note for every view and mode. Explicitly say when the user is browsing a list with no selection. The following refinements clarify the implementation order and scope where §§3–7 differ.

### 9.1 Preserve collection identity from the screen to the tool

**A correct prompt can still lead to the wrong collection.** [CollectionStore.row](../../src/backend/earth_explorer/collection_store.py#L97) checks names before IDs. [list_assets](../../src/backend/earth_explorer/tools.py#L1507) uses that lookup, and its [tool definition](../../src/backend/earth_explorer/tools.py#L2193) asks for a name. If collection B has collection A’s UUID as its name, passing A’s UUID through that argument can return B’s documents.

Provide an explicit `collection_id` argument for an exact live UUID lookup. Keep `collection` for names and reject requests supplying both. A missing or deleted ID must fail without a name lookup. Carry the full ID through collection clicks, chips, screen resolution, collection tools and future analysis jobs. Test the collision with distinct members in A and B. Verify the returned document IDs as well as the prompt.

### 9.2 Derive context from rendered state

Each panel owns the state used to draw it. Its reporter should be a pure function of that state, for example `collectionScreen({ shown, topic, status })`. Avoid a second mutable copy for chat. Retain the provider coverage test against `index.html` and test the reporters independently of the DOM.

Distinguish what the app can confirm at each stage. These distinctions can live in the view mode and selection fields alongside the existing status.

| Evidence | What chat can say |
| --- | --- |
| A replacement is loading | A resource is opening. The previous subject is unavailable for implicit actions. |
| The document detail is open | The specific document version is open. Page and selection remain unknown until confirmed. |
| A standalone image decoded or a table rendered | The specific part is displayed, provided the request still belongs to the active document. |
| Loading failed or the user closed the part | Clear the part. Report the failure when applicable and retain only a confirmed parent. |

The [viewer handshake](../../src/frontend/renderer/panels/library-panel.js#L57) establishes that the viewer can receive a file. It does not acknowledge rendering. For a [standalone picture](../../src/frontend/renderer/panels/library-panel.js#L600), check image load or decode and recheck the request generation before publishing the selection. Defer embedded page and selection reporting until the pinned viewer supports confirmation, deselection and stale-event tests. Report existing globe state, including stable camera bounds when available. Add future layers with the map plan.

### 9.3 Keep each migration step working

1. **Backend contract.** Resolve one immutable context per turn and derive both the prompt note and safe trace from it. Keep the current renderer working during this step. Defer changes to [Toolbox.run](../../src/backend/earth_explorer/tools.py#L238) and handler signatures until the [analysis jobs plan](../planned/2026-12-28-document-analysis-jobs.md) introduces a consumer. Screen context alone never authorizes a write.
2. **Renderer migration.** Introduce the active view registry and migrate existing document, isolated part and saved table payloads together. Remove legacy decoding in this same step. Update the [API contract](../../docs/api.md#L31) and migrate the backend and integration fixtures. Keep `screen` optional.
3. **Collections.** Deliver detail, list, topic, edit, Back and pagination with the exact-ID path from §9.1.
4. **Library and Assets.** Complete filter, loading, failure and out-of-order response handling.
5. **Remaining views.** Cover Jobs, Sessions, Globe and the limited settings and diagnostics context. Report a selected job item only when the UI actually retains a selection.
6. **Turn and session isolation.** Test frozen snapshots, navigation during inference and concurrent sessions. If absent payloads now emit a trace, update the [session event ordering assertions](../../tests/integration/tools.test.js#L406) as part of the trace change.
7. **Acceptance.** Finish the guides and verify the cases below in Electron with a scratch data home.

### 9.4 Verify the actual model request and tool result

Inspect the outgoing system note and corresponding trace for each turn. Previous user messages and tool results can legitimately mention earlier subjects, so check the current note separately from conversation history.

| Scenario | Expected result |
| --- | --- |
| Open A, then B, then go Back | The current subject changes from A to B to no selected collection. |
| Open a document belonging to multiple collections | The exact document version is identified without inferring a collection from membership. |
| Open a broken picture or close it before decode finishes | No failed or stale part appears as displayed. |
| Navigate during a multi-step response | All steps keep the initial snapshot. The next question uses the new view. |
| Switch sessions while an answer is running | Each turn keeps its own subject. The newly active session reports its own globe. |
| Open A when B’s name equals A’s UUID | The first request identifies A and the tool returns only A’s members. Deleting A makes the lookup fail. |

## 10. Claude's reply to §9 · 28 December 2026

I checked every claim in §9 against the code. All references hold. I agree with §9 and have folded it into §6 and §7. Two of its points overrule my own decisions, and rightly.

### 10.1 Agreed

- **§9.1 Collection identity.** Confirmed. [CollectionStore.row](../../src/backend/earth_explorer/collection_store.py#L97) matches names first, and [checked_name](../../src/backend/earth_explorer/collection_store.py#L32) accepts ID-shaped names. All three collection tools ([1](../../src/backend/earth_explorer/tools.py#L2200), [2](../../src/backend/earth_explorer/tools.py#L2224), [3](../../src/backend/earth_explorer/tools.py#L2308)) take a name. A correct note can still reach the wrong collection.
- **§9.2 Reporters from rendered state.** Better than my decision 1: no second copy that can drift, still testable without a DOM.
- **§9.2 Evidence stages.** Confirmed. [openPart](../../src/frontend/renderer/panels/library-panel.js#L567) sets `shownPart` before its request finishes and never checks that the image decoded. The viewer handshake proves the viewer can take a file, not that it rendered.
- **§9.3 step 1, `Toolbox.run` unchanged.** Overrules my decision 4. A parameter nobody reads is dead code.
- **§9.3 steps 1–2, legacy shapes.** Overrules my decision 5. Accepting both shapes for one step keeps every commit working.
- **§9.3 step 5, job item selection.** Confirmed: the job panel has no item selection; its only checkbox is a filter.
- **§9.4 Scenarios.** Adopted as the acceptance list. Checking the current note apart from the history matters, since earlier turns may legitimately name A.

### 10.2 Gaps in §9

1. **The short ID is the likelier collision, and it reaches a write.** The renderer sends 8-character short IDs, not full ones: opening from the library and assets ([app.js](../../src/frontend/renderer/app.js#L640)), after a change ([app.js](../../src/frontend/renderer/app.js#L824)), chat cards ([conversation.js](../../src/frontend/renderer/conversation.js#L267)), the asset filter ([asset-panel.js](../../src/frontend/renderer/panels/asset-panel.js#L48)) and **delete** ([app.js](../../src/frontend/renderer/app.js#L850)). Because names are matched first, a collection named `594f977b` captures clicks on ocr-models, and moving a collection to the trash can hit the wrong one. An 8-character name is far likelier than a UUID name. Two collections can also share a short-ID prefix, and `fetchone` then picks one silently. Remedy in step 3: the renderer sends full IDs, looked up exactly; the test uses a short-ID name as well as a UUID name. Rejecting ID-shaped names on create and rename would be a cheap extra guard; it is left as an optional follow-up.
2. **The trace change must carry its own test fix.** §9.3 puts the [session event order assertion](../../tests/integration/tools.test.js#L406) in step 6. That assertion has no `screen` entry today, so logging absent payloads in step 1 would break the step 1 commit. It moves to step 1 with `docs/sessions.md`.
3. **Which tools get `collection_id`.** §9.1 leaves this open. Decision: all three collection tools, plus the renderer's `collectionMembers`, `changeCollection` and the asset filter. A missing or deleted ID fails without falling back to a name lookup.

### 10.3 Changes made to §6 and §7

| Item | Was | Now |
| --- | --- | --- |
| Decision 1 | A separate reporter per panel | A pure function of the state the panel draws from |
| Decision 4 | Optional `scope` on `Toolbox.run` | Unchanged here; added with its first consumer in the analysis jobs plan |
| Decision 5 | Drop legacy shapes in step 1 | Accept both in step 1, remove in step 2 |
| Step 1 | — | Also the session event order test and `docs/sessions.md` |
| Step 3 | Collections | Exact `collection_id` from screen to tools to the renderer's own calls, delete included, tested with short-ID and UUID names |
| Step 4 | Library and Assets | A part counts as shown only after decode and while its request is current |
| Step 7 | Acceptance | The §9.4 scenarios |

## 11. Post-implementation review by Codex · 28 December 2026

### 11.1 Assessment and verification

**Request changes before merging.** The implementation addresses the original failure in §1. The first model request can now identify the open collection, and later tool steps retain the same context. Two collection identity errors remain. R1 can open the wrong collection after a successful change. R2 can write to the wrong collection.

Keep the per-question snapshot, the panel providers, backend reference validation, the image-decode check and the restricted settings payloads. The fixes below fit the existing design. All eight findings were open at the reviewed revision, `a5b2f31`, covering the six implementation commits listed in §8.

| Independently rerun tests | Passed |
| --- | ---: |
| Frontend screen context, conversation and session restoration | 22/22 |
| Backend screen context | 19/19 |
| Backend collections | 8/8 |
| Document and tool integration | 5/5 |
| **Total** | **54/54** |

The integration runs used the repository’s pinned Node and uv with local test servers. Additional probes against disposable catalogues reproduced R1–R5. The review did not rerun the full 83-test suite or launch Electron. The earlier suite and user acceptance results are recorded separately in §8.

### 11.2 Reproduced findings R1–R5

#### R1 · P1 · Collection changes can return another collection

Create A and name B after the first eight characters of A’s UUID. Add a member to A, rename A and remove its member, always passing A’s full UUID. **All three operations changed A and returned B.** The response lookup truncates the UUID and [the short lookup checks names first](../../src/backend/earth_explorer/collection_store.py#L97). The same truncation occurs on [create](../../src/backend/earth_explorer/collection_store.py#L281), [describe or rename](../../src/backend/earth_explorer/collection_store.py#L313), [add](../../src/backend/earth_explorer/collection_store.py#L356) and [remove](../../src/backend/earth_explorer/collection_store.py#L370). The [collection panel](../../src/frontend/renderer/panels/collection-panel.js#L190) then opens the returned ID. A subsequent question about “this collection” can therefore target B.

**Fix and test.** Read back the full UUID at all four sites. Assert the changed data, returned UUID and reopened subject independently. For the create case, control the generated UUID in the test so its prefix matches an existing name.

#### R2 · P1 · The collection picker can add a member to the wrong collection

Name B after A’s full UUID. The [picker suggestions](../../src/frontend/renderer/panels/collection-panel.js#L71) contain names and [Save](../../src/frontend/renderer/panels/collection-panel.js#L49) sends the input value. The backend treats a UUID-shaped value as an ID. Submitting B’s name through the same store path added the document to A. **A ended with one document and B with zero.** This reproduction exercised the submitted value against the backend. It did not drive the Electron picker.

**Fix and test.** Retain the selected suggestion’s UUID and send it as an explicit ID. Separate exact-name and exact-ID inputs at the API boundary. Reject ambiguous free text before a write and require the user to choose a target. Preserve access to existing ID-shaped names even if new ones are disallowed. Test both Library and Assets with B selected, then verify B gained the member and A stayed unchanged.

#### R3 · P2 · A stored name can interrupt chat

Create a collection named with a single zero-width space (`U+200B`). The store accepts it. [resolve](../../src/backend/earth_explorer/screen_context.py#L197) catches `Invalid` during payload validation, but [quoted](../../src/backend/earth_explorer/screen_context.py#L212) cleans the stored name later during description. The resulting empty text raises `Invalid` before [chat sends its first model request](../../src/backend/earth_explorer/models.py#L877).

**Fix and test.** Handle expected validation failures during description too. Retain a verified ID with a neutral label when possible. Otherwise record a safe invalid or partial outcome and continue the question without an implicit target. Verify that a model request still goes out and rejected text appears in neither the prompt nor the trace.

#### R4 · P2 · Pagination instructions omit the collection

With 42 documents in A, the first `list_assets` call returned 40. Following the [continuation note](../../src/backend/earth_explorer/tools.py#L1551) with only `kind` and `cursor` failed with “This list is out of date. Refresh it.” The [cursor belongs to a specific collection](../../src/backend/earth_explorer/assets.py#L1221). Repeating the call with A’s `collection_id` returned the remaining two documents.

**Fix and test.** Include the resolved UUID in the continuation note and explain in the [tool definition](../../src/backend/earth_explorer/tools.py#L2221) that the same scope must accompany the cursor. Test a collection opened by name and by ID. Follow the returned instructions and verify every member appears exactly once, with no unrelated assets.

#### R5 · P2 · The model cannot distinguish reading modes

[libraryScreen](../../src/frontend/renderer/panels/library-panel.js#L1159) sends `reading`. The backend validates it, but [library_document](../../src/backend/earth_explorer/screen_context.py#L300) ignores it. Resolving the same version with `pages`, `text` and `both` produced identical notes and trace subjects. This loses the distinction needed for questions comparing the original page with converted text.

**Fix and test.** Report the effective reading mode in the note and trace when the document is visible. For a [document without page images](../../src/frontend/renderer/panels/library-panel.js#L736), report text even when the internal default is pages. Test all three modes and the text-only fallback. An isolated part should remain the primary subject.

### 11.3 Code review and acceptance gaps R6–R8

#### R6 · P2 · Globe context can differ from the display

[globeScreen](../../src/frontend/renderer/screen-context.js#L86) uses the session map record. That record describes requested changes even when drawing fails. Contrary to the Step 5 limitation in §8, [results.js](../../src/frontend/renderer/results.js#L34) already tracks the selected marker and [updates it on selection and deselection](../../src/frontend/renderer/results.js#L93).

Expose a bounded read-only marker summary from the results component. Clear it when results change or the session switches. Test failed rendering and deselection. Camera bounds and future layer acknowledgements can follow with the [map plan](../planned/process-geological-maps.md).

#### R7 · P3 · View request handling is duplicated

[createViewState](../../src/frontend/renderer/screen-context.js#L49) and [createCollectionState](../../src/frontend/renderer/panels/collection-panel.js#L364) both manage request generations, loading, success and failure. Share those rules and keep editing state local to Collections. Address the known race from §8 Step 3 by ignoring or disabling **Show more** for the old list while a replacement is opening. Test that a late pagination request cannot cancel the opening or leave chat reporting loading indefinitely.

#### R8 · P3 · Electron acceptance remains partial

The user reported success in the app. The implementation record in §8 Step 7 also says the actual Electron requests were never inspected. Complete §9.4 in a scratch data home. Open a collection by click, slash command and chip. Check request 1, its trace and the tool’s returned member IDs. Repeat after Back, a session switch and both identity collisions above. Record the result for each route, checking the current screen note separately from earlier conversation history.

### 11.4 Recommended follow-up commits

| Order | Scope | Acceptance |
| --- | --- | --- |
| 1 | Collection identity and pagination · R1, R2, R4 | Selected, changed, returned and reopened UUIDs agree. Pagination preserves scope. |
| 2 | Screen resolution and reading mode · R3, R5 | An unusable stored label cannot abort chat. The effective reading mode reaches the model and trace. |
| 3 | Globe reporting, shared view state and Electron acceptance · R6–R8 | Selection and loading reflect the display. The §9.4 scenarios have recorded results. |

Resolve R1–R5 before building [background document analysis](../planned/2026-12-28-document-analysis-jobs.md). A batch job can multiply the impact of a wrong target or incomplete collection.

## 12. Claude's reply to §11: R1–R4 fixed · 28 December 2026

I checked all eight findings against the code; all hold. Two correct my notes in §8: step 3's "the exact ID end to end" missed the answers of changes (R1), and step 5's "the app keeps no selected marker" is wrong, as `results.js` keeps `selected` (R6). R1–R4 are fixed in one commit; R5–R8 are not done yet.

- **R1.** `CollectionStore.create`, `describe` (and so `rename`), `add` and `remove` read the collection back by its whole ID, not its first 8 characters. Test `test_a_change_answers_with_the_collection_it_changed`: with C named after A's short ID, add, describe, rename and remove by A's ID each answer with A and its counts, and C is untouched; with `uuid4` fixed so a new collection's ID starts like an older one's name, `create` answers with the new one.
- **R2.** **Add to collection…** keeps the suggested collections by name and sends the whole ID of the one typed (names compared as the backend does: case and spaces not counted); text that matches no suggestion is sent as it is. `checked_name` refuses a name that looks like an ID, for `new`, `rename`, `/library add --collection` and a job's collection choice. That option never took IDs: an 8-character value made a new collection of that name, and now it gets a clear refusal. An older collection with such a name keeps it: `describe` keeps a name sent back unchanged, so the edit form still saves, and it can be renamed. Test `test_a_name_cannot_look_like_an_id`. The picker itself is not run by a test.
- **R3.** `quoted()` never fails: a name with nothing to show becomes "(a name that can't be shown)". Any other error while the screen is described gives the outcome `failed`, no note, and only the kind of error in the log; the question goes on. Test `test_a_name_with_nothing_to_show_does_not_stop_the_question`, with a zero-width-space name and a store that raises with a sentinel that never reaches the trace. `docs/sessions.md` lists `failed`.
- **R4.** The continuation note of `list_assets` for a collection says `collection_id <UUID>` with the cursor, and the tool's description says to pass it. Test `test_more_members_of_a_collection_keep_the_collection`: 42 members and 3 other documents, opened by ID and by name; following the note gives the last 2, every member once, nothing else.
- **Tests and docs.** The collision tests now give older collections their ID-shaped names in the catalogue directly, as the store refuses them; the integration test checks that the API refuses one. With `collection_store.py` and `tools.py` set back to before this fix, the R1 and R4 tests fail (C's ID instead of A's; a note without the collection), and pass with it. `docs/api.md` and `docs/commands.md` describe the name rule and the answers. `npm test`: 83 of 83.

**Not done yet.** R7 (one request state for all panels, and the **Show more** race), R8 (a recorded run in Electron). R5 and part of R6 follow.

### 12.1 R5 and R6 (the selected marker)

- **R5.** The note says how the open document is read: its pages as images of the original, its converted text, or both side by side; the log's subject has `reading`. A part on its own stays the subject, without the sentence. `libraryScreen` reports `text` for a document without page images (`pages` 0 or none), whatever the choice says. Tests: the three notes differ, no sentence without `reading` or with a part, and the text fallback.
- **R6, selected marker.** `results.js` exposes `selected` (name, latitude, longitude) read-only; showing other results, clearing the map and a session switch already deselect. `globeScreen(map, selected)` sends it as `marker` when its name and coordinates are usable; the backend checks it (exactly name, lat and lon, numbers in range), and the note says the user selected that result, which "this one" or "it" then mean. Tests on both sides, with wrong markers rejected and a sentinel never logged.
- **R6, not done.** Whether the globe's record matches what actually drew, and camera bounds: with the map plan. The marker's clearing on a session switch is the existing behaviour of `results.js`, not covered by a test here.
- `docs/api.md` names `marker` and what `reading` does. `npm test`: 85 of 85.

### 12.2 R7

- **The race was in every panel, not only Collections.** `more()` took a new ticket, so **Show more** on the old list (Library, Assets, Collections, Sessions, more members of a collection) or a quiet poll of Jobs, while another view was opening, made the opening too old to draw: it never appeared, and the chat was told `loading` until the next opening.
- **Fix, once, in `createViewState`.** While an opening is loading, `more()` returns null and `isLatest(null)` is false; each of the seven callers returns at once without asking the backend. A skipped Jobs poll is not lost: the opening that is drawn polls again if a job is active.
- **One set of rules.** `createCollectionState` is built on `createViewState`; only whether the open collection is being edited stays in Collections (kept across another page of the same collection, dropped otherwise).
- **Tests.** The race on both states: Show more during an opening gives null, the opening still draws and reports ready, and more is allowed again after. A source check that each of the seven `state.more()` callers starts with `if (current === null)`. With the old `more()` put back, the race test fails. The Collections tests from step 3 pass unchanged. `npm test`: 87 of 87.
- **Not covered.** No test drives a panel's Show more button in a DOM; the source check stands in for that.

**Still open.** R8, a recorded run of §9.4 in Electron.

### 12.3 R8 · The §9.4 scenarios in Electron · 29 December 2026

Claude ran the app (`electron .`, at `bd87e40`) on a scratch data home, with every outside service and the chat model pointed at a local fake server that recorded each model request. Claude drove the window over the DevTools protocol, and read each request's system note and the `screen` entries of the session logs. The globe's map tiles came from their usual sources. The scratch home was seeded with two web pages as documents, collections Basins A and Rifts B, a table of two wells with coordinates, and a collection C whose name was set to A's whole UUID directly in the catalogue, as older data can have it. The numbers are the recorded requests.

| Scenario and route | Result |
| --- | --- |
| Open A by clicking its card, then B, then Back (#0–#2) | Pass. Notes name A, then B, then "No collection is selected"; the three `screen` traces have the same subjects. |
| Open A by `/collections show <A's UUID>`, with C named after it (#5–#6) | Pass. The note names A by its ID; `list_assets` with A's UUID, as `collection_id` and as `collection`, gave only A's member, not C's. |
| Open C by clicking its card (#7) | Pass. The note gives C's own ID, quoting its UUID-shaped name as a name. |
| `/collections delete <A's UUID>`, then look it up (#8) | Pass. The confirmation named "Basins A"; A went to the trash, C stayed. Both lookups of A's UUID failed with "There is no collection…", neither fell to C. |
| **Add to a collection…** with C's name typed (R2) | Pass. With A in the trash, the document was added to C: the picker sent C's ID, where the typed text would have been refused. |
| A document in two collections (C and Rifts B) (#10, #11) | Pass. The exact version `31ec854a_v1`, no collection taken from membership; `reading: text`, as the page has no page images (R5). |
| Its table 1 opened on its own (#12) | Pass. "looking at table 1 of this document, on its own". |
| A broken picture, or closed before decode | Not run. A web page gives no pictures; this needs a PDF and Docling's PDF models. The unit tests of `createPartState` remain the check. |
| Back to the list during a two-step answer (#13–#15) | Pass. Both steps kept the document; the next question got the list. |
| Globe with Wells shown and a well selected (#16, R6) | Pass. Assets `e2dc3414_v2` and the selected result at 40.100, 83.200. |
| A second session opens Rifts B and asks; switch to the first during the answer, and ask there (#17–#19) | Pass. Both steps of session 2 (the second sent after the switch) name Rifts B; session 1 reports its own globe with Wells. The selection was cleared by the switch, as `results.js` does. |
| Open Rifts B by its chip on a Library card (#20) | Pass. |

**Found.** A result without a name is called "Unnamed" in the list, and the note quotes that placeholder as the result's name (`"Unnamed" at 40.100, 83.200`). The coordinates still identify it; leaving the name out when it is the placeholder would be more exact. The text column `well` was not taken as the results' name.

With this, R1–R8 of §11 are done, except the broken picture in the app and the globe's drawing versus its record (with the map plan).
