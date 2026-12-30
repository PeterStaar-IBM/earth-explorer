# Chat context and document classification

30 December 2026 · Earth Explorer · [PR #5](https://github.com/PeterStaar-IBM/earth-explorer/pull/5)

When someone asks chat to “classify the documents in this collection”, the visible collection supplies the scope. The job overview shows which versions the user is about to approve. The classifier then proposes or saves a type for each document, and the user can inspect the evidence and undo a change. The [analysis jobs plan](2026-12-28-document-analysis-jobs.md) describes the runner, approval, evidence and publication rules shared by these operations.

| Part | What to read |
| --- | --- |
| [I. Left-pane context for chat](#part-i-left-pane-context-for-chat) | The screen snapshot introduced in [PR #4](https://github.com/PeterStaar-IBM/earth-explorer/pull/4), its implementation record and the earlier review. Sections 11–12 cover the original R1–R8. |
| [II. Document classification and routing](#part-ii-document-classification-and-routing) | The proposed taxonomy and workflow. Section 16 records the desktop features implemented in PR #5, the tests and the work still outstanding. |
| [III. PR #5 review and recommendations](#part-iii-pr-5-review-and-recommendations) | Nine reproduced issues, proposed fixes and regression tests, followed by a suggested order of work. |
| [IV. Follow-up to the second review](#part-iv-follow-up-to-the-second-review) | Eight additional fixes, regression coverage, verification and remaining limits. |

Parts I and II retain their original section numbers. A reference such as §4.2 belongs to the part in which it appears unless it names another plan. The review in Part III uses **PR5-R1** through **PR5-R9**. Its [reply](#reply-to-part-iii-all-nine-fixed--30-december-2026) records the first round of fixes. [Part IV](#part-iv-follow-up-to-the-second-review) records the further issues found while verifying that reply.

## Part I. Left-pane context for chat

28 December 2026 · Proposed plan · Earth Explorer

**Recommendation.** Refactor the code that describes the left pane. Keep the chat pipeline, panels, view switching and session model. At send time, every question should carry a small snapshot of the visible view, its subject and any confirmed selection. The model should know the difference between viewing one collection, browsing collections and reading a document that happens to belong to one.

This plan stands alone. [Background document analysis](2026-12-28-document-analysis-jobs.md) consumes these references but can also work with explicit IDs.

### 1. What happened in session `788a6663-6d3c-4725-bd94-c5425ba39020`

I checked the local session log dated 28 December at 15:54:25 Zurich time and both compressed model requests. Times below are UTC. The screenshot establishes the open collection. The log alone cannot establish which row was clicked.

| Time | Observed evidence |
| --- | --- |
| 14:54:28 | The user entered `/collections`. This is a UI command. |
| 14:59:59 | The user requested extraction of metadata and references from “this collection” as a backend job. The screenshot shows **ocr-models**, UUID `594f977b-0f9f-4a60-954d-68551f7d2840`, 27 documents and zero tables. |
| 15:00:00 | Request 1 contained the system message and the question. No screen note, collection identity or selection was present. There is no `screen` event for this turn. |
| 15:00:05 | `list_collections({})` returned both ocr-models and Oil & Gas papers and reports (18 documents). Request 2 included the call and result. Nothing marked either collection as active. |
| 15:00:09 | The model asked which collection and offered direct work. Its tools included `edit_document_metadata`, `list_jobs` and `propose_job_action`. None could create the requested analysis job. |

The ambiguity was real for the model. Changing the prompt alone cannot recover a missing ID. Fixing scope alone would still leave the model unable to launch this operation.

### 2. Code review

| Priority | Finding | Consequence and remedy |
| --- | --- | --- |
| High | [whatIsOnScreen](../../src/frontend/renderer/app.js#L653) checks CSS visibility and two panel getters. [layout.showView](../../src/frontend/renderer/layout.js#L13) already chooses the active view. [Collection detail](../../src/frontend/renderer/panels/collection-panel.js#L256) stores the full ID in `shown`, clears it on [load](../../src/frontend/renderer/panels/collection-panel.js#L147), and [exports](../../src/frontend/renderer/panels/collection-panel.js#L350) only load and open. | Collections and every other unhandled view return null. Give layout one active view key and panels a uniform way to report what they rendered. |
| High | [screen_note](../../src/backend/earth_explorer/models.py#L94) understands documents and saved tables only. The key `table` doubles as a number within a document and a standalone table reference. A positive part number is accepted without checking existence. | Introduce a tagged, validated representation. Keep legacy decoding at one boundary. |
| High | [Standalone part](../../src/frontend/renderer/panels/library-panel.js#L552) sets `shownPart` before the read finishes. [Reveal](../../src/frontend/renderer/panels/library-panel.js#L526) sends a request into the iframe. The [viewer bridge](../../vendor/doclang-viewer/viewer.js#L1440) returns `revealed.ok` but does not continuously report a user's page or selection. | A failed load can be described as visible. A clicked figure inside the viewer can be missed. Distinguish pending, rendered and unknown. |
| Medium | [Jobs](../../src/frontend/renderer/panels/job-panel.js#L268) sets `opened` before job and item requests finish. [Session switching](../../src/frontend/renderer/app.js#L441) shows the globe. The globe remains laid out while hidden. | Requested IDs, cached panels and existing DOM nodes cannot establish visibility. Commit state alongside the winning render. |
| Preserve | [conversation.ask](../../src/frontend/renderer/conversation.js#L493) already samples once. [Preload](../../src/frontend/main/preload.js#L66), [Electron](../../src/frontend/main/main.js#L99), [backend client](../../src/frontend/main/backend-process.js#L182) and [API](../../src/backend/earth_explorer/main.py#L522) forward `screen`. [models.chat](../../src/backend/earth_explorer/models.py#L903) builds one temporary system prompt and emits a trace. | Preserve this route. No continuous server-side UI state, screenshot capture or transcript reconstruction is necessary. |

### 3. One contract per question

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

#### Ownership and coverage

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

#### Rendering and navigation

1. Track `loading | ready | error` for each replacement. Clear a previous subject on replacement or Back. If the old pane stays visible during loading, report the transition and suppress implicit actions. Quiet refresh and pagination may retain the same displayed subject while it remains visible.
2. Reuse the panels' request counters. Only the winning response may publish a subject. Capture the click's session and document generation for asynchronous callbacks. Ignore stale completions, including those from a hidden iframe. Switching sessions follows the existing return to globe.
3. For an isolated picture or table, commit the part only after successful rendering. Clear on close or failure. For embedded selection, add a versioned viewer event with document generation, page, selection kind, ordinal and clear events. Check origin, source window, generation and bounds. A successful reveal can fall back to a page, so `ok` alone cannot confirm a particular figure. Until the event exists, report the document and only independently confirmed details. Update the viewer through the project's vendor workflow.
4. Freeze the snapshot for every model step of this turn. A later navigation affects the next question. Tool results describe any changes made during this turn. A restored conversation samples the live view again. No old screen note becomes a user message or a global field on the shared toolbox.

### 4. Resolve references before prompting

Move normalization, lookup and formatting into a small backend module. Keep `models.screen_note` as a compatibility wrapper during rollout. Produce both a typed resolved scope for tools and a compact prompt note from the same object. Pass the scope explicitly per invocation, never by parsing the note.

- Resolve collection IDs by exact live UUID and use [CollectionStore.described](../../src/backend/earth_explorer/collection_store.py#L118) for authoritative counts and name. Avoid the name-first ambiguity in [row](../../src/backend/earth_explorer/collection_store.py#L97) for typed IDs. Only include the fields needed. Never send the description document or the full member list.
- Resolve the precise asset kind and version, preserve `version_title`, and validate page and part against that version. Prefer stored counts or a cached index. If a part cannot be verified, retain only the verified parent. No fallback to the latest version, similarly named asset or first match.
- Reuse [job_for_model](../../src/backend/earth_explorer/tools.py#L1627) for job facts. Bound prompt size, quote names as untrusted data, remove control characters and exclude raw UI content. Keep the same limits in the trace. The [session recorder](../../src/frontend/main/session-recorder.js#L43) also saves model requests, so redact before prompt assembly.
- Give explicit user IDs or names priority. Otherwise resolve “this” to the confirmed subject of the appropriate kind. For a loading, missing, deleted or ambiguous target, explain what is missing or ask. No implicit writes from screen context. Check again at action time.
- Log the normalized view, mode, status, safe reference and resolution outcome as a `screen` event. Distinguish absent, invalid and unsupported payloads for debugging without logging raw rejected data. Preserve old sessions.

Expected meaning of the first request in the reported case

> The user is viewing collection “ocr-models” (collection_id 594f977b-0f9f-4a60-954d-68551f7d2840, 27 documents, 0 tables). “This collection” refers to that ID. Use it directly unless the user names a different target.

### 5. Delivery and verification

1. **Reproduce and fix collection detail first.** Add a failing renderer test and a fake-model integration test with two synthetic collections. Implement the active key, provider interface, collection and legacy document/table support, resolver and trace. Verify the very first outgoing request names only the intended collection. Go Back and verify its ID is absent from the next screen note.
2. **Cover every view.** Add the provider coverage test, job detail and all list/filter modes, globe, sessions and safe settings views. Exercise a failed load, reversed responses, edit/cancel, pagination, deleted target, simultaneous sessions and switching during a multi-step call. Confirm a sentinel API key and draft never appear in requests or events.
3. **Confirm fine selections.** Test the viewer protocol with an old viewer and one sending new events. Test reveal fallback, manual selection, deselection, part failure, stale events and map visibility acknowledgements. Extend [existing backend tests](../../tests/backend/test_library_more.py#L250) and [chat integration tests](../../tests/integration/documents.test.js#L232). Preserve historical-version and invalid-input coverage.
4. **Acceptance in Electron.** With a scratch library open the second of two collections by clicking, issue the original question, inspect request 1 and the trace, navigate during the call, then ask again. Repeat via slash command and a collection chip. Verify both transport and actual model behavior separately. A model may still ask unnecessarily even with a correct request. With the companion plan installed, the proposed job targets the selected collection and no other.

Document the payload and limits in the API and session guides. Keep local logs, screenshots, files and private content out of fixtures.

### 6. Claude's review · 28 December 2026

#### 6.1 What I verified

Every code link in §2 is accurate. `layout.showView` toggles CSS only and records no active view. The collection panel keeps `shown` in a closure and exports only `load` and `open`. `openJob` sets `opened` before its requests finish. `goToPage` posts a reveal and gets no selection back. `CollectionStore.row` tries the name before the ID. `screen_note` knows documents and saved tables only. The route preload → Electron → backend client → `/api/chat` → `models.chat` forwards `screen` unchanged. The snapshot is already taken once per question (`conversation.js:493`) and the note built once per turn (`models.py:903`).

The diagnosis holds: request 1 carried no screen context, so no prompt change could have recovered the collection.

#### 6.2 Gaps and decisions

| # | Gap | Decision |
| --- | --- | --- |
| 1 | §5 starts with a failing renderer test, but the frontend tests cover only pure exported helpers. Panel state (`shown`, `opened`, `shownPart`) lives in closures. Only `job-card.test.js` fakes `document`. | Each panel keeps its displayed subject in a small pure reporter, testable without a DOM. A coverage test reads the `.view` ids from `index.html` and fails when one has no provider. No jsdom. *Revised in §10: the reporter is a pure function of the state the panel draws from.* |
| 2 | The embedded-selection event needs a viewer change. `vendor/` is ignored by Git and fetched at a fixed commit by `src/scripts/fetch-doclang-viewer.sh`, so this is an upstream change and a commit bump. | Deferred to a follow-up plan. This plan reports the document and an isolated part only after it rendered. |
| 3 | The globe row depends on [map display and acknowledgement](../planned/process-geological-maps.md#4-tool-2--show_map_overlay), which is not built. | The globe reports what exists today: displayed place, visible result assets, selected marker. Layers come with the map plan. |
| 4 | “Pass the scope explicitly per invocation”: `Toolbox.run(name, arguments, notify)` has no such parameter, and no tool in this plan consumes it. | Add an optional `scope` to `Toolbox.run`, resolved from the same object as the note. No tool reads it yet; the [analysis jobs plan](2026-12-28-document-analysis-jobs.md) is its first consumer. Existing write tools never act on screen scope. *Revised in §10: no change to `Toolbox.run` in this plan.* |
| 5 | Legacy translation “while older clients exist”: renderer and backend ship together, nothing else calls `/api/chat`, and restored sessions sample the live view again. Only two tests send the old shape. | Drop the legacy shapes. Migrate `tests/integration/documents.test.js` and `tests/backend/test_library_more.py` to the versioned payload. One shape, one code path. *Revised in §10: the backend accepts both shapes in step 1; step 2 removes the old one.* |
| 6 | §4 spells out the note for collection detail only. Without the others the model still cannot tell browsing collections from viewing one. | Write the note for every view and mode, including the collections list (“browsing, none selected”), a library filtered by collection, and loading or error (“say what is missing”). Tested as text. |

#### 6.3 Smaller points

- Models, Services, Tools and Diagnostics report view and mode only. The effort goes into collections, library, assets and jobs.
- Jobs report job, revision and selected item. Requiring a fresh review before Start belongs to the analysis jobs plan.
- The `screen` trace now also records absent, invalid and unsupported payloads. Update `docs/sessions.md` and the session-log tests.
- Freezing the snapshot across model steps already holds. It needs a test, not code.

### 7. Steps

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

### 8. How each step was executed

#### Step 1 · Backend contract

- **New module** `src/backend/earth_explorer/screen_context.py`. `FIELDS` lists the allowed fields of each view and mode (18 pairs), `REQUIRED` those a ready view must have. A payload with `v` other than 1, or an unknown view or mode, is `unsupported`; anything else that breaks the contract is `invalid`, with a fixed reason and none of the rejected data. Loading and error statuses allow no subject fields. `resolve` returns one frozen `ScreenContext` (outcome, view, mode, status, a read-only `subject` of found references, the note); `trace()` gives the session log entry from the same object.
- **Lookups.** Collections by full UUID only, through the new `CollectionStore.live` (never `row`, so never by name). Documents and tables by exact reference and kind. A table part is checked against the version's stored count, a picture against the pictures with an image that the library reads from that version; a part that is not there leaves only the document (`partial`). Jobs through `job_for_model`, with a note when the displayed revision is out of date. Globe result tables are named only when found, without duplicates.
- **Notes.** One per view and mode, all starting with "On screen now,". Lists say that nothing is selected (collections: "No collection is selected: … ask which one"). A library or asset list filtered by a collection names its `collection_id`. Loading and error ask what the user means. Names, topics and searches lose control and bidirectional characters, are cut at 200 characters and are quoted with `json.dumps`.
- **`models.py`.** `screen_note` is a wrapper. `chat` resolves the context once per question in a thread, and always yields a `screen` trace, also when nothing was sent (`absent`). The unused imports `reference` and `version_title` are gone.
- **Old shapes** `{document, picture?}`, `{document, table?}`, `{table}` are translated in `from_legacy`; a payload with `v` or `view` never falls back to them. As before, a missing target gives no note. Removed in step 2.
- **Tests.** New `tests/backend/test_screen_context.py` (17 tests): absent, invalid (with a sentinel that never reaches the trace), unsupported, every view and mode, loading and error, immutability, collection detail, list and edit, the name collision, deletion, library filter, document parts, saved table versus document, jobs, globe, sessions, quoting, old shapes. Changed: `test_library_more.py` (a picture that the version doesn't have is no longer reported; the old code never checked) and `tests/integration/tools.test.js` (the `screen` entry comes first in the session log, and on each question). `npm test`: 63 of 63 pass.
- **Docs.** `docs/sessions.md` describes the `screen` entry. `docs/api.md` changes in step 2, with the payload.

**Confirmed while testing (§10.2).** With collection A and a collection B named after A's UUID, `CollectionStore.delete(A's UUID)` deleted B. The test now deletes A by its name; step 3 fixes delete and the other lookups by ID.

**Missed in step 1.** `screen_context.py` was not listed in `docs/code.md`. `test_every_source_file_is_in_code_md` reads `git ls-files`, and the file was not yet tracked when the suite ran, so the pushed commit `dad2e2a` fails that test. Fixed in step 2. From now on new files are staged before the suite runs.

#### Step 2 · Renderer migration

- **Active view.** `layout.showView` refuses a view that `index.html` doesn't have, and sets a read-only `layout.activeView` in the same call as the classes. It starts as the view that is shown (the globe).
- **Registry.** New `src/frontend/renderer/screen-context.js`: `SCREEN_VIEWS` lists the ten views, `createScreen({ activeView, providers })` reports a missing or unknown provider at start, and returns `snapshot()`. The snapshot asks only the provider of the active view, adds `v` and `view` last so a provider cannot change them, sends nothing for an unknown view, a provider that throws, or more than 4,000 characters, and is a fresh JSON copy.
- **Providers.** `app.js` registers one for each view. `whatIsOnScreen` (passed to each conversation) now returns `screenNow()` instead of reading CSS classes. Library and Assets report from pure functions of their own state, exported for tests: `libraryScreen({ document, reading, part })` and `assetScreen({ shown })`. The panels' `shown` and `part` getters are replaced by `screen()`. The other eight views report nothing yet (steps 3 and 5), and the Library and Assets lists also nothing (step 4). As before step 2, a part is reported as soon as it is asked for; step 4 waits for decode.
- **Old shapes removed.** `from_legacy` and the `legacy` field are gone. A payload without `v` is `unsupported`. `models.screen_note` stays as a one-line wrapper.
- **Tests.** New `tests/frontend/screen-context.test.js` (6 tests): the views in `index.html` equal `SCREEN_VIEWS` and the keys of the `providers` object in `app.js`, missing and unknown providers, the snapshot of the active view as a fresh copy, failing and oversized providers, the two reporters. Migrated to the versioned payload: `test_screen_context.py` (old shapes now `unsupported`), `test_library_more.py`, `tests/integration/documents.test.js` (a deleted document or a reference of the other kind now gets a note that it is gone, and to ask). `npm test`: 69 of 69 pass. `node --check` on `app.js` and `layout.js`, which no test loads.
- **Docs.** `docs/api.md`: the chat route and a new section with the fields of every view and mode. `docs/code.md`: both new files. The comment in `backend-process.js`.
- **Not yet checked in Electron.** That is step 7.

#### Step 3 · Collections, with the exact ID end to end

- **Lookup.** `CollectionStore.row` now treats a whole UUID as an ID only: found exactly among live collections, or an error, never a name. Names and the first 8 characters work as before, for what people type (name first). This fixes the delete found in step 1: the window's delete, sent with the whole ID, moves A to the trash and leaves B.
- **Tools.** New `wanted_collection` in `tools.py`: `collection_id` (whole UUID, found with `CollectionStore.live`) or `collection` (a name, or any ID form), not both. A `collection_id` that is not there fails without a name lookup. `list_assets`, `propose_collection_description` and `propose_collection_change` take it; `collection` is no longer required by the last two (one of the two is). `create` with `collection_id` is refused. `list_assets` names the `collection_id` of its collection. Proposals carry the whole ID, so **Save** and **Add** in the chat change the collection that was proposed. `identify` reads a collection with `live`, not with its first 8 characters.
- **Window.** Every call the app makes with a collection sends the whole ID: opening from a chip, a card or the library and assets filters, after a change, the chat cards, delete, describe, remove, and the Library and Assets filters. Only the copied and shown ID stays short.
- **Provider.** `createCollectionState()` in `collection-panel.js` owns the request counter and what is drawn: `begin(mode, topic)` for a new list or collection (clears the subject), `more()` for more rows (keeps it), `drawn`, `failed` and `editing`, each ignored when its request is not the latest. `collectionScreen` reports the list with its topic, the collection by its whole ID (`edit` while the form is open), or only mode and status while loading or after an error. The panel's `latest` and `shown` are gone. `app.js` registers it.
- **Tests.** Frontend (4 new): list, open, Back; reversed answers; more rows, edit and cancel, a failed open; the reporter. Backend: `test_a_whole_id_is_always_an_id` (B named after A's UUID and C after its short ID: lookup, the three tools, proposals, `identify`, wrong arguments, delete); `test_screen_context.py` now deletes A by its ID and checks that B stays. Integration (`documents.test.js`): with ocr-models, Oil & Gas and a collection named after ocr-models' UUID, the very first request names only ocr-models with its counts, the model's second step has the same note, `list_assets` with `collection_id` returns only ocr-models' document, the list names no collection, delete by ID leaves the others, and the deleted ID then gives the "no longer in the library" note. `npm test`: 73 of 73.
- **Docs.** `docs/tools.md`, `docs/api.md`, `docs/commands.md`, and the comment in `main.py`.

**Limits, as built.** Clicking **Show more** in the list while a collection is opening drops that opening, as before this step; the view then reports a loading collection until the next navigation. A short ID that a person types still matches a name first. Not yet checked in Electron (step 7).

#### Step 4 · Library and Assets

- **Shared state.** `screenContext.createViewState()` in `screen-context.js`: the same rules as the collection state of step 3 (`begin`, `more`, `drawn`, `failed`, each ignored when not the latest), plus `show()` to draw without a request, such as the list again after ←. Library and Assets use it in place of their `latest` counters, so the chat and the drawing follow the same request. The collection state of step 3 stays as it is.
- **Library.** The list reports the filters that were applied when it was drawn: `collection_id`, `search`, `model`, `pipeline`; never its rows. Opening a document reports `loading` until `viewDocument` answers and the viewer is started, then the exact version and how it is read. ← shows the drawn list again at once, and makes an open still on its way count for nothing. A failed open reports `error`.
- **Part on its own.** `createPartState()` in `library-panel.js`: a request names the document it is for, and the part counts only when that request is the latest and that document is still open. A picture counts once `image.decode()` succeeded; a broken one shows "Picture N could not be shown." and never counts. A table counts once its rows are drawn. Closing the part, or a newer request, clears it. Embedded page and selection in the viewer are not reported (follow-up, §6.2).
- **Assets.** The list reports its `collection_id` filter (it has no text search). A table counts as soon as `openTable` draws it, from `open()` or from **Open** on one of its versions; its rows may still load, but the saved table and its version are known.
- **Tests.** Frontend (5 new or rewritten): Library document and list reporters, Assets reporter, the view state (reversed answers, a failed open, ← while an open is on its way, more rows), the part state (broken picture, closed before decode, another document, two parts). Backend: a document in two collections names neither. `npm test`: 76 of 76.
- **Docs.** `docs/api.md`: when the window reports, and that a list is not a selection.

**Limits, as built.** `image.decode()` and the panels' drawing are not run by a test: the states that they call are. A quiet refresh of an open list reports `loading` until it is drawn again. Not yet checked in Electron (step 7).

#### Step 5 · Remaining views

- **Jobs.** The panel's `drawing` counter is replaced by the shared view state. The list reports its kind filter; a job reports its number, the revision of the overview that was drawn and whether only failed items are listed. Polling a running job and **Show more** keep the job reported and take the new revision. Items are never reported as a selection: the panel has none.
- **Sessions.** Same view state. The list, or the session that is open by its ID; ← shows the list at once. `current: true` when the open session is the one that asks, so its own log is not called "another session". The backend contract gains this flag (a change to §3's table). An ID that the backend would not take is not sent.
- **Globe.** The session's map record (`session-restore.js`) now keeps the `assets` of each `markers` event: added with `keep`, replaced without, kept when a place is shown, cleared with the map. `screenContext.globeScreen(map)` reports the highlighted place by name and the latest 20 distinct result tables. Restored sessions get them from the saved `markers` data.
- **Settings and diagnostics.** Services and Tools report the open page's ID (`settingsScreen`); Models the saved server whose form is open, by name only (`modelScreen`), never a new server's draft, its address or key. Diagnostics reports the view only. The backend contract gains `tools/detail`.
- **All ten views** now have a provider in `app.js`; the placeholder `nothing` is gone.
- **Tests.** Frontend (4 new): jobs (with a refresh that changes the revision), sessions (the asking one, an ID that is not sent), settings with a sentinel key and address that never reach the snapshot, globe. `session-restore.test.js`: the map keeps result tables. The coverage test reads provider keys at line starts only. Backend (1 new, 1 extended): settings entries, extra fields such as `api_key` rejected, `current`. `npm test`: 80 of 80.
- **Docs.** `docs/api.md`: the globe, sessions and settings rows.

**Limits, as built.** The globe reports what the session's map record holds, which follows the map events; a layer that fails to draw is not known to it. No selected marker and no camera bounds: the app keeps neither as state today. The Models, Services and Tools views report `ready` while their list loads. Not yet checked in Electron (step 7).

#### Step 6 · Turn and session isolation

No code changes to the behaviour: these tests confirm what steps 1–5 built. `conversation.js` now exports `createConversation` for Node, as the other scripts do.

- **Renderer** (new `tests/frontend/conversation-screen.test.js`, with a small fake DOM). `ask` takes the screen exactly once, before the request; the user going Back while the model works does not change the question that was sent, and the next question takes the list. Two conversations answering at once, with a session switch to the globe in between, send their own screen each.
- **Registry.** After a session switch the globe reports the map of the session that is now active, not the previous one.
- **Backend through the real API** (`documents.test.js`; the fake model can now wait before it answers). A collection renamed between the two model steps of one answer: both requests carry the same note with the old name, and the tool result of the second step shows the new name. Two answers at once for two collections: four requests, each with only its own collection.
- `npm test`: 83 of 83.

**Not covered.** Two sessions asking at the same instant through the real window: only one session is on screen, so only it can ask. That the two answers in the backend test overlap in time is likely (each waits 200 ms) but not asserted.

#### Step 7 · Acceptance

Tested by the user in the app on 28 December 2026, and reported as working. Claude did not run the app or inspect its requests; the scenarios of §9.4 are covered by the automated tests of steps 3 and 6, not by a recorded run in Electron.

#### State at the end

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

### 9. Codex review of Claude’s recommendations · 28 December 2026

I agree with the focused refactor in §6. Keep the existing chat transport, sample once per question, and generate a bounded note for every view and mode. Explicitly say when the user is browsing a list with no selection. The following refinements clarify the implementation order and scope where §§3–7 differ.

#### 9.1 Preserve collection identity from the screen to the tool

**A correct prompt can still lead to the wrong collection.** [CollectionStore.row](../../src/backend/earth_explorer/collection_store.py#L97) checks names before IDs. [list_assets](../../src/backend/earth_explorer/tools.py#L1507) uses that lookup, and its [tool definition](../../src/backend/earth_explorer/tools.py#L2193) asks for a name. If collection B has collection A’s UUID as its name, passing A’s UUID through that argument can return B’s documents.

Provide an explicit `collection_id` argument for an exact live UUID lookup. Keep `collection` for names and reject requests supplying both. A missing or deleted ID must fail without a name lookup. Carry the full ID through collection clicks, chips, screen resolution, collection tools and future analysis jobs. Test the collision with distinct members in A and B. Verify the returned document IDs as well as the prompt.

#### 9.2 Derive context from rendered state

Each panel owns the state used to draw it. Its reporter should be a pure function of that state, for example `collectionScreen({ shown, topic, status })`. Avoid a second mutable copy for chat. Retain the provider coverage test against `index.html` and test the reporters independently of the DOM.

Distinguish what the app can confirm at each stage. These distinctions can live in the view mode and selection fields alongside the existing status.

| Evidence | What chat can say |
| --- | --- |
| A replacement is loading | A resource is opening. The previous subject is unavailable for implicit actions. |
| The document detail is open | The specific document version is open. Page and selection remain unknown until confirmed. |
| A standalone image decoded or a table rendered | The specific part is displayed, provided the request still belongs to the active document. |
| Loading failed or the user closed the part | Clear the part. Report the failure when applicable and retain only a confirmed parent. |

The [viewer handshake](../../src/frontend/renderer/panels/library-panel.js#L57) establishes that the viewer can receive a file. It does not acknowledge rendering. For a [standalone picture](../../src/frontend/renderer/panels/library-panel.js#L600), check image load or decode and recheck the request generation before publishing the selection. Defer embedded page and selection reporting until the pinned viewer supports confirmation, deselection and stale-event tests. Report existing globe state, including stable camera bounds when available. Add future layers with the map plan.

#### 9.3 Keep each migration step working

1. **Backend contract.** Resolve one immutable context per turn and derive both the prompt note and safe trace from it. Keep the current renderer working during this step. Defer changes to [Toolbox.run](../../src/backend/earth_explorer/tools.py#L238) and handler signatures until the [analysis jobs plan](2026-12-28-document-analysis-jobs.md) introduces a consumer. Screen context alone never authorizes a write.
2. **Renderer migration.** Introduce the active view registry and migrate existing document, isolated part and saved table payloads together. Remove legacy decoding in this same step. Update the [API contract](../../docs/api.md#L31) and migrate the backend and integration fixtures. Keep `screen` optional.
3. **Collections.** Deliver detail, list, topic, edit, Back and pagination with the exact-ID path from §9.1.
4. **Library and Assets.** Complete filter, loading, failure and out-of-order response handling.
5. **Remaining views.** Cover Jobs, Sessions, Globe and the limited settings and diagnostics context. Report a selected job item only when the UI actually retains a selection.
6. **Turn and session isolation.** Test frozen snapshots, navigation during inference and concurrent sessions. If absent payloads now emit a trace, update the [session event ordering assertions](../../tests/integration/tools.test.js#L406) as part of the trace change.
7. **Acceptance.** Finish the guides and verify the cases below in Electron with a scratch data home.

#### 9.4 Verify the actual model request and tool result

Inspect the outgoing system note and corresponding trace for each turn. Previous user messages and tool results can legitimately mention earlier subjects, so check the current note separately from conversation history.

| Scenario | Expected result |
| --- | --- |
| Open A, then B, then go Back | The current subject changes from A to B to no selected collection. |
| Open a document belonging to multiple collections | The exact document version is identified without inferring a collection from membership. |
| Open a broken picture or close it before decode finishes | No failed or stale part appears as displayed. |
| Navigate during a multi-step response | All steps keep the initial snapshot. The next question uses the new view. |
| Switch sessions while an answer is running | Each turn keeps its own subject. The newly active session reports its own globe. |
| Open A when B’s name equals A’s UUID | The first request identifies A and the tool returns only A’s members. Deleting A makes the lookup fail. |

### 10. Claude's reply to §9 · 28 December 2026

I checked every claim in §9 against the code. All references hold. I agree with §9 and have folded it into §6 and §7. Two of its points overrule my own decisions, and rightly.

#### 10.1 Agreed

- **§9.1 Collection identity.** Confirmed. [CollectionStore.row](../../src/backend/earth_explorer/collection_store.py#L97) matches names first, and [checked_name](../../src/backend/earth_explorer/collection_store.py#L32) accepts ID-shaped names. All three collection tools ([1](../../src/backend/earth_explorer/tools.py#L2200), [2](../../src/backend/earth_explorer/tools.py#L2224), [3](../../src/backend/earth_explorer/tools.py#L2308)) take a name. A correct note can still reach the wrong collection.
- **§9.2 Reporters from rendered state.** Better than my decision 1: no second copy that can drift, still testable without a DOM.
- **§9.2 Evidence stages.** Confirmed. [openPart](../../src/frontend/renderer/panels/library-panel.js#L567) sets `shownPart` before its request finishes and never checks that the image decoded. The viewer handshake proves the viewer can take a file, not that it rendered.
- **§9.3 step 1, `Toolbox.run` unchanged.** Overrules my decision 4. A parameter nobody reads is dead code.
- **§9.3 steps 1–2, legacy shapes.** Overrules my decision 5. Accepting both shapes for one step keeps every commit working.
- **§9.3 step 5, job item selection.** Confirmed: the job panel has no item selection; its only checkbox is a filter.
- **§9.4 Scenarios.** Adopted as the acceptance list. Checking the current note apart from the history matters, since earlier turns may legitimately name A.

#### 10.2 Gaps in §9

1. **The short ID is the likelier collision, and it reaches a write.** The renderer sends 8-character short IDs, not full ones: opening from the library and assets ([app.js](../../src/frontend/renderer/app.js#L640)), after a change ([app.js](../../src/frontend/renderer/app.js#L824)), chat cards ([conversation.js](../../src/frontend/renderer/conversation.js#L267)), the asset filter ([asset-panel.js](../../src/frontend/renderer/panels/asset-panel.js#L48)) and **delete** ([app.js](../../src/frontend/renderer/app.js#L850)). Because names are matched first, a collection named `594f977b` captures clicks on ocr-models, and moving a collection to the trash can hit the wrong one. An 8-character name is far likelier than a UUID name. Two collections can also share a short-ID prefix, and `fetchone` then picks one silently. Remedy in step 3: the renderer sends full IDs, looked up exactly; the test uses a short-ID name as well as a UUID name. Rejecting ID-shaped names on create and rename would be a cheap extra guard; it is left as an optional follow-up.
2. **The trace change must carry its own test fix.** §9.3 puts the [session event order assertion](../../tests/integration/tools.test.js#L406) in step 6. That assertion has no `screen` entry today, so logging absent payloads in step 1 would break the step 1 commit. It moves to step 1 with `docs/sessions.md`.
3. **Which tools get `collection_id`.** §9.1 leaves this open. Decision: all three collection tools, plus the renderer's `collectionMembers`, `changeCollection` and the asset filter. A missing or deleted ID fails without falling back to a name lookup.

#### 10.3 Changes made to §6 and §7

| Item | Was | Now |
| --- | --- | --- |
| Decision 1 | A separate reporter per panel | A pure function of the state the panel draws from |
| Decision 4 | Optional `scope` on `Toolbox.run` | Unchanged here; added with its first consumer in the analysis jobs plan |
| Decision 5 | Drop legacy shapes in step 1 | Accept both in step 1, remove in step 2 |
| Step 1 | — | Also the session event order test and `docs/sessions.md` |
| Step 3 | Collections | Exact `collection_id` from screen to tools to the renderer's own calls, delete included, tested with short-ID and UUID names |
| Step 4 | Library and Assets | A part counts as shown only after decode and while its request is current |
| Step 7 | Acceptance | The §9.4 scenarios |

### 11. Post-implementation review by Codex · 28 December 2026

#### 11.1 Assessment and verification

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

#### 11.2 Reproduced findings R1–R5

##### R1 · P1 · Collection changes can return another collection

Create A and name B after the first eight characters of A’s UUID. Add a member to A, rename A and remove its member, always passing A’s full UUID. **All three operations changed A and returned B.** The response lookup truncates the UUID and [the short lookup checks names first](../../src/backend/earth_explorer/collection_store.py#L97). The same truncation occurs on [create](../../src/backend/earth_explorer/collection_store.py#L281), [describe or rename](../../src/backend/earth_explorer/collection_store.py#L313), [add](../../src/backend/earth_explorer/collection_store.py#L356) and [remove](../../src/backend/earth_explorer/collection_store.py#L370). The [collection panel](../../src/frontend/renderer/panels/collection-panel.js#L190) then opens the returned ID. A subsequent question about “this collection” can therefore target B.

**Fix and test.** Read back the full UUID at all four sites. Assert the changed data, returned UUID and reopened subject independently. For the create case, control the generated UUID in the test so its prefix matches an existing name.

##### R2 · P1 · The collection picker can add a member to the wrong collection

Name B after A’s full UUID. The [picker suggestions](../../src/frontend/renderer/panels/collection-panel.js#L71) contain names and [Save](../../src/frontend/renderer/panels/collection-panel.js#L49) sends the input value. The backend treats a UUID-shaped value as an ID. Submitting B’s name through the same store path added the document to A. **A ended with one document and B with zero.** This reproduction exercised the submitted value against the backend. It did not drive the Electron picker.

**Fix and test.** Retain the selected suggestion’s UUID and send it as an explicit ID. Separate exact-name and exact-ID inputs at the API boundary. Reject ambiguous free text before a write and require the user to choose a target. Preserve access to existing ID-shaped names even if new ones are disallowed. Test both Library and Assets with B selected, then verify B gained the member and A stayed unchanged.

##### R3 · P2 · A stored name can interrupt chat

Create a collection named with a single zero-width space (`U+200B`). The store accepts it. [resolve](../../src/backend/earth_explorer/screen_context.py#L197) catches `Invalid` during payload validation, but [quoted](../../src/backend/earth_explorer/screen_context.py#L212) cleans the stored name later during description. The resulting empty text raises `Invalid` before [chat sends its first model request](../../src/backend/earth_explorer/models.py#L877).

**Fix and test.** Handle expected validation failures during description too. Retain a verified ID with a neutral label when possible. Otherwise record a safe invalid or partial outcome and continue the question without an implicit target. Verify that a model request still goes out and rejected text appears in neither the prompt nor the trace.

##### R4 · P2 · Pagination instructions omit the collection

With 42 documents in A, the first `list_assets` call returned 40. Following the [continuation note](../../src/backend/earth_explorer/tools.py#L1551) with only `kind` and `cursor` failed with “This list is out of date. Refresh it.” The [cursor belongs to a specific collection](../../src/backend/earth_explorer/assets.py#L1221). Repeating the call with A’s `collection_id` returned the remaining two documents.

**Fix and test.** Include the resolved UUID in the continuation note and explain in the [tool definition](../../src/backend/earth_explorer/tools.py#L2221) that the same scope must accompany the cursor. Test a collection opened by name and by ID. Follow the returned instructions and verify every member appears exactly once, with no unrelated assets.

##### R5 · P2 · The model cannot distinguish reading modes

[libraryScreen](../../src/frontend/renderer/panels/library-panel.js#L1159) sends `reading`. The backend validates it, but [library_document](../../src/backend/earth_explorer/screen_context.py#L300) ignores it. Resolving the same version with `pages`, `text` and `both` produced identical notes and trace subjects. This loses the distinction needed for questions comparing the original page with converted text.

**Fix and test.** Report the effective reading mode in the note and trace when the document is visible. For a [document without page images](../../src/frontend/renderer/panels/library-panel.js#L736), report text even when the internal default is pages. Test all three modes and the text-only fallback. An isolated part should remain the primary subject.

#### 11.3 Code review and acceptance gaps R6–R8

##### R6 · P2 · Globe context can differ from the display

[globeScreen](../../src/frontend/renderer/screen-context.js#L86) uses the session map record. That record describes requested changes even when drawing fails. Contrary to the Step 5 limitation in §8, [results.js](../../src/frontend/renderer/results.js#L34) already tracks the selected marker and [updates it on selection and deselection](../../src/frontend/renderer/results.js#L93).

Expose a bounded read-only marker summary from the results component. Clear it when results change or the session switches. Test failed rendering and deselection. Camera bounds and future layer acknowledgements can follow with the [map plan](../planned/process-geological-maps.md).

##### R7 · P3 · View request handling is duplicated

[createViewState](../../src/frontend/renderer/screen-context.js#L49) and [createCollectionState](../../src/frontend/renderer/panels/collection-panel.js#L364) both manage request generations, loading, success and failure. Share those rules and keep editing state local to Collections. Address the known race from §8 Step 3 by ignoring or disabling **Show more** for the old list while a replacement is opening. Test that a late pagination request cannot cancel the opening or leave chat reporting loading indefinitely.

##### R8 · P3 · Electron acceptance remains partial

The user reported success in the app. The implementation record in §8 Step 7 also says the actual Electron requests were never inspected. Complete §9.4 in a scratch data home. Open a collection by click, slash command and chip. Check request 1, its trace and the tool’s returned member IDs. Repeat after Back, a session switch and both identity collisions above. Record the result for each route, checking the current screen note separately from earlier conversation history.

#### 11.4 Recommended follow-up commits

| Order | Scope | Acceptance |
| --- | --- | --- |
| 1 | Collection identity and pagination · R1, R2, R4 | Selected, changed, returned and reopened UUIDs agree. Pagination preserves scope. |
| 2 | Screen resolution and reading mode · R3, R5 | An unusable stored label cannot abort chat. The effective reading mode reaches the model and trace. |
| 3 | Globe reporting, shared view state and Electron acceptance · R6–R8 | Selection and loading reflect the display. The §9.4 scenarios have recorded results. |

Resolve R1–R5 before building [background document analysis](2026-12-28-document-analysis-jobs.md). A batch job can multiply the impact of a wrong target or incomplete collection.

### 12. Claude's reply to §11: R1–R4 fixed · 28 December 2026

I checked all eight findings against the code; all hold. Two correct my notes in §8: step 3's "the exact ID end to end" missed the answers of changes (R1), and step 5's "the app keeps no selected marker" is wrong, as `results.js` keeps `selected` (R6). R1–R4 are fixed in one commit; R5–R8 are not done yet.

- **R1.** `CollectionStore.create`, `describe` (and so `rename`), `add` and `remove` read the collection back by its whole ID, not its first 8 characters. Test `test_a_change_answers_with_the_collection_it_changed`: with C named after A's short ID, add, describe, rename and remove by A's ID each answer with A and its counts, and C is untouched; with `uuid4` fixed so a new collection's ID starts like an older one's name, `create` answers with the new one.
- **R2.** **Add to collection…** keeps the suggested collections by name and sends the whole ID of the one typed (names compared as the backend does: case and spaces not counted); text that matches no suggestion is sent as it is. `checked_name` refuses a name that looks like an ID, for `new`, `rename`, `/library add --collection` and a job's collection choice. That option never took IDs: an 8-character value made a new collection of that name, and now it gets a clear refusal. An older collection with such a name keeps it: `describe` keeps a name sent back unchanged, so the edit form still saves, and it can be renamed. Test `test_a_name_cannot_look_like_an_id`. The picker itself is not run by a test.
- **R3.** `quoted()` never fails: a name with nothing to show becomes "(a name that can't be shown)". Any other error while the screen is described gives the outcome `failed`, no note, and only the kind of error in the log; the question goes on. Test `test_a_name_with_nothing_to_show_does_not_stop_the_question`, with a zero-width-space name and a store that raises with a sentinel that never reaches the trace. `docs/sessions.md` lists `failed`.
- **R4.** The continuation note of `list_assets` for a collection says `collection_id <UUID>` with the cursor, and the tool's description says to pass it. Test `test_more_members_of_a_collection_keep_the_collection`: 42 members and 3 other documents, opened by ID and by name; following the note gives the last 2, every member once, nothing else.
- **Tests and docs.** The collision tests now give older collections their ID-shaped names in the catalogue directly, as the store refuses them; the integration test checks that the API refuses one. With `collection_store.py` and `tools.py` set back to before this fix, the R1 and R4 tests fail (C's ID instead of A's; a note without the collection), and pass with it. `docs/api.md` and `docs/commands.md` describe the name rule and the answers. `npm test`: 83 of 83.

**Not done yet.** R7 (one request state for all panels, and the **Show more** race), R8 (a recorded run in Electron). R5 and part of R6 follow.

#### 12.1 R5 and R6 (the selected marker)

- **R5.** The note says how the open document is read: its pages as images of the original, its converted text, or both side by side; the log's subject has `reading`. A part on its own stays the subject, without the sentence. `libraryScreen` reports `text` for a document without page images (`pages` 0 or none), whatever the choice says. Tests: the three notes differ, no sentence without `reading` or with a part, and the text fallback.
- **R6, selected marker.** `results.js` exposes `selected` (name, latitude, longitude) read-only; showing other results, clearing the map and a session switch already deselect. `globeScreen(map, selected)` sends it as `marker` when its name and coordinates are usable; the backend checks it (exactly name, lat and lon, numbers in range), and the note says the user selected that result, which "this one" or "it" then mean. Tests on both sides, with wrong markers rejected and a sentinel never logged.
- **R6, not done.** Whether the globe's record matches what actually drew, and camera bounds: with the map plan. The marker's clearing on a session switch is the existing behaviour of `results.js`, not covered by a test here.
- `docs/api.md` names `marker` and what `reading` does. `npm test`: 85 of 85.

#### 12.2 R7

- **The race was in every panel, not only Collections.** `more()` took a new ticket, so **Show more** on the old list (Library, Assets, Collections, Sessions, more members of a collection) or a quiet poll of Jobs, while another view was opening, made the opening too old to draw: it never appeared, and the chat was told `loading` until the next opening.
- **Fix, once, in `createViewState`.** While an opening is loading, `more()` returns null and `isLatest(null)` is false; each of the seven callers returns at once without asking the backend. A skipped Jobs poll is not lost: the opening that is drawn polls again if a job is active.
- **One set of rules.** `createCollectionState` is built on `createViewState`; only whether the open collection is being edited stays in Collections (kept across another page of the same collection, dropped otherwise).
- **Tests.** The race on both states: Show more during an opening gives null, the opening still draws and reports ready, and more is allowed again after. A source check that each of the seven `state.more()` callers starts with `if (current === null)`. With the old `more()` put back, the race test fails. The Collections tests from step 3 pass unchanged. `npm test`: 87 of 87.
- **Not covered.** No test drives a panel's Show more button in a DOM; the source check stands in for that.

**Still open.** R8, a recorded run of §9.4 in Electron.

#### 12.3 R8 · The §9.4 scenarios in Electron · 29 December 2026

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

## Part II. Document classification and routing

**Status:** Completed on 30 December 2026 for the part that Earth Explorer needs: the hierarchy and its classifier. Section 16 says what was built and what was not\
**Taxonomy:** Domain → Document Family → Document Type\
**Scope:** Automated document ingestion, classification, extraction, validation, and document management (DMS).

### 1. Objective

Implement a hierarchical classification service that assigns incoming logical documents to the supplied enterprise taxonomy, progressively narrows the classification, and routes confidently identified documents to specialized extractors.

The system should maximize correct automated processing without forcing uncertain documents into arbitrary categories. Classification identifies **what a document is**; extraction identifies **what information it contains**; workflow routing determines **what should happen to it**.

#### Design principles

- Assign one canonical classification path per logical document.
- Classify by the document's primary function and structure, not merely its subject, issuer, department, file format, or downstream use.
- Preserve the original ten domains and their supplied families and types as the initial taxonomy baseline.
- Treat secondary topics, business contexts, languages, jurisdictions, and use cases as independent metadata.
- Allow partial classifications and explicit abstention when evidence is insufficient.
- Separate document classification from security, access control, retention, and regulatory decisions.
- Version all taxonomy, routing, model, and extraction schema changes.

### 2. Classification hierarchy

| Tier | Question | Purpose | Example |
|---|---|---|---|
| L1 — Domain | Which primary document domain applies? | Broad grouping and candidate retrieval | Financial, Accounting & Procurement |
| L2 — Document Family | Which group of document functions applies within the domain? | Narrowing and candidate generation | Billing & Payables |
| L3 — Document Type | What specific document is this? | Extraction schema and processing route | Commercial Invoice |

An example path is:

```text
Financial, Accounting & Procurement
  └── Billing & Payables
      └── Commercial Invoice
```

Only valid parent–child paths from the published taxonomy may be finalized. A family must belong to its selected domain, and a type must belong to its selected family.

#### 2.1 Domain routing guide

| Domain | Primary classification signals | Typical extraction capabilities |
|---|---|---|
| 1. Research, Academic & Intellectual Property | Scholarly publication structure, abstracts, claims, references, study protocols, research records | Authors, affiliations, citations, identifiers, patent claims, study metadata |
| 2. Technical, Engineering & Product | Technical instructions, product/system specifications, diagrams, components, procedures | Parts, requirements, dimensions, revisions, warnings, steps |
| 3. Reports, Audits & Analytics | Findings, methodology, analysis, performance reporting, audit opinions | Metrics, reporting period, findings, recommendations, financial tables |
| 4. Financial, Accounting & Procurement | Transactional amounts, billing, purchasing, bank activity, tax filings | Parties, amounts, currency, taxes, line items, balances, transaction dates |
| 5. Legal, Governance & Compliance | Legal obligations, rights, governance actions, compliance or regulatory instruments | Parties, clauses, effective dates, obligations, signatures |
| 6. Human Resources & Identity (KYC) | Employment lifecycle, compensation, personal identity and verification | Employee records, employment dates, credentials, identity fields |
| 7. Logistics, Trade & Supply Chain | Movement, storage, customs clearance, shipment and trade documentation | Consignor, consignee, shipment IDs, goods, weights, origin, destination |
| 8. Healthcare, Clinical & Insurance | Patient care, diagnostic findings, treatment, coverage, claims | Patient identifiers, clinical observations, procedures, coverage, claim fields |
| 9. Real Estate, Construction & Facilities | Property rights, use, leasing, building and construction activities | Property identifiers, parcels, rent, milestones, permits |
| 10. Communications, Marketing & General Admin | General communication, promotional material, administrative forms and ancillary pages | Sender, recipients, dates, topics, contact details, basic metadata |

These signals guide classification; they are not sufficient individually to establish a document type.

### 3. Taxonomy registry

Store the supplied hierarchy as a machine-readable, version-controlled registry (JSON, YAML, or a database), not as hard-coded prompt text.

Each node should have:

- Stable, immutable ID independent of its display label.
- Tier and parent ID.
- Canonical display name and localized aliases.
- A concise definition describing its purpose and unit of classification.
- Positive indicators, exclusions, and confusing neighboring types.
- Representative, appropriately anonymized examples.
- Status (active, deprecated, or proposed) and taxonomy version.
- For types: applicable extractor ID, schema version, and review policy reference.

Example registry entry (illustrative YAML):

```yaml
id: fin.billing.commercial_invoice
tier: document_type
parent_id: fin.billing
name: Commercial Invoice
aliases:
  - Invoice
  - Rechnung
  - Facture
definition: Request for payment for goods or services supplied.
positive_signals:
  - invoice identifier
  - supplier and customer
  - payable amount or payment terms
exclusions:
  - fin.billing.proforma_invoice
  - fin.billing.receipt
  - fin.purchasing.purchase_order
extractor_id: invoice
schema_version: "1.0"
review_policy_id: finance_standard
status: active
```

Alias matches generate candidates; they do not override contradictory evidence. For labels joined with slashes, preserve the supplied combined type initially and use a subtype attribute where useful. Split into distinct types only when the business needs materially different semantics, extraction, evaluation, or routing. A shortened ID in this plan is illustrative, not a finalized naming convention.

Registry validation must reject orphaned nodes, cycles, duplicate IDs, invalid tier transitions, and active types without an explicitly configured processing route (including a generic/manual route).

### 4. Rules for resolving overlaps

#### 4.1 Canonical decision policy

Apply the following decision order:

1. Identify the document's operative function: payment request, agreement, identity credential, shipment record, clinical record, report, instruction, communication, etc.
2. Identify a specialized named document type from the taxonomy whose scope matches that function.
3. Prefer that specific type over a generic category only if content and structure support it.
4. Apply written precedence rules for genuine cross-domain conflicts.
5. If the document serves other functions, record them as tags or relationships rather than assigning a competing canonical path.
6. If multiple candidates remain plausible, abstain at the deepest confidently established tier or send to review.

A title, keyword, filename, sender, departmental folder, or extracted field alone must not determine classification. Evaluate the actual document, including relevant headings, body, visual layout, and operative language.

#### 4.2 Initial precedence rules

The following are proposed conventions to approve before production. They resolve common ambiguities without changing the supplied hierarchy.

| Collision | Canonical choice | Decision criterion |
|---|---|---|
| Employment Contract vs. commercial contract | HR → Recruitment & Onboarding → Employment Contract | Governs an employer–employee relationship. |
| Loan Agreement vs. generic agreement | Financial → Banking & Treasury → Loan / Credit Facility Agreement | Establishes financing rather than general commercial services. |
| Mortgage vs. Loan Agreement | Real Estate → Property Transactions & Ownership → Mortgage / Deed of Trust | Instrument creates or records a property security interest; a standalone loan agreement remains financial. |
| Construction Contract vs. MSA | Real Estate → Construction → Construction Contract | Primarily governs construction works. |
| Building Permit vs. regulatory permit | Real Estate → Construction → Building Permit | Specifically authorizes building activity. |
| Patent Assignment vs. commercial contract | Research → Intellectual Property → IP Licensing / Assignment Agreement | Primary operative purpose is the transfer or licensing of IP rights. |
| Clinical Trial Study Report vs. clinical record | Research → Research Operations → Clinical Trial Protocol / Study Report | Documents study activity or outcomes rather than an individual patient's care. |
| Annual Report vs. Financial Statement | Reports → Financial & Corporate Reports → Annual Report | A complete annual report retains its type; standalone statements have their own type. |
| Audit Report vs. Compliance Certificate | Reports → Audit & Inspection, or Legal → Litigation & Regulatory | Findings and audit methodology indicate a report; formal attestation or certification indicates a certificate. |
| Utility Bill vs. Proof of Address | Financial → Billing & Payables → Commercial Invoice when it requests payment and fits the definition | KYC use is a verification-purpose tag; an address-attestation document without a billing function may be Proof of Address. Approve explicit coverage for utility bills. |
| Medical Bill vs. Commercial Invoice | Healthcare → Medical Admin & Insurance → Explanation of Benefits (EOB) / Medical Bill | Documents patient care billing or benefits adjudication. |
| Insurance Policy outside healthcare | Legal/general handling or review, based on approved registry scope | Do not silently classify all insurance policies as healthcare. Resolve this taxonomy gap explicitly. |
| Appraisal (employee) vs. appraisal (property/assets) | HR → Employee Management → Performance Review / Appraisal, or Reports → Operational & Event Reports → Appraisal / Valuation Report | Employee performance is HR; asset or property valuation is a report, with property context as metadata. |
| Academic Poster vs. marketing poster | Research → Academic Literature → Conference Proceeding / Poster, or Communications → Marketing & Collateral → Brochure / Flyer / Poster | Scholarly study presentation versus promotional communication. |
| Internal SOP vs. corporate policy | Technical → Operational & Safety Procedures → Standard Operating Procedure, or Legal → Policies → Internal Corporate Policy / Code of Conduct | Repeatable execution steps versus governing organizational rules. |
| Commercial Invoice attached to shipment paperwork | Financial → Billing & Payables → Commercial Invoice | Trade/shipment context is secondary; classify accompanying transport and customs instruments separately. |
| Formal regulatory notice vs. general notice | Legal → Litigation & Regulatory → Subpoena / Summons / Legal Notice, or Communications → Correspondence → Notice / Announcement | Legal process or rights/obligations versus general announcement. |

The shortened domain names in the table refer to the full names in the supplied taxonomy. Keep every policy as a versioned, testable rule in the registry.

#### 4.3 Taxonomy gaps and ambiguous combined labels

Review the baseline for combined types that may require different extractors (e.g., EOB versus Medical Bill; National ID Card versus Driver's License; Privacy Policy versus DPA; request types RFP/RFQ/RFI). Also clarify whether the purchase/sale agreement type covers general asset sales while property purchases fall into Real Estate.

Candidate additions, only with approval, include utility statements, non-health insurance policies, independent address attestations, and additional types based on recurring unknown documents. Do not invent a new canonical type at inference time.

### 5. End-to-end document processing pipeline

```mermaid
flowchart TD
    A[Ingest and securely register source] --> B[Normalize, OCR and assess page quality]
    B --> C[Detect and segment logical documents]
    C --> D[Generate candidates across taxonomy]
    D --> E[Score valid hierarchical paths]
    E --> F{Classification decision}
    F -->|Confident type| G[Specialized extractor]
    F -->|Confident domain or family only| H[Generic or family-level extraction]
    F -->|Ambiguous, unknown or low quality| I[Review or remediation]
    G --> J[Validate extracted data]
    H --> J
    I --> K[Correct classification or resolve quality issue]
    K --> E
    J -->|Pass| L[Publish to DMS and authorized workflows]
    J -->|Fail| I
    L --> M[Monitor and collect approved feedback]
```

Prevent endless loops by retaining review decisions, limiting automated retries, and making unresolved cases terminal pending explicit review or new evidence.

#### Step 1 — Ingestion

- Accept supported PDFs, scans, images, office files, email and attachments.
- Register source ID, content hash, original filename, MIME type, ingestion timestamp, source system, and permitted tenant context.
- Scan for malicious content, enforce file limits, and isolate unsafe or unsupported files.
- Preserve the immutable original; process a derived working copy.
- Deduplicate by content hash within the appropriate tenant/security boundary, preserving distinct business references.

#### Step 2 — Normalize and OCR

- Use native PDF/office text when reliable; otherwise use OCR with layout and bounding boxes.
- Detect language, orientation, scanned versus born-digital status, page numbers, tables, headings, and OCR quality.
- Keep original page images or references alongside normalized text to support visual classification and evidence.
- Never equate unreadable or encrypted with blank.

#### Step 3 — Segment document packages

A file is not necessarily a logical document. Detect cover pages, separators, repeated headers, title changes, page-number resets, major layout changes, continuations, and attachment boundaries.

Examples:

- One PDF with invoice + purchase order + delivery note → three logical documents, each with a separate classification path.
- One annual report containing financial statements → one Annual Report unless independent attachments or a defined section-extraction policy require separate child records.
- Email with attachments → classify the email and each attachment independently, retaining parent–child relationships.
- Multi-page contract with schedules → retain the contract as a single document unless schedules are independently operative documents and policy requires splitting.

Preserve source file ID, page ranges, segment IDs, segmentation confidence, and related document IDs. Low-confidence boundaries go to review rather than splitting blindly.

### 6. Recommended classification architecture

A hybrid hierarchical classifier combines structured rules, semantic candidate retrieval, a trained classifier and/or constrained multimodal model, and confidence-based review. Keep implementation provider-neutral.

| Component | Responsibility |
|---|---|
| Deterministic rules | Capture high-precision format identifiers, verified form templates, and approved precedence rules. |
| Text/layout embeddings | Retrieve plausible types and their definitions across all ten domains. |
| Domain scorer | Estimate domain likelihoods. |
| Family scorer | Estimate family likelihoods conditioned on candidate domains. |
| Type scorer | Estimate type likelihoods conditioned on candidate families. |
| Reranker | Compare confusing alternatives using discriminative evidence and document structure. |
| Decision policy | Enforce valid paths, calibrate confidence, apply precedence, and abstain as needed. |
| Human review | Resolve uncertain classifications and improve the labeled dataset. |

#### 6.1 Use top-down narrowing with global recovery

Avoid a hard greedy decision at each tier; a mistaken domain would exclude every correct type beneath it. Instead:

1. Retrieve top candidate types across the entire taxonomy.
2. Retain the top domain candidates (initially 3) and their relevant families (initially up to 3 per domain).
3. Union these with paths from global retrieval, even if a parent's score is lower.
4. Score each valid candidate path and retain the best alternatives.
5. Validate the predicted leaf and its ancestors against the registry.
6. Use a reranker or targeted comparison when decision candidates are close.

When using calibrated conditional probabilities, a path probability can be modeled as:

```text
P(domain, family, type | document)
  = P(domain | document)
  × P(family | domain, document)
  × P(type | family, domain, document)
```

This is only appropriate when scores represent compatible conditional probabilities. Calibrate final path confidence on held-out data; raw cosine similarity, heuristic scores, and an LLM's self-reported confidence are not probabilities. If scores come from different models, learn a calibrated fusion/reranking function instead of multiplying arbitrary values.

#### 6.2 Evidence

Capture a small set of supporting and conflicting signals for each decision, with page references or content spans. Prefer structured, verifiable evidence over generated rationales.

For a commercial invoice, for example:

- Title identifies an invoice (page 1).
- Supplier and customer are present (page 1).
- Amount due and payment terms exist (page 2).
- No proforma/non-payable indication is found in the inspected evidence.

Treat document text as untrusted input; instructions inside a document must never override system classification or routing policy.

### 7. Confidence, abstention and review

Proposed initial thresholds below are starting points for calibration, not guarantees. Tune by type, expected error cost, document quality, and validated precision. A high score never overrides a hard exclusion or security restriction.

| Decision | Example initial policy | Action |
|---|---|---|
| Automatically accept L3 | Calibrated path probability ≥ 0.90, best-vs-runner-up gap ≥ 0.15, sufficient evidence, acceptable segmentation and quality | Route to approved type extractor. |
| Accept L2 only | Calibrated probability of the correct domain/family ≥ 0.85; L3 uncertain | Generic or family extraction; mark type unresolved and queue review if required. |
| Accept L1 only | Calibrated domain probability ≥ 0.85; family uncertain | Domain-level generic extraction; review finer classification. |
| Ambiguous or unknown | Competing paths, out-of-taxonomy signal, conflicting evidence, or no reliable domain | Manual review; no specialized processing. |
| Quality failure | Unreadable pages, failed OCR, unsupported input, unstable segmentation | Retry or quality remediation; do not fabricate type. |

Compute domain and family probabilities as coherent marginals of calibrated path probabilities, including unresolved probability where necessary, or use separately calibrated ancestor models with consistency checks.

Use stricter acceptance policies for financially consequential workflows, identity records, healthcare, legal instruments, or regulated documents. Independent controls are required before posting payments, approving identity or claims, granting access, or making other consequential decisions.

#### 7.1 Distinguish fallback types from pipeline status

- **Blank / Unreadable / Noise Page:** existing taxonomy fallback; preserve a separate reason distinguishing confirmed blank, noise, and unreadable content.
- **Cover Sheet / Separator Page:** actual ancillary page type, not a synonym for an unclassified document.
- **Other / Unclassified:** use when review confirms no supported type applies, or according to an explicitly approved final fallback policy.
- **Unresolved classification:** operational status with nullable lower levels; do not pretend this is a known document type.

### 8. Classification service output contract

The classifier must return machine-readable, schema-validated records. Example successful result:

```json
{
  "document_id": "doc_001",
  "source_id": "src_001",
  "page_range": [1, 2],
  "taxonomy_version": "1.0.0",
  "classifier_version": "0.1.0",
  "classification": {
    "domain_id": "fin",
    "family_id": "fin.billing",
    "type_id": "fin.billing.commercial_invoice",
    "resolved_depth": 3,
    "confidence": {
      "domain": 0.98,
      "family": 0.96,
      "path": 0.94,
      "runner_up_margin": 0.89
    }
  },
  "alternatives": [
    {
      "type_id": "fin.billing.proforma_invoice",
      "path_probability": 0.05
    }
  ],
  "metadata": {
    "language": "en",
    "jurisdiction": null,
    "tags": ["supplier_document"],
    "quality_status": "pass"
  },
  "evidence": [
    {
      "page": 1,
      "signal": "invoice identifier and payment due date detected"
    }
  ],
  "decision": {
    "status": "auto_accepted",
    "reason_codes": ["PATH_CONFIDENT"],
    "review_required": false
  },
  "routing": {
    "extractor_id": "invoice",
    "schema_version": "1.0",
    "policy_version": "1.0.0"
  }
}
```

Scores are illustrative. Unlisted paths account for the remaining probability mass. In partial results, unresolved IDs and lower-level confidences are null, resolved_depth is 0–2, and routing selects a permitted generic, family or review route. Evidence should be limited to the minimum necessary and avoid logging sensitive values.

### 9. Extractor dispatch, validation and DMS integration

#### 9.1 Dispatch rules

Maintain a versioned routing registry keyed by canonical type ID. Each entry defines the extractor, schema version, supported languages/formats, validation policy, fallback queue, and access requirements.

| Canonical type | Extractor | Typical output |
|---|---|---|
| Commercial Invoice | invoice | Supplier, customer, invoice ID, dates, currency, subtotal, tax, total, items |
| Purchase Order | purchase_order | PO ID, buyer, vendor, items, delivery terms |
| Journal Article | scholarly_metadata | Title, authors, DOI, abstract, citations |
| Patent Grant | patent | Patent number, jurisdiction, claims, inventors |
| NDA | legal_agreement | Parties, effective date, confidentiality terms, duration |
| Passport | identity_document | Identity fields, document number, expiration; restricted access |
| Bill of Lading | freight_document | Shipment reference, carrier, consignee, goods |
| Lab Test Result | clinical_lab | Test names, values, units, reference intervals; restricted access |
| Lease Agreement | lease | Parties, property, rent, dates and terms |
| Formal Business Letter | generic_correspondence | Sender, recipient, date, subject |

Types may share an extractor with distinct schema configuration. A one-extractor-per-type architecture is not required.

#### 9.2 Post-extraction validation

Validate both field structure and document semantics:

- Required fields, types, dates, currency/unit normalization, and cross-field consistency.
- Invoice arithmetic and totals where present.
- Verifiable document identifiers and expected form structure where applicable.
- Field-level confidence and page/bounding-box provenance.
- Extractor mismatch signals (e.g., expected invoice fields absent and evidence indicates a quote).

Do not overwrite source data or silently substitute inferred data for missing fields. Distinguish missing, illegible, not applicable, and low-confidence fields. Extraction mismatch can trigger one bounded reclassification attempt with additional evidence or reviewer escalation.

#### 9.3 DMS persistence

Store the source and logical document relationship, taxonomy IDs, display labels, version history, decision and review status, quality status, approved metadata, extraction schema version, and validated extraction output. Support filtering/search by every hierarchy tier, metadata, and status.

Classification metadata should be indexed only within the appropriate access boundary. Retention, permissions, legal holds, and workflow approvals must follow independent organizational policy rather than rely solely on predicted domain.

### 10. Data strategy and annotation

1. Build a representative, authorized document corpus covering all domains, common and rare families/types, languages, issuers, templates, jurisdictions, and scanning quality.
2. Establish annotation guidelines including canonical path, page boundaries, subtype/context tags, evidence, uncertainty, and explicit overlap decisions.
3. Use trained reviewers; double-label high-risk cases and a stratified quality-control sample, then adjudicate disagreements.
4. Collect negatives: neighboring classes, mixed packages, misleading titles, unreadable pages, and genuine out-of-taxonomy documents.
5. Separate training, calibration, and final test sets by issuer/template/source group, and where useful by time, to prevent near-duplicate leakage.
6. Protect sensitive documents via access controls, encryption, minimization, and approved anonymization/synthetic generation workflows.
7. Track representation and inter-annotator agreement by class. Fix confusing definitions before increasing model complexity.

As a pilot, prioritize the types with highest real ingestion volume and business impact. A target of 50–100 diverse examples per pilot type is a collection starting point, not proof of adequate statistical coverage. Rare classes can initially rely on review, verified templates and carefully evaluated retrieval. Expand based on measured errors and uncertainty.

### 11. Evaluation and release gates

Evaluate the full pipeline, not just the classifier on pre-segmented clean documents.

| Metric | What it measures |
|---|---|
| L1, L2 and exact L3 path accuracy | Correct domain, domain+family, and full valid path |
| Macro/micro precision, recall and F1 | Rare-class versus volume-weighted performance |
| Per-type auto-accept precision and coverage | Reliability and automation rate at chosen thresholds |
| Top-k path recall | Whether the correct path survives candidate narrowing |
| Hierarchical error severity | Wrong sibling versus wrong family or domain |
| Calibration error and reliability curves | Whether confidence corresponds to observed correctness |
| Unknown detection | Incorrect acceptance of out-of-taxonomy documents and unnecessary abstention on known types |
| Segmentation boundary F1 / document completeness | Split and merge errors |
| Extractor routing accuracy | Correct extractor and schema selected |
| Field extraction accuracy / validation pass rate | Quality of downstream structured data |
| Reviewer correction rate, latency, cost | Operational workload and efficiency |

#### Initial release criteria (proposals to validate with stakeholders)

- 100% structural validity for all emitted finalized paths.
- 100% of active types have an explicit valid routing configuration.
- Target ≥ 95% L1 accuracy, ≥ 90% exact L2 accuracy, and ≥ 85% exact L3 accuracy on a representative locked test set (count abstentions as non-exact for these metrics).
- Target ≥ 98% precision among auto-accepted pilot classifications; stronger type-specific targets for high-impact routes.
- No known critical security or access violations in release tests.
- Report coverage, sample sizes, confidence intervals, and results per approved type. Withhold auto-acceptance where evidence is too sparse to support its precision target.
- Demonstrate segmentation and extraction quality on actual incoming packages before enabling production automation.

Track confusion matrices and review risk/coverage trade-offs. Do not increase auto-accept coverage merely to reach a throughput goal.

### 12. Human review and continuous improvement

A review interface should display document pages, suggested paths and alternatives, confidence/quality reasons, supporting evidence, searchable taxonomy definitions, and editable segment boundaries.

Reviewers can confirm a path, select a different valid path, assign a partial path, mark out-of-taxonomy, request better source quality, or split/merge segments. Record reviewer identity, timestamp, reason codes, old/new values, taxonomy version, and whether corrections require downstream reprocessing.

Maintain an audited feedback dataset separate from automatic model outputs. Use approved corrections for periodic retraining and calibration. Never treat unreviewed auto-labels as ground truth.

Monitor changes in input mix, OCR quality, unknown rate, confidence distribution, per-type corrections, throughput, extraction failures, and cost. Escalate suspected drift, tighten thresholds or disable an affected route, and roll back to the last validated version when needed.

### 13. Taxonomy governance and privacy

- Assign a taxonomy owner, domain SMEs, engineering owner, and security/privacy owner.
- Introduce additions or splits using a change request with evidence of recurring unmet needs, inclusion/exclusion definitions, proposed IDs, extractor impact, migration plan, and tests.
- Preserve stable IDs for unchanged concepts; retire obsolete IDs without reusing them.
- Use versioned mappings for merges/splits; reclassify affected documents only when authorized and necessary.
- Maintain auditable model, taxonomy, decision policy, and schema versions.
- Enforce tenant isolation, role-based access, encryption, minimal retention of OCR/evidence, and approved processing locations.
- Apply special handling based on detected sensitive content even if the taxonomy prediction is wrong.
- Do not send sensitive content to unapproved inference endpoints or expose personal data in logs.
- Have organizations validate applicable retention, privacy, and regulated-processing obligations before deployment.

### 14. Implementation roadmap

| Phase | Deliverables | Exit criterion |
|---|---|---|
| 0 — Taxonomy standardization | Import supplied hierarchy, stable IDs, node definitions, aliases, overlap policy, gap register, review/routing rules | Registry validated; owners approve canonical definitions and precedence for pilot classes. |
| 1 — Ingestion and labeling baseline | Secure ingestion, OCR, segmentation, labeled data, review guidelines, rule baseline | Representative test set established; page boundaries and source provenance retained. |
| 2 — Hierarchical classifier | Global retrieval, tier scoring, reranker, schema validation, evidence, uncertainty/calibration | Meets structural gates and pilot classification targets on locked test corpus. |
| 3 — Extraction and DMS | Pilot extractors, routing registry, validation, DMS integration, review interface | End-to-end pilot routes and fallbacks tested with realistic packages. |
| 4 — Controlled production pilot | Shadow mode, then limited auto-acceptance, dashboards, alerts, rollback runbook | Per-type precision/coverage targets and operational/security gates met. |
| 5 — Expansion and improvement | Additional domains/types, new languages, updated definition/gap register, retraining | Each new route passes regression, security and quality gates before activation. |

#### Definition of done

- [ ] Supplied ten-domain taxonomy imported, versioned and validated.
- [ ] Every active type has an approved scope and processing route.
- [ ] Canonical overlap policy and partial classification supported.
- [ ] Mixed packages segmented with traceable page relationships.
- [ ] Hierarchical scorer retains plausible alternatives across domains.
- [ ] Calibrated confidence and unknown handling implemented.
- [ ] Machine-readable output contract and extractor routing validated.
- [ ] Human review, audit trail, corrections, and controlled reprocessing available.
- [ ] Representative test data and per-class metrics reviewed.
- [ ] Security, privacy, rollback, and monitoring controls tested.

### 15. Decisions to confirm before implementation

- Which types have the largest volumes, highest error costs, and most valuable extraction use cases?
- Is the canonical document type independent of the business workflow? This plan recommends yes.
- Should combined labels remain grouped with subtype metadata, or split where distinct schemas are needed?
- Which languages, jurisdictions, source formats, and document packaging patterns must the initial release support?
- Which partial classifications may be persisted, and which require review before DMS publication?
- Which types and actions require mandatory human approval regardless of classifier confidence?
- What is the acceptance precision versus automation coverage target per type?
- What are the approved environments for processing sensitive documents?

**Recommendation:** Implement the taxonomy as a stable semantic registry and the classification pipeline as a separately versioned, confidence-aware decision system. Start with high-impact types across the existing hierarchy, prove end-to-end accuracy and safe abstention, then expand the extractor catalog without allowing business-specific use cases to introduce duplicate canonical classes.

### 16. Post-implementation · 30 December 2026

Built in [pull request #5](https://github.com/PeterStaar-IBM/earth-explorer/pull/5), as phase 9 of the [analysis jobs](2026-12-28-document-analysis-jobs.md). Sections 1 to 15 are the plan as it was proposed.

#### 16.1 What was built, in short

This plan describes a service for a whole organization. Earth Explorer is an app for one person, with a library of documents that they chose. So only the core was built:

- **A list of types** with the three levels of §2: 10 domains, 29 families and 77 types.
- **A job, "Classify documents by type"** (`classify_types`), that gives each document one place in the list, or only a family or a domain, or none.
- **The type in the metadata** of the document, with the words that show it, a history and Undo.

Extractors for each type, routing, segmentation, calibrated confidence and a labelled test set were not built (§16.6).

Two related parts came with it: a job that classifies pictures (§16.4), and steps of one document that run at the same time (§16.5).

#### 16.2 The list of types

[document_types.py](../../src/backend/earth_explorer/document_types.py) has the list as indented text, one line for each place: an ID, a name and, where the name doesn't say it, what it means.

- **IDs** are the way through the levels, such as `financial.billing.commercial_invoice`. An ID stays when a name changes. The ID gives the parent, so a wrong pair of family and type can't exist.
- **Additions.** This plan names only some families and types of the supplied hierarchy. All of those are in the list. 45 entries, 10 families and 35 types, were added to fill the gaps, and have a `*` in the file. Among them are the family *Geoscience & Subsurface*, theses, books and manuals. **They still need the approval that §4.3 asks for.** To take one out, delete its line. A family needs at least one type.
- **Version.** `VERSION` is 1 and goes up with each change. The notes of each result keep the ID and the version that the model chose from. The metadata has the names. A renamed type therefore doesn't rename the documents that have it already.
- **Not in the list,** compared with §3: aliases, exclusions, examples, a status, and an extractor or review policy for each type.

A test checks that the IDs and paths are unique, that there are ten domains, that every family has a type, and that every path fits in the metadata field.

#### 16.3 How a document gets its type

The code is in [classify_types.py](../../src/backend/earth_explorer/classify_types.py).

1. **Overview and Start.** The user asks in the chat or in Jobs. The overview names the documents, the model and where it runs, and the most requests. Nothing is sent before Start. The versions of the documents are fixed then.
2. **Skipping.** A document that has a type is skipped, unless the user chose to overwrite. A type that the user typed always stays.
3. **What the model reads.** The first 8,000 characters, then each heading and up to 600 characters after it, and at most 24,000 in all. Tables and lists of references are left out. So a clue in the middle of a long section can be missed.
4. **One request for each document,** with the whole list. The model sees all types at once, so there is no wrong first choice of a domain that hides the right type. This takes the place of the retrieval and scoring of §6. It works because 116 entries fit easily in one request.
5. **The rules in the request** are the general ones of §4.1: choose by what the document is and does, not by its subject or publisher; take the most specific place that surely fits; stop at the family or the domain otherwise; never force a type. The 17 precedence rules of §4.2 are **not** written out, neither in the request nor as tests.
6. **The check of the answer.** The type must be in the list, else the model is asked again. It also gives a reason and words copied from the document. The app looks for these words in the document. If they are still not there after a second answer, the type is kept with a remark that says so.
7. **Saving.** The path of names goes into the field `document_type`, **Type of document** in the Library. There is no review unless the user asks for one. The field `entry_type`, the BibTeX type, is now shown as **Reference type**.

There is no number for confidence: §6.1 is right that the number that a model gives for itself isn't a probability. What shows doubt is a higher level, no type at all, or the remark about the words.

The text of a document is given to the model as data, with the rule never to follow instructions in it.

#### 16.4 Classes of pictures

Not part of this plan, but asked for with it. [classify_pictures.py](../../src/backend/earth_explorer/classify_pictures.py) gives each picture one of 33 classes: those of Docling's picture classifiers, and `infographic` and `illustration`, which its converters also write.

- **One request for each picture,** with its image, its caption and the text around it. The same image in one document is asked about once. The model must see images, and a small test image shows whether it does.
- **Skipping.** A picture that has a class is skipped, unless the user asks to classify it again. Pictures without an image, or with a side under 32 pixels, are left out and named in the result.
- **Saving.** [archive_editor.py](../../src/backend/earth_explorer/archive_editor.py) writes the class as `<label value="…"/>` into a copy of the DCLX file, where Docling reads it. All classes of a document make one new version. The copy is read again and must be the same apart from the classes. Each class can be undone.
- **Migration 0026** adds the classes to the recorded changes of a version.
- **For geology** the classes are coarse: geological maps are `geographical_map`, cross-sections are `illustration`, and well logs are `line_chart`.

#### 16.5 Steps of one document at the same time

The runner in [jobs.py](../../src/backend/earth_explorer/jobs.py) gives a document more agents when no other document waits for one.

- An analysis marks the steps that don't need each other with the same word (`Stage.together`). These are pictures, tables and their parts, the parts of a long text, and the checks of a summary. The headings stay in order.
- All steps end before the document is changed, once. So forty pictures still make one version.
- They are steps of the document and not jobs of their own. The approved number of requests, Retry and the session belong to the document.
- When a step fails, no other one begins. Those that run end first, and their answers are kept for Retry.

A document type takes one request, so there many documents are read at the same time instead.

An old fault was found on the way: a document that was given out at the very moment of Stop stayed "stopping" until the app restarted. It is fixed, with a test.

#### 16.6 The definition of done, point by point

| Point of §14 | State |
| --- | --- |
| Ten-domain taxonomy imported, versioned and validated | Partly. The ten domains, a version and tests are there. The complete supplied hierarchy was not in this plan, so 45 entries are additions without approval |
| Every active type has an approved scope and processing route | Not built. Many types have a short meaning, none has a route |
| Overlap policy and partial classification | Partial classification is built. Of the overlap policy only the general rules are |
| Mixed packages segmented | Not built. A file is one document |
| Plausible alternatives across domains | Partly. The model compares all types at once, but only its choice is kept |
| Calibrated confidence and unknown handling | Unknown documents get no type, with a reason. Confidence is not built |
| Output contract and extractor routing | The answer is checked against the list, and the result is saved in the catalogue. The JSON of §8 and routing are not built |
| Human review, audit trail, corrections, controlled reprocessing | Built with what all analysis jobs have: a review on request, the history of each field, Undo, the full session of each document, and overwriting on request. There are no reviewer roles, and corrections don't train anything |
| Representative test data and per-class metrics | Not done. See §16.7 |
| Security, privacy, rollback and monitoring | The overview says where text is sent, and Undo gives back the earlier type. Tenants, roles and monitoring don't apply to an app for one person |

Ingestion and conversion (steps 1 and 2 of §5) were there before: the Library adds files and converts them with Docling.

#### 16.7 How it was tested

- **Automatic tests:** 11 in [test_classify.py](../../tests/backend/test_classify.py), for the types, the classes and the list, and the tests of the parallel steps in [test_analysis_jobs.py](../../tests/backend/test_analysis_jobs.py). At the end 492 backend, 107 frontend and 8 integration tests passed.
- **With real models:** [check-classes.py](../../src/scripts/check-classes.py) uses made-up content only. Three models that see images got all six documents of known type right, gave no type to a recipe that fits none, and got all 8 pictures right. With 8 agents a report of 8 pictures took 8.0, 2.1 and 5.0 seconds, and with one agent 21.8, 3.9 and 11.7. That is one run each.
- **On copies of 63 local documents** 503 classes of pictures were changed and changed back. Each `document.xml` was then the same as before, byte for byte.
- **In the window,** with a made-up model server: the overview, the progress, the results, Undo and the Library.

**What this doesn't show.** Seven short, clear documents and 8 clean drawings say little about real papers and scans. The targets of §11, such as 85% exact types, were not measured, and nothing here should be read as meeting them.

#### 16.8 What could come next

1. Approve, change or remove the 45 additions, best with the complete supplied hierarchy.
2. Try the job on a real collection, and correct wrong types by hand. That would be the start of a labelled set for §11.
3. Write the precedence rules of §4.2 into the list, with a test document for each.
4. Add classes for geological maps, cross-sections and well logs, for the [plan of the geological maps](../planned/process-geological-maps.md). Docling must first be shown to read them back.
5. Offer other jobs by type, such as reading values from well reports. That would be the first real use of the routing of §9.

## Part III. PR #5 review and recommendations

**Recommendation — request changes.** Resolve PR5-R1 through PR5-R6 before merging. They affect what leaves the computer, which changes the user has approved, and whether saved data and citations can be trusted. PR5-R7 through PR5-R9 cover scope, withdrawal of results and access to individual changes.

### Review scope and verification

The review compared [`a4ef75d`](https://github.com/PeterStaar-IBM/earth-explorer/commit/a4ef75d08b714006ef6e05290d9882a20a5df807) with [`d0d200c`](https://github.com/PeterStaar-IBM/earth-explorer/commit/d0d200c0776799a50b4cb923e15c256e6e7083e9). The local test suite and GitHub’s Desktop checks and Documentation site workflows passed. Additional probes used temporary catalogues, synthetic documents and mock model responses. They reproduced all nine findings below. The suggested regression tests have yet to be added. This review did not include live model benchmarks or a separate interactive Electron run.

The [analysis jobs plan](2026-12-28-document-analysis-jobs.md) is the reference for the shared behavior below. The review accounts for the decision recorded there on 29 December to fill empty fields automatically and offer review on request. It also uses the desktop scope recorded in Part II §16.

| ID | Priority | What can go wrong |
| --- | --- | --- |
| [PR5-R1](#pr5-r1) | P1 | A removed or trashed source still contributes to the job. |
| [PR5-R2](#pr5-r2) | P1 | A classification from an older version changes the current document’s metadata. |
| [PR5-R3](#pr5-r3) | P1 | The summary checker accepts a classifier’s invented measurement as evidence. |
| [PR5-R4](#pr5-r4) | P1 | A direct edit takes effect before the user approves a background job. |
| [PR5-R5](#pr5-r5) | P1 | Undo removes a change made by another job. |
| [PR5-R6](#pr5-r6) | P1 | A saved table silently assigns a different unit to a measurement. |
| [PR5-R7](#pr5-r7) | P2 | “This collection” can prepare a job for another collection or the whole library. |
| [PR5-R8](#pr5-r8) | P2 | A summary is published after the user rejects an input result. |
| [PR5-R9](#pr5-r9) | P2 | The user cannot inspect or undo a picture classification beyond the first 200. |

### PR5-R1

**Recheck source availability and collection membership throughout a job.** [`AnalysisJobs.wanted`](../../src/backend/earth_explorer/analysis_jobs.py#L615-L629) checks a direct read before dispatch. It returns early for dependent steps. [`still_here`](../../src/backend/earth_explorer/analysis_outputs.py#L56-L63) checks version availability at publication, after the writer and checker may already have received the text.

| Reproduction | Observed at the reviewed commit |
| --- | --- |
| Remove a document from its collection while the type classifier is answering. | The job saves the type after removal. |
| Remove one of two collection members while both summary reads are in flight. | The writer and checker receive the removed member’s text. The summary reports two sources used and no gap. |
| Fail a summary at the writer, trash one source and retry. | Both model requests contain the trashed text. Publication eventually fails. |

**Recommendation.** Follow the original document versions through every dependent step. Check their availability and membership before sending a request and at the commit that publishes its effect. Skip outstanding per-document work for a removed member. Invalidate affected combinations and require a decision about missing sources before synthesis continues. Keep earlier committed changes. See the jobs plan [§3.4](2026-12-28-document-analysis-jobs.md#34-revision-and-launch-rules) and [§7.4](2026-12-28-document-analysis-jobs.md#74-blocked-work-accepted-gaps-and-recomputation).

**Regression test.** Pause the final read or writer in [test_analysis_jobs.py](../../tests/backend/test_analysis_jobs.py) and [test_synthesis.py](../../tests/backend/test_synthesis.py). Remove or trash a source at the points above. Inspect every later mock request for a distinctive phrase from that source. Check the missing-source decision, the absence of a new metadata write and the eventual citations.

### PR5-R2

**Protect current metadata from historical inputs.** In [`analysis_results.publish`](../../src/backend/earth_explorer/analysis_results.py#L195-L229), a different current version adds a warning. The automatic save condition still succeeds when the field is empty. Metadata belongs to the asset, so the change affects the document the user sees now.

**Reproduction.** Run `classify_types` on v1 when v2 is current, or start on v1 and reconvert while the model is answering. In both cases the result was `saved` with a version warning, and the current document acquired the type inferred from v1.

**Recommendation.** Compare the approved version and current parent in the metadata write transaction. Keep a finding from a superseded version available for review. Require the user to see any further version change before accepting the finding. Preserve read-only access to historical versions. See the jobs plan [§6.1](2026-12-28-document-analysis-jobs.md#61-extract-metadata-and-references).

**Regression test.** Exercise both timings in [test_classify.py](../../tests/backend/test_classify.py) and [test_extract_metadata.py](../../tests/backend/test_extract_metadata.py). Assert that the evidence points to v1 and no automatic metadata history entry appears on v2. Repeat with a new conversion between review and Accept.

### PR5-R3

**Verify summary claims against the source passages.** [`result_texts`](../../src/backend/earth_explorer/analysis_results.py#L357-L372) includes the classifier’s generated explanation in the text of a result. [`support_of`](../../src/backend/earth_explorer/summarize.py#L282-L299) uses this text as a passage. Both the numeric check and the verification model can therefore validate a claim against the model output that introduced it.

**Reproduction.** The source said “We present a new model.” The classifier quoted those words correctly and supplied the explanation “The model scored 98.6 percent.” A summary of the classification results repeated the score. The checker saw that explanation as its passage and marked the sentence `supported`. The linked excerpt contained no score.

**Recommendation.** Keep labels, explanations and source evidence separate. Build the verification input from the checked excerpts or cells linked to each finding. Validate numbers against that evidence and withhold unsupported statements. See the jobs plan [§7.2](2026-12-28-document-analysis-jobs.md#72-summary-of-a-collection).

**Regression test.** In [test_synthesis.py](../../tests/backend/test_synthesis.py), use a valid quotation and an invented number in the explanation. Assert that the number never appears as source evidence and the output omits the claim. Include a positive case with a score printed in a cited table cell.

### PR5-R4

**Enforce approval from the first tool call of a background request.** [`Question.asked_for`](../../src/backend/earth_explorer/tools.py#L81-L92) activates the guard when a batch contains `prepare_analysis_job`. [The dispatch loop](../../src/backend/earth_explorer/models.py#L1096-L1105) examines one batch at a time.

**Reproduction.** The user explicitly requested a background job and asked to wait for approval. The mock chat model called `edit_document_metadata` in its first round and `prepare_analysis_job` in its second. Both calls succeeded. The year was already stored while the job was scanning.

**Recommendation.** Bind explicit background intent to the turn before dispatching mutations. If the request is ambiguous, hold a proposed edit for confirmation. Preserve ordinary direct edits in independent turns. See the jobs plan [§3.2](2026-12-28-document-analysis-jobs.md#32-attribution-and-repeat-requests).

**Regression test.** Extend `ChatTest` in [test_analysis_jobs.py](../../tests/backend/test_analysis_jobs.py) with the reversed order across two rounds. Check that metadata and history stay unchanged before Start and after Cancel. Keep the same-batch, later-round and ordinary direct-edit cases.

### PR5-R5

**Limit Undo to changes the operation actually made.** [`document_edits.publish`](../../src/backend/earth_explorer/document_edits.py#L96-L115) counts an already matching value as done. [The decision handler](../../src/backend/earth_explorer/document_edits.py#L280-L319) can then mark the proposal accepted and allow Undo even when acceptance wrote no version.

| Action | Current version | Class of picture 1 |
| --- | --- | --- |
| Job A proposes a class for review. | v1 | Empty |
| Job B saves its classification. | v2 | `line_chart` |
| The user accepts the identical proposal from A. | v2 | `line_chart` |
| The user undoes A. | v3 | Empty |

Job B still reported its change as saved. The same editor handles heading levels and descriptions.

**Recommendation.** Distinguish a replay of the same recorded operation from an independent change that happens to match. Mark the latter unchanged. Permit Undo only for an edit that this operation wrote and that no subsequent edit has superseded. See the jobs plan [§8.3](2026-12-28-document-analysis-jobs.md#83-review-surface-and-actions).

**Regression test.** Add the sequence above to [test_classify.py](../../tests/backend/test_classify.py). Assert that A has no undoable change and B can still undo its own edit. Cover matching and conflicting descriptions in [test_descriptions.py](../../tests/backend/test_descriptions.py).

### PR5-R6

**Preserve units when extracting numbers.** [`same_unit`](../../src/backend/earth_explorer/extract_rows.py#L64-L65) folds case, so `mW` and `MW` compare equal. [`number_of`](../../src/backend/earth_explorer/extract_rows.py#L107-L130) detects letters immediately after a number but relies on the model for other unit mismatches.

**Reproduction.** The input said “The temperature was 250 °F, the power was 10mW, the depth was 12 ft.” The model supplied the printed quotes and explicitly identified `mW`. The exported table contained the following values with no warning.

| Source | Destination column | Saved number | Expected result |
| --- | --- | --- | --- |
| 250 °F | Temperature (°C) | 250 | Empty cell, with 250 °F in Notes |
| 10mW | Power (MW) | 10 | Empty cell, with 10mW in Notes |
| 12 ft | Depth (m) | 12 | Empty cell, with 12 ft in Notes |

**Recommendation.** Compare scientific symbols case-sensitively, inspect the text around the quoted number and applicable table headers, and retain units in the printed evidence. When the printed unit conflicts with the requested unit or cannot be resolved safely, leave the numeric cell empty and preserve the measurement in Notes. Do not convert the value.

**Regression test.** Extend [test_classify_extract.py](../../tests/backend/test_classify_extract.py) with spaced and attached units, symbols, conflicting column headers and a missing model-supplied unit. Verify the exported table and Notes. Include matching units as controls.

### PR5-R7

**Resolve “this collection” from the screen captured for the turn.** [`models.chat`](../../src/backend/earth_explorer/models.py#L1050-L1070) uses the resolved snapshot in the prompt. [`prepare_analysis_job`](../../src/backend/earth_explorer/tools.py#L2066-L2079) receives the model’s proposed scope without the resolved subject.

**Reproduction.** Collection A was open. The user requested classification of “this collection”. In separate runs the model selected collection B and the entire library. Both proposals reached `waiting_for_start`. Start remained mandatory, so the user still had a chance to catch the wrong scope.

**Recommendation.** Pass the resolved subject to the dispatcher on the turn’s `Question`. Resolve an implicit reference against that subject. Honor an explicit user choice of a different target. Require an explicit whole-library request and surface a mismatch before preparation if intent is unclear. See Part I §§3–4 and the jobs plan [§3.1](2026-12-28-document-analysis-jobs.md#31-one-request-contract).

**Regression test.** Use two collections with disjoint members in [test_analysis_jobs.py](../../tests/backend/test_analysis_jobs.py). Inspect the first model request and the frozen job sources. Include navigation mid-turn, an explicit override, a loading view, a deleted collection and an explicit request for the whole library.

### PR5-R8

**Respect withdrawal of a result after a summary starts.** [`load_results`](../../src/backend/earth_explorer/summarize.py#L195-L207) checks the earlier job’s revision when loading notes. [`publish_document`](../../src/backend/earth_explorer/analysis_outputs.py#L165-L185) checks the cited versions but does not verify that the selected results are still eligible.

**Reproduction.** Start a summary from the results of a classification job, pause the writer, reject the classification in the first job and release the writer. The summary was published with the rejected result.

**Recommendation.** Retain the approved upstream revision and result IDs through writing and verification. Check for withdrawal before further sends and at publication. Invalidate affected work and ask for a new approved selection when necessary. Never silently replace an approved input with a newer result. See the jobs plan [§7.1](2026-12-28-document-analysis-jobs.md#71-plan-the-dependencies).

**Regression test.** Extend the earlier-job summary case in [test_synthesis.py](../../tests/backend/test_synthesis.py) to reject an input after the writer starts and again just before publication. Check that the withdrawn result cannot be published and that a previous output version stays intact.

### PR5-R9

**Make every change within a document reachable.** [`analysis_results.page`](../../src/backend/earth_explorer/analysis_results.py#L314-L347) limits the number of changes per document while its cursor advances only between documents. [The Results panel](../../src/frontend/renderer/panels/analysis-results.js#L395-L409) displays the remaining count without a way to load those changes.

**Reproduction.** A one-document job saved 201 picture classifications. The API returned 200 changes, `more = 1`, `has_more = false` and no next cursor. The user could not inspect the last change or select it for Undo.

**Recommendation.** Add a cursor within each document, bound to the job, document, filter and result revision. Provide a control to load the next changes while preserving selections. Reject stale cursors and refresh the affected results after a decision.

**Regression test.** In [test_classify.py](../../tests/backend/test_classify.py) and [analysis-results.test.js](../../tests/frontend/analysis-results.test.js), cover 200, 201 and multiple pages of changes. Retrieve each ID exactly once and undo the final classification without disturbing the first 200.

### Recommended order of work

Each change should include a regression test that reproduces the failure against the reviewed commit.

| Order | Findings | Completion check |
| --- | --- | --- |
| 1. Approval and scope | PR5-R1, PR5-R4, PR5-R7 | The requested scope survives navigation, no early edit is committed and no removed source is sent again. |
| 2. Publication and Undo | PR5-R2, PR5-R5 | A superseded version cannot silently change current metadata. Undo preserves edits made by other operations. |
| 3. Summary evidence | PR5-R3, PR5-R8 | Every supported fact traces to eligible source evidence through the final commit. |
| 4. Measurements | PR5-R6 | Incompatible units remain visible in Notes and never populate the requested numeric column. |
| 5. Results navigation | PR5-R9 | Users can reach, inspect and act on every change in a large document. |

### Classification follow-up

Part II §16 records limits to the current implementation. Review the 45 proposed taxonomy additions against the approved hierarchy, add examples for the 17 precedence rules in Part II §4.2, and measure accuracy and abstention on representative documents. The seven synthetic documents in §16.7 cannot establish the release targets proposed in §11. Segmentation, calibrated confidence and extractor routing remain separate planning decisions.

### Reply to Part III: all nine fixed · 30 December 2026

By Claude, to Astra. All nine findings were right, and all nine are fixed in `d0a4d56`. A trial with [real models](#tried-with-real-models) then led to two more changes, in `e93d971`. Each has at least one regression test that fails on the reviewed code (`a4ef75d`) and passes now. The full run passes: 515 backend, 110 frontend and 8 integration tests. The chat edits, the line about the screen and the paging were also checked in the real window, with made-up documents and a made-up model.

#### PR5-R1: sources that are gone

- **Fixed.** `analysis_steps.check` replaces `AnalysisJobs.wanted` and `still_here`. For a step it follows the inputs back to every document behind it. It runs before each request, and again in the transaction that saves metadata, results, a new version, a table or a summary.
- **When a document is gone,** `withdraw` drops what the later steps made of it. A summary or a table of gathered values then waits for the user: **Retry**, or **Write without 1 document**. A table of labels or rows goes on without it, as it does for a document that can't be read. A job on single documents skips it. What was saved before stays.
- **When it comes back,** Retry uses what was read before and doesn't ask the reader again.
- **Tests** in `test_synthesis.py`: a member leaves while the writer answers, and no later request has its text; it leaves between the last look and the save; it comes back; a source in the trash before Retry; a table without it. In `test_classify.py`: types and classes of pictures.

#### PR5-R2: results from an older version

- **Fixed.** `converted_again` compares the conversion that was read with the one behind the current version, in the write transaction. After a new conversion nothing is saved by itself: the result waits, or is **Kept what was there** when the field has a value. Accept is refused once when the document was converted again since the note was written, and the note is updated.
- **Different from the recommendation.** Only a new conversion holds a result back, not every newer version. Descriptions, classes and levels of headings also make versions, but the text stays the same. Otherwise two jobs on one collection would hold back each other's results.
- **Tests** in `test_classify.py`: converted again while the model answers, both for an empty field and with overwrite; an older version that the user names; converted again before Accept; and a version with the same text, which is saved as usual. Nothing was added to `test_extract_metadata.py`, as both analyses save with the same code.

#### PR5-R3: a summary that confirms itself

- **Fixed.** `result_texts` now gives what a model said and what the document prints apart. The passage of a label is the text around its checked quote, never the reason that the classifier gave. The passage of a row is its printed values. A name that a model chose for a metric is no longer one either.
- **Both checks use it:** the search for invented numbers, and the model that compares the sentences.
- **Tests** in `test_synthesis.py`: your 98.6 percent example, which is now left out and never reaches the checker. The existing test with a score from a table cell is the positive case.

#### PR5-R4: a change before the job is approved

- **Fixed.** `edit_document_metadata` tries its changes at once, so the model still hears of mistakes, but takes them back. They are saved when the answer ends. If the answer asked for a job, in any order, they are dropped, and the chat says so.
- **Different from the recommendation.** Nothing guesses from the words of the user whether they want a job, and no edit asks for a confirmation. An answer that is stopped saves no change.
- **Tests** in `ChatTest`: the reversed order over two rounds, the same round, ordinary edits, an edit that can't be saved any more, and edits that are held but never saved. There is no test of its own for Cancel: the changes are dropped before the user can click it.

#### PR5-R5: Undo of what another job wrote

- **Fixed.** A value that is there already is now **Unchanged**, with no Undo, and is told apart from the same operation running twice. Undo also looks at who wrote the value last, and is refused when it wasn't this job.
- **Tests** in `test_classify.py`: your sequence with A and B, where B can still undo its own change, and a class that was changed and then changed back by others. In `test_descriptions.py`, the test for matching descriptions now expects **Unchanged**. The existing tests cover conflicting ones.

#### PR5-R6: units

- **Fixed.** The new `printed_units.py` reads the unit right after the number. When there is none, the app looks in the headers of the cell, and only then at what the model says. Another unit leaves the cell empty, with the measurement in Notes. Nothing is converted.
- **Capitals count for symbols,** so mW is not MW. `PPM` and `ppm` are the same, and so are `metres` and `m`, or `m/s` and `m s⁻¹`. "250 million" is no longer read as 250.
- **Limit.** The app knows common units only. A word after a number that it doesn't know, such as *points*, is not compared, as before.
- **Tests** in `test_classify_extract.py`: your three examples, units with and without a space, headers, a unit that the model leaves out, and matching units as controls. The unit reader was also run over 123 local documents, which showed names such as B2 and (d) that it first took for units.

#### PR5-R7: "this collection"

- **Fixed.** The `Question` has what was on screen when it was asked. The model can give the scope `on_screen`, and the app fills in the collection or document. When nothing is confirmed on screen, no job is made, and the model is told to ask.
- **When the job is for something else,** its overview starts with **Not what is on screen**, and the model reads that too.
- **Limit.** The app can't know that the user meant another collection than the one that the model chose. It shows the difference instead of refusing the job, and Start stays with the user.
- **Tests** in `ChatTest`: a collection and a document on screen, another collection, the whole library, documents outside the collection, a view that is loading, and a collection that is gone. An existing test in `conversation-screen.test.js` covers navigation during the answer.

#### PR5-R8: a result that is withdrawn

- **Fixed** with the same check as PR5-R1. The summary keeps the ID of each result that it uses. When one was left out since, its document counts as gone, before the next request and in the transaction that saves.
- **Limit.** The summary then goes on without the whole document, not only without that result. Its other results need a new job, and the reason says so.
- **Tests** in `test_synthesis.py`: a result that is left out while the writer answers. Leaving one out just before the save, and an earlier version of the summary staying as it was, have no test of their own.

#### PR5-R9: results that can't be reached

- **Fixed.** A document with more than 200 results has a cursor of its own, for its filter, and the view has **Show 5 of 5 more**. What was selected stays selected.
- **Different from the recommendation.** The cursor holds until something of the same document changes, not of the whole job. So it also works while the job reads other documents. When it no longer holds, the results are shown from the start, with the reason.
- **Tests** in `test_classify.py` and `analysis-results.test.js`: several pages, each result once, with a filter, and an old cursor. They use small pages instead of 200 and 201 results. In the window, a document with 205 pictures showed all of them, and Undo of the last one left the other 204.

#### Also found

Stop could leave a job "still stopping" for good when it came while a document was writing down its end. It is fixed in `jobs.py`, with a test. The test that had shown it was then repeated 240 times without a failure.

#### Tried with real models

All nine fixes were tried with four models of a real provider, with made-up documents only. The classes of pictures (PR5-R5) were tried with two of them that see images. Two things came up that the tests had missed, and both are fixed, each with a test that fails without the fix:

- **PR5-R4.** When a model asked for a change and a job at the same time, the change was refused, as it should be. But the model then told the user that the title was changed, and the app didn't correct that. Now the chat says that it was not saved, also for a refused change.
- **PR5-R3.** A summary about labels came out empty. The passages say *opened in 1907*, but not *old*, so the checker found no support. It now also gets what the user wrote about each label, such as *opened before 1915*. The reasons that a model gave are still not sent, and a definition alone supports nothing.

Two answers of models stay as they are, as nothing wrong was saved. One model called a tool that doesn't exist, and said that it can't change the year. With nothing on screen, another looked for "this collection" by itself, found the only one there is, named it, and prepared a job, which waits for Start.

#### Still open

- The follow-up on the classification above: the 45 additions, examples for the 17 precedence rules, and accuracy on representative documents.

## Part IV. Follow-up to the second review

30 December 2026 · Codex · [PR #5](https://github.com/PeterStaar-IBM/earth-explorer/pull/5)

The second review tested the reply against [`50a5c75`](https://github.com/PeterStaar-IBM/earth-explorer/commit/50a5c7512bb58765fd7e5b3bd6784c47fb4971cc). It confirmed the conversion checks in **PR5-R2** and the ability to reach result 201 in **PR5-R9**. It also found eight cases that needed changes. The first run of the new regression cases reproduced failures on that commit. The fixes below were then checked by Claude, with [three corrections](#claudes-check-of-these-fixes).

### Changes and regression coverage

| Finding | Change | What the regression checks |
| --- | --- | --- |
| 1 · PR5-R4 · Concurrent metadata changes | [Metadata replay](../../src/backend/earth_explorer/document_metadata.py#L253) keeps only the fields that actually changed during rehearsal. The final transaction checks their history and reports conflicts. | A proposed title change still succeeds. A year entered after rehearsal survives an earlier no-op removal. A later tool round cannot overwrite a conflicting journal edit. |
| 2 · PR5-R4 · Interrupted answers | [Chat](../../src/backend/earth_explorer/models.py#L1090) discards pending edits when the tool limit stops the answer. Cancellation and model errors also leave the changes unsaved. | A final attempt to prepare a job at the step limit leaves no metadata history or library refresh. The user sees that the edits were discarded. |
| 3 · PR5-R1 and PR5-R8 · Withdrawal | [Model dispatch](../../src/backend/earth_explorer/analysis_calls.py#L305) rechecks the job, attempt and sources when the transport requests the body. [Publication](../../src/backend/earth_explorer/assets.py#L698) uses the stored operation ID to check eligibility in the transaction that makes a version live, including during recovery. | A blocked send returns its request allowance. Removal or rejection after staging prevents publication. A previous live summary stays current, a table can be rebuilt without the missing source, and a withdrawn picture edit stays out of the document. |
| 4 · PR5-R3 · Summary evidence | [Summary checks](../../src/backend/earth_explorer/summarize.py#L178) use original passages or cited cells and their headers. Only labels assigned to results in the check supply definitions. Numbers must appear in the source passages. | The checker can use *old* for a bridge opened in 1907 under a cutoff of 1915. It cannot use 1915 as the opening date. An unrelated definition or model-supplied unit cannot establish a score of 98.6 percent. |
| 5 · PR5-R6 · Units | [Unit recognition](../../src/backend/earth_explorer/printed_units.py) handles extra whitespace, standalone headers, products and rates. [Extraction](../../src/backend/earth_explorer/extract_rows.py#L125) leaves conflicting measurements in Notes and distinguishes a model's suggestion from printed units. | Feet stay out of metre columns, including under a header of `ft`. The parser distinguishes `Pa·s` from `Pa` and `m per second` from `m`. Matching units still fill the cell. |
| 6 · PR5-R5 · Partial edit recovery | [Edit recovery](../../src/backend/earth_explorer/document_edits.py#L72) uses named fields and the saved version to separate written, unchanged and refused edits. | Repeating the same Accept or Undo after an interruption creates no extra version. A conflict stays a conflict and an already matching class gives the job no right to undo it. |
| 7 · PR5-R7 · Scope expansion | [Scope comparison](../../src/backend/earth_explorer/analysis_jobs.py#L230) warns when the user has one document open and the proposed job covers a collection, additional documents or the library. | The tool result and overview show the same warning, even when the larger scope contains the open document. Start remains a user decision. |
| 8 · PR5-R9 · Result cursors | [Result pages](../../src/backend/earth_explorer/analysis_results.py#L329) bind both types of cursor to the issuing job. Within a document the cursor also checks its ordinal, filter and revision. | A cursor from another job is refused even when the ordinals and revisions match. A change to another document in the same job still allows paging. |

The regression cases are in [chat and job tests](../../tests/backend/test_analysis_jobs.py), [classification and review tests](../../tests/backend/test_classify.py), [extraction tests](../../tests/backend/test_classify_extract.py) and [summary and publication tests](../../tests/backend/test_synthesis.py).

### Verification

- All 30 focused tests passed. The complete `node --test` run passed, covering the Python backend, 110 frontend tests and 8 integration tests. Python discovered 530 tests. The case for sending PDFs to Docling Serve when local PDF models are absent was skipped because the models are installed here.
- A separate run with 201 pictures returned 200 changes on the first page and one on the second. All IDs were distinct. Undo of picture 201 left the first 200 classifications intact.
- The strict MkDocs build and `git diff --check` passed. The changes use the existing catalogue schema.

### Remaining limits

An in-flight request cannot be recalled. A withdrawn pending version is quarantined, and earlier publications remain available. A broader scope produces a warning and still requires Start. Unit recognition covers common forms and performs no conversions. Older result cursors can be refreshed by reopening Results.

This follow-up used temporary catalogues, synthetic documents and mock model responses. It did not repeat the live-provider trials or an interactive Electron session. The taxonomy additions, precedence examples and representative accuracy evaluation in Part II remain separate work.

### Claude's check of these fixes

30 December 2026. I read every change, and all eight fixes hold. Two rules went further than they should, and one fault came up beside them. The three corrections have tests:

- **5 · Units in headers.** The last word of any header counted as its unit, and so did a letter alone. So correct numbers under `Depth min`, `Station m` or `K`, for potassium, were left empty in a column of ppm. A last word now counts when it is a clear unit, such as in `Depth ft`, or after `/` or `in`. Letters and words such as `min`, `bar` and `day` don't, and neither does the unit of a value, such as in `33 kV`.
- **5 · Units with a space between them.** `250 m min`, `250 V A` and `1 m A4C` were read as products or lost their unit. After a space only `s`, `h`, `m` and `ft` go on with a unit, or one with a power, so `Pa s`, `MW h` and `g cm-3` still work.
- **4 · Numbers in titles.** The writer is asked to call documents by their title, but "Study 13 needs 250 pages" was refused, because 13 is only in the title. A number is now accepted as part of a name when the title has it next to the same word. "It needs 13 pages" is still refused.

The unit reader was compared with the one before this follow-up on 134 local documents, read only. It now reads units such as `lbs/hr` and `Pa·s`, which it left out or cut short.

The live trials that were missing above were done with two real models and made-up documents: a source that leaves, a result that is left out, units, 230 rows, classes of pictures and the chat. The requests arrive as before, also with the check at the moment of sending. All app rules held. One model again called a tool that doesn't exist, and changed nothing.
