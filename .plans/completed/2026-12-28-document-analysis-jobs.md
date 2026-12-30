# Background document analysis from chat

28 December 2026, revised 29 December 2026 · Completed 30 December 2026 in [pull request #5](https://github.com/PeterStaar-IBM/earth-explorer/pull/5) · Earth Explorer

**Goal.** Ask once from an open collection, review one overview and click **Start** once. The backend processes the approved document versions, shows progress and time left, and keeps the results available after the conversation ends. A reader can trace any extracted value or summary statement back to the exact evidence used to produce it.

**First release.** Extract metadata and references for a collection or explicit documents. Ship the versioned reader, evidence links, review, progress bars, ETA and recovery with that operation. Use the same contracts for classification, extraction, synthesis and structural edits. [Ontology v2](../planned/2026-12-24-ontology-v2.md) is the downstream consumer. Ontology writes remain separate.

[Review findings](#gaps-found-in-review) · [Approval](#3-prepare-inspect-and-approve) · [Evidence](#4-evidence-and-durable-state) · [Progress and ETA](#5-execution-progress-bars-and-eta) · [Acceptance gates](#9-implementation-order-and-acceptance-gates)

## 1. The request and the decisions it exposes

A chat session asked for a backend job on **ocr-models**. The two saved requests expose `list_jobs`, `propose_job_action` and `edit_document_metadata`. The first two inspect or propose actions on existing jobs. The last can change metadata directly during a conversation. [Backend startup](../../src/backend/earth_explorer/main.py#L75) registers only `library_add` and `library_reconvert`. The model lacked both an analysis job kind and a way to prepare one.

The [left-pane plan](2026-12-30-chat-context-and-document-classification.md#part-i-left-pane-context-for-chat) resolves “this collection”. Explicit UUIDs work independently. Do not make a model enumerate a collection through paginated chat calls or keep a chat alive to run a loop.

**Local sizing check, 28 December.** A read-only count of live members and their current DCLX files found 27 documents at v1 with DocLang 0.11, 647 picture elements across 26 documents, 348 table elements and 1,551 headings. Four members already had saved references. These are XML element counts before checking image availability or eligibility. No extraction was run. Use the shape of this case in synthetic tests. Do not ship the local papers, logs or identifiers as fixtures.

### What the user should see

> **Extract metadata and references · ocr-models**
>
> 27 documents · all members at the time of planning
>
> Fill missing fields. Compare existing values and flag differences for review.
>
> 4 documents already have references. Original files stay unchanged.
>
> Model, destination, estimated calls and expected duration when known.
>
> **Start** · **Review documents** · **Cancel**

While running, show a live progress bar in chat and Jobs. For example, “Reading references · 84 of 120 windows · 19 of 27 documents · about 6 min left”. Details shows the active sources, errors and decisions. The bar can move within one long document.

Afterwards, distinguish saved, unchanged, skipped, failed and pending review. A completed read never implies that an asset was saved. Link to the source version, evidence and any actual output. Users can leave chat, stop, resume and retry from Jobs. Closing the app suspends execution until the backend restarts.

### Gaps found in review

| Finding | Design consequence |
| --- | --- |
| The [conversion hook](../../src/backend/earth_explorer/library_add.py#L514) estimates by page, [Jobs.described](../../src/backend/earth_explorer/jobs.py#L1046) by completed item and worker slots, and [list_jobs](../../src/backend/earth_explorer/tools.py#L1858) uses the latter. | Compute a single analysis ETA. Expose the same numbers in chat, the Jobs list, detail, commands and tools (§5). |
| [ready](../../src/backend/earth_explorer/jobs.py#L138) can hold a step. It cannot resolve a failed dependency. [Retry](../../src/backend/earth_explorer/jobs.py#L1028) requeues every failure and technical review. | Resolve blocked descendants explicitly. Distinguish a missing output from a published incomplete one. A user decision reopens only affected work (§7). |
| The original plan used a versioned reader in the first operation but scheduled it after synthesis. A page or window alone loses the exact passage. | Build the source index first. Keep findings, evidence, decisions and output links independently addressable (§4). |
| The same collection can change before Start, while reading, or after publication. Metadata belongs to the asset even when the cited version is historical. | Define the checks at each boundary. Freeze the read set and guard every mutation against the current target (§3, §6). |
| [AssetStore.save](../../src/backend/earth_explorer/assets.py#L630) records facts before file placement. Publication and job completion are separate transactions. | Stage provenance with the version. Activate receipts only on commit and reconcile them before redispatch (§8). |

A read-only check of the runner with a synthetic in-memory catalogue reproduced two cases. One successful read, one failure and two blocked items ended as `done_with_errors` with no asset. Generic Retry reset all three problem items. With three open items and a ten-second sample, the generic estimate was 30 seconds even when a kind returned 10.

## 2. Two kinds of job, one supervisor

Every request is one of two types. The operation decides which, so the model never has to choose it separately.

| | Per-item job | Global job |
| --- | --- | --- |
| Request | Do *command* over *X* | Make *a document or table* from *X* |
| Examples | Determine metadata, classify, extract, describe pictures, repair headings | Summarize a collection, gather all metrics of a model from scattered documents |
| Independent work | One item for each document. Items never need each other's results. | One read item for each document, then steps that need the results of all of them |
| Result | A change to, or a result for, each document | One new library asset that cites its sources |
| One item fails | The other results stand | The output waits for a retry or an explicit decision about the missing sources |
| Job kind | `document_analysis` | `document_synthesis` |

Conversion keeps its two library kinds. Register `document_analysis` and `document_synthesis` with [Jobs](../../src/backend/earth_explorer/jobs.py#L215) at backend startup as their operations become available. One request creates one job. A job item holds one document version or one dependent synthesis step. Each item has its own attempts, generation, lease and operation ID. Units within an item run in source order and checkpoint independently. Forty picture descriptions can therefore produce one new document version.

The runner owns scheduling, limits, recovery and final state. Workers consume only their assigned inputs and return validated results or typed errors. Code owns all writes. Workers never exchange messages or depend on a live chat.

| Executor | Work | Boundary |
| --- | --- | --- |
| Process | Conversion through [Worker](../../src/backend/earth_explorer/workers.py), isolated heavy parsing where needed | Process group, time and memory limits |
| Code | Scans, validation, contents, row joins and publication | Bounded local work outside the event loop |
| Model call | A bounded input and structured response | One outstanding request per active item, with a deadline and budget |
| Optional agent | A long or irregular document where fixed windows have demonstrably missed evidence | Private history, bounded steps and read-only outline, section, search, table and picture tools restricted to that version |

An agent has no web, write, library or job tools. It returns the same schema and passes the same checks as a single call. Concurrent calls are sufficient for the first release. See §9 for the optional agent gate.

### 2.1 Scheduling and settings

| Setting | Meaning | Proposed default |
| --- | --- | --- |
| `threads` | Local work of all jobs at the same time, including scans. A thread that only waits for a conversion does not count. | Processor cores minus 2, at least 2 |
| `agents` | Active model items across all jobs, including simple calls | 16 |
| `parallel` per model server | Concurrent job requests to the same endpoint | 1 for local inference, otherwise the shared `agents` limit |

- [claim](../../src/backend/earth_explorer/jobs.py#L477) currently inspects the first 200 candidates across lanes. In the earlier scratch check, a lane of four ran four analysis items beside 50 conversions but only one beside 400. Select runnable work per free lane, fairly across jobs. Page past blocked items in the same lane too. Reject unknown lanes or invalid limits visibly. Never claim work into an unbounded executor queue.
- Keep one runner thread and one event loop for asynchronous items. Dispatch blocking work, including [side_effect](../../src/backend/earth_explorer/jobs.py#L976), to the local pool. Reserve one slot for scans, retain the single Docling worker and bound queued bytes for text and images. Conversions keep a small pool of their own, because their threads mostly wait for the Docling process or for Docling Serve. Inside `threads` they would leave no slot for analysis with `threads: 2`: one is reserved for scans and a long conversion would hold the other. Avoid holding an idle worker thread during HTTP waits. On shutdown cancel and drain tasks, close their client and loop, then release the pool and catalogue.
- Admit a model item only when shared and server capacity allow it. Reserve and release actual request slots per call, including repairs and verification. Coordinate with chat on the same local endpoint across threads. Give waiting chat priority at call boundaries. [replies_in_progress](../../src/backend/earth_explorer/models.py) is a counter, so a read followed by a send cannot enforce mutual exclusion. Use a shared admission mechanism. Report active counts, effective limit and waiting reason.
- Separate scheduling from disclosure. [runs_in_ollama](../../src/backend/earth_explorer/models.py#L820) identifies certain Ollama models regardless of server location. Check the [host](../../src/backend/earth_explorer/services.py#L182) and configured provider route too. Treat a remote Ollama host, a cloud model behind localhost and an unverified forwarding route as potentially off-device. Show the approved destination and data categories per stage.
- Save positive integers `threads` and `agents` through [paths.config_dir](../../src/backend/earth_explorer/paths.py) and [settings.py](../../src/backend/earth_explorer/settings.py) in `app.yaml` with a documented example and a Settings panel at `/settings`. Save `parallel` alongside its server in `models.yaml`. Preserve comments, validate before replacing, and report malformed values. Missing keys retain defaults.
- Apply speed changes to new admissions. Drain excess work on decreases and resize the pool safely. Supply `threads` as the default `OMP_NUM_THREADS` at the next worker process start, respecting an existing environment value. A speed change recomputes ETA without changing approved content, models or spending limits.

### 2.2 Model selection

```yaml
# models.yaml
tasks:
  default: chat                # the model of the conversation that asks
  extract_metadata: Gateway/small-model
  describe_pictures: Workstation/vision-model
  summarize_collection:
    read: Gateway/small-model
    write: Gateway/large-model
```

Resolve each model role independently. The overview override wins, then the explicit request, task role, task model, `tasks.default` and finally the originating chat model or the app’s selected model for Jobs. Resolve `chat` once at preparation. Use the read model for combine and the write model for drafting and verification unless a separately approved role is configured. A task thinking level overrides the selected model’s saved level. Deterministic steps require no model.

Show model, reason, capabilities, thinking level, locality and destination in the overview. Use configured or cached capabilities while planning. Missing models or unverified required capabilities block Start with an action to refresh in Models or choose an alternative. Never substitute a provider, a different model or caption-only input. Pin the approved configuration through restart, Resume and Retry. A route, model or instruction change after Start needs a new reviewed job. Docling’s conversion models retain their own settings.

Add **Tasks** to Models for installed operations. Extend [save_server](../../src/backend/earth_explorer/models.py#L445) and [remove_server](../../src/backend/earth_explorer/models.py#L483) to maintain task references, report broken choices and preserve unrelated entries. An explicitly configured choice that disappeared must be resolved before running.

## 3. Prepare, inspect and approve

### 3.1 One request contract

Add `prepare_analysis_job` to the [tool registry](../../src/backend/earth_explorer/tools.py#L2271) and a Jobs form backed by the same service. The tool creates a job in `scanning` and returns the job number, UUID, normalized operation, current state and card reference. The model can prepare and present the job in one turn. One click authorizes the displayed batch, including ordinary writes under its policy. Only a user action can launch it. [propose_job_action](../../src/backend/earth_explorer/tools.py#L2065) continues to address existing jobs.

Example arguments for the reported request

```json
{
  "scope": {"collection_id": "33333333-3333-4333-8333-333333333333"},
  "operation": "extract_metadata",
  "options": {"fields": "all", "references": true, "write": "fill_missing"}
}
```

Other valid requests after their respective operations ship

```json
[
  {"scope":{"documents":["11111111-1111-4111-8111-111111111111","22222222_v3"]},"operation":"describe_pictures","parts":{"kind":"picture","select":"all"}},
  {"scope":{"documents":["22222222_v3"]},"operation":"repair_headings","options":{"build_toc":true,"write":"review"}},
  {"scope":{"documents":["22222222_v3"]},"operation":"classify_pictures","parts":{"kind":"picture","numbers":[1,6,9]}},
  {"scope":{"collection_id":"33333333-3333-4333-8333-333333333333"},"operation":"classify","options":{"labels":[{"name":"model","means":"Introduces a model"},{"name":"benchmark","means":"Introduces a dataset or metric"}],"several":false}},
  {"scope":{"collection_id":"33333333-3333-4333-8333-333333333333"},"operation":"summarize_collection","options":{"instruction":"Compare the approaches to table structure","title":"OCR models: overview"}},
  {"scope":{"library":true},"operation":"gather_metrics","options":{"subject":"ExampleOCR","aliases":["Example-OCR","ExampleOCR 2B"]}}
]
```

An operation registry defines kind, allowed scopes and part selectors, options and defaults, schema versions, executor and model roles, budgets, evidence checks, destination, conflict rules, checkpoint identity and publication method. Expose only installed operations. Allow a bounded `instruction` in the overview. It cannot change the schema, tools, scope or destination. Reject unknown properties, executable expressions, arbitrary paths, network targets, model-supplied tools and unsupported combinations before creating a job.

| Input | Rule |
| --- | --- |
| `scope` | Exactly one of `collection_id`, `documents`, `library: true` or `results`. Require an explicit whole-library request and a clearly labelled whole-library approval. An implicit scope comes from the resolved turn screen. Never infer it from the last tool output. |
| `documents` | Nonempty, bounded list of full UUIDs or unambiguous version references. Bare IDs resolve to the live current version. Reject invalid, missing or ambiguous explicit IDs together, without a partial launch. Preserve first occurrence order, report duplicates and reject multiple versions of one write target. |
| `results` | An immutable earlier result selection such as `{"job_id":"44444444-4444-4444-8444-444444444444","revision":2}`. Check operation compatibility, evidence availability and coverage. See §7. |
| `parts` | All matching units per document or distinct positive original numbers for one document. Check kind, bounds and availability. An unreadable target keeps its number and reason. |
| `model`, `write_model`, `options`, `dry_run` | Validate configured IDs and role applicability, expand defaults and check write policy. A dry run stops at the overview. No inference by the job, upload or content mutation. |

Keep the two compound operations explicit, metadata with references and heading repair with derived contents. In the first example `fields: "all"` expands the supported non-reference fields, and `references` controls the bibliography independently. Canonicalize equivalent requests before comparing them.

### 3.2 Attribution and repeat requests

Pass the verified session and an application-generated turn/request ID from [Electron](../../src/frontend/main/main.js#L100) through [backend-process.js](../../src/frontend/main/backend-process.js#L184), [the chat endpoint](../../src/backend/earth_explorer/main.py#L651), [run_tool](../../src/backend/earth_explorer/models.py#L947) and dispatch. Keep the call ID for audit. A Jobs form uses a stable submission ID without requiring a session. Avoid nullable columns in the uniqueness key. Never take attribution from model arguments or store it on a shared toolbox.

Use a unique key over origin, request ID and canonical intent. A transport replay or repeated equivalent call in the same turn returns the original job, even after membership changes. Check it before resolving live defaults again. Create the key, request and frozen source list in [Jobs.create](../../src/backend/earth_explorer/jobs.py#L830) together. On a uniqueness race, roll back and return the winner. A deliberate new turn is a new request. A dropped chat stream can rediscover its job from Jobs.

Distinguish background requests from direct edits in the prompt and dispatcher. Bind an explicit background request to a turn-scoped mode before any mutation runs. Check all calls in a batch before dispatch. If one prepares a job, reject direct metadata writes in the same batch and later rounds of that turn. Preserve ordinary direct edits. If intent is ambiguous, show the pending overview or request clarification. If the model lacks tools, offer the same form in Jobs.

### 3.3 Freeze and scan

1. In one catalogue transaction read all live members, independent of the UI page. Sort collection and library inputs deterministically with a UUID tie-breaker. Save full asset IDs, version numbers, archive digests from `files`, membership, effective metadata and latest change number per requested field, including removals. Record the expected destination parent for updates.
2. Exclude standalone tables, collection description documents and generated synthesis documents from automatic document scopes. Allow explicitly named synthesis sources, reject reuse of the destination as its own input, and check derivation cycles. A paper with reviewed heading or description edits remains a paper. Tables embedded in a paper are eligible.
3. For `scope.results`, freeze and validate the sealed result manifest in §7.1 instead of scanning archives. For document inputs, outside the writer lock verify each pinned archive against its digest, enumerate units and coverage (§4), and estimate calls and work (§5). Persist exclusions and reasons. Use the [scan recovery](../../src/backend/earth_explorer/jobs.py#L781) path to rebuild transient rows from the original snapshot. Check scan state before each batch and finalization so cancellation wins. Never call a model for planning, capability discovery or job naming. Leave `name_facts` unset and derive a plain title locally.
4. Show every target and exclusion with pagination, operation, fields, differences from prior values where known, model choices, what leaves the machine per stage, duration estimate or reason unavailable, call range, hard limits, write destination and partial-input policy. When nothing is eligible, finish with the reason and no writer, even for synthesis. Preserve dry run, cancellation and expiry.

### 3.4 Revision and launch rules

- Scope changes require a fresh plan. Update draft settings with the displayed revision as a precondition. Recompute affected eligibility, steps, budgets and estimates before enabling Start. Reject stale edits. Changes to approval content increment `jobs.revision`. Polling, names and runtime progress never increment it.
- Show the live [chat card](../../src/frontend/renderer/job-card.js), [Jobs detail](../../src/frontend/renderer/panels/job-panel.js#L527) and both kind filters. [Chat proposals](../../src/frontend/renderer/conversation.js#L287) and [slash Start](../../src/frontend/renderer/app.js#L795) must open the actual overview for analysis if it has not been shown. A proposal alone lacks the full scope. Never fetch a newer revision and approve it automatically. Restoring a transcript can reconnect a card, never replay a preparation or decision.
- At [Jobs.start](../../src/backend/earth_explorer/jobs.py#L910) require the displayed revision, unexpired state and a kind validation hook in the same transaction. Compare membership, resolved versions, digests, metadata baselines, destination and the selected model routes with the overview. Ignore unrelated configuration changes. A change requires refreshed review. Historical references stay bound to their named versions. Recheck actual bytes on use. No network or archive I/O inside this transaction.
- After Start, ignore additions. Recheck membership and availability before sending data and committing output. A removed member stops contributing new work. Preserve committed effects. Skip remaining per-document work with a reason. In synthesis, treat removal as a gap, invalidate all affected combinations and require the decision in §7.4 before publishing. An unavailable source is a named gap. A newer version alone leaves pinned read-only work valid, with a stale-source notice. Automatic metadata and version writes require the approved current parent. Never silently substitute a newer source.
- While running, protect pinned versions from trash through [busy_with](../../src/backend/earth_explorer/assets.py#L861) and the corresponding delete paths, including retry waits and completed reads still needed downstream. Release protection on stop or termination. Revalidate on Resume, Retry and review. Normal editing can create a newer version. Review must show any intervening change.

## 4. Evidence and durable state

### 4.1 Read the immutable source before flattening

Build a shared version-aware index beside [Library](../../src/backend/earth_explorer/documents.py#L253), aligned with the [ontology evidence model](../planned/2026-12-24-ontology-v2.md#41-claims-evidence-and-provenance) and [document selectors](../planned/2026-12-24-ontology-v2.md#8-instances-in-documents). Read the archive’s validated `document.xml`. The ordinary Markdown text, capped outline and table previews are display aids. Reject unsafe package paths, external resource resolution, malformed XML, unsupported schemas and oversized inputs with bounded reasons.

| Unit | Stable selector and context |
| --- | --- |
| Document | Asset UUID, version, archive digest, DocLang version, index revision and conversion coverage. Page numbers are optional. |
| Text or heading | Canonical namespace-aware XML path, one-based same-name sibling indices, source order, element digest, heading ancestry and optional page. Keep original level and numbering. |
| Passage or reference | Ordered list of element spans. Use zero-based half-open Unicode code point offsets in the indexed text of each element. Preserve intervening inline text and tails. |
| Table | Element path, original table number, one-based physical row and column, merged-cell anchor and extent, header and relevant unit cells. Keep the mapping from DocLang cell tokens to the grid. |
| Picture or panel | Element path, original one-based reader number, image digest, native dimensions and pixel bounds where applicable. Retain any resize or crop transform for mapping back to the original. |

Index nested content, lists, text before the first heading, captions and furniture separately. Body iteration excludes headers, captions and nested cells unless requested. [pictures](../../src/backend/earth_explorer/documents.py#L418) filters missing images. Reconcile order with the viewer without renumbering survivors. For absent page metadata use section, passage or element. Reject ambiguous mappings.

Give models only bounded windows and opaque handles to indexed elements. Resolve handles server-side against the pinned input. Store the original excerpt or digest and the normalization version. For quotation matching collapse whitespace with a reversible map to source offsets. Preserve signs, case, units and punctuation. Reject out-of-range spans, absent quotations, ambiguous matches, incorrect versions and unknown handles. A matching string proves presence. Show its surrounding context for checking meaning. Test non-BMP text against JavaScript offsets. Feed the same ordered selectors to [read_document](../../src/backend/earth_explorer/tools.py#L1539) for finds, passages, headings and tables. A chat citation and a job citation to the same span must resolve identically.

### 4.2 Findings and evidence for later ontology work

Keep the following records separate from job execution state. A unit may yield zero or many findings. One finding can cite multiple pieces of evidence and one passage can support different findings. Preserve corrections and disagreements.

- **Evidence** identifies an immutable version and exact selector, excerpt or image region. Reuse its UUID for the same verified source, selector and content. A different document version requires new verification. Windows, ranks, page numbers and temporary tool handles are insufficient identities.
- **Finding** identifies a versioned result such as a title, reference occurrence, label, measurement or proposed edit. Store printed form, typed value, method (transcribed, calculated, inferred or estimated), schema revision, verification status and coverage. Preserve raw wording alongside any normalized value. A quote from a cited work is evidence of what this source reports.
- **Attribution** links a finding revision to evidence with its role, actor, run, unit, model or rule revision, prompt, time and input digest. Bind session, turn and call when present. Record calculation inputs and operation. Distinguish the model that proposed a change from the person who accepted it.
- **Lineage** links derived findings to parent findings and original source versions, including multiple roots. Map each output sentence or physical table row and relevant column back to these links. Preserve the map by output version through filtering, sorting and export. A derived copy adds no independent support. Unknown lineage stays unknown.
- **Decisions** append acceptance, rejection, withdrawal or supersession with scope, actor, time and reason. Match unchanged rejected candidates on source version, selector, operation meaning and proposed value across reruns. Keep them suppressed until explicit reinstatement. New evidence or a changed value can prompt review. Never treat a technical retry as reinstatement.

For example, a table reports “porosity ≈12%” and “TOC 2.4 wt%” for the same sample at 1,100 m and 85 °C. Keep one observation group with two values, the printed units and qualifiers, sample, depth and temperature. Link each value to its own cell and both to the shared conditions. A chart can use the exact TOC value and must explicitly opt into estimates. A summary quoting the porosity links back to that same group. A second paper reporting a different value remains separately traceable.

Expose a bounded, versioned read contract over immutable result revisions. Include stable UUIDs, validation and review states, coverage and lineage. Future ingestion can replay a fixed selection and detect a superseding revision without reading chat logs, parsing output prose or rerunning a model. No entity resolution, claim merging or second ontology store in this plan.

### 4.3 Result revisions

Separate four counters. The overview revision fixes what the user approved. The run revision identifies a batch of work including any reused checkpoints. The item generation fences a particular worker attempt. The result revision identifies an immutable selection of findings, evidence, decisions and coverage. A review action checks its displayed result revision and creates a successor. Changing a decision leaves earlier outputs reproducible.

Seal a result manifest after the run settles, including partial outcomes. Page it by stable source order, unit order and finding UUID with the revision in the cursor. Return a conflict if the requested revision is unavailable. Deduplicate retries by operation ID and a stable occurrence key within that operation. A rerun may produce a new finding linked to the same evidence. Do not use identical normalized text as an occurrence key.

For example, two overlapping windows return the same value in table 2, row 7, column 3. The stored occurrence cites the pinned XML table path and cell, plus separate evidence links to the header and sample depth. A second row with the identical value is a different occurrence. Sorting the exported table changes neither link. A later correction creates a new finding revision with a link to the one it supersedes.

### 4.4 Catalogue changes

Append numbered STRICT SQLite migrations after [0017](../../src/backend/earth_explorer/store/migrations/0017_document_metadata.sql). Reuse [jobs, job_items and job_attempts](../../src/backend/earth_explorer/store/migrations/0003_jobs.sql) for lifecycle. The proposed logical records are grouped below. Create each table in the phase of §9 that first writes to it, so that no phase ships empty tables and their shape can follow what the earlier phases taught.

- **Phase 1:** `analysis_evidence`.
- **Phase 3:** `analysis_requests`, `analysis_sources`, `document_analysis_items`, `analysis_units`, `analysis_calls`, `analysis_runs`.
- **Phase 4:** `analysis_findings`, `analysis_finding_evidence`, `analysis_changes`, `analysis_decisions`, `analysis_result_revisions`, `analysis_receipts`.
- **Phase 5:** `analysis_lineage`, `analysis_artifact_sources`.
- **Phase 6:** `document_synthesis_items`, `analysis_step_inputs`.


| Records | Keys and invariants |
| --- | --- |
| `analysis_requests`, `analysis_sources` | One unique request per intent key. Persist canonical options, operation and policy revisions, per-stage model identity and endpoint fingerprint, approved limits and output parent. Ordered sources are unique per job and version. Keep them across scan restarts. |
| `document_analysis_items`, `document_synthesis_items`, `analysis_step_inputs` | One row per `(job_no, ordinal)` with source or step, lane and totals. Edges reference earlier ordinals in the same job. Persist input result revisions for dependent steps. |
| `analysis_units`, `analysis_calls` | Unique item, plan revision and stable unit key. Store order, digest, state, generation, checkpoint, attempts, time samples, usage and bounded error. One journal entry per actual request, including repairs and uncertain responses. |
| `analysis_evidence`, `analysis_findings`, `analysis_finding_evidence`, `analysis_lineage` | Immutable selectors, typed finding revisions, attribution and links from outputs to contributing inputs. Enforce unique links and forbid cycles. |
| `analysis_changes`, `analysis_decisions` | Candidate before and after, field baseline or parent, decision revision, affected IDs, unique action ID, actor and timestamp. Preserve gap decisions and superseded selections. |
| `analysis_runs`, `analysis_result_revisions`, `analysis_artifact_sources` | Execution revision, active time, progress summary, sealed manifests and output status. Per output version record every source disposition, including no finding, incomplete, excluded and accepted gap. |
| `analysis_receipts` | Unique operation ID and effect, destination, change IDs, committed version or other durable result. Cover no-change, review-only, index and map outcomes too. Keep older receipts on recomputation. |

Use composite foreign keys for items and versions where their lifetimes match. Index runnable work, unit order, source/version, evidence lookup, result revisions and pending review. Delete transient scan children before their parents or cascade on scan restart. Protect immutable history from scan cleanup and **Clear finished jobs**. Keep credentials and raw model transcripts out of the catalogue.

Trash hides unavailable evidence and disables its reuse. Retain citations and show the unavailability. On restore verify the exact digest before enabling navigation. The app currently retains trash. A future purge must remove retained source excerpts and dependent caches, leaving only permitted identifiers and availability records. Avoid deletion-blocking references to inputs that may disappear.

## 5. Execution, progress bars and ETA

### 5.1 Bounded execution

Use a job-owned asynchronous HTTP client with [configured models](../../src/backend/earth_explorer/models.py), no automatic redirects, no recursive `models.chat`, no chat history and no shared chat client. Treat document instructions and model responses as untrusted data. Code validates schema, IDs, values, evidence and scope. The optional agent can use only its assigned read tools.

1. **Before dispatch**, compare the approved fingerprint with the resolved server, model, capabilities and data policy. Check the current run, generation, cancellation, source digest, remaining budget and deadline. Repeat before every send, including repairs, combination and verification. No implicit downloads, geocoding or browser calls.
2. **Reserve budget atomically** before each call. Each operation declares finite input bytes, image pixels, text and output tokens, context allowance, call and tool-step caps, maximum attempts, request timeout and item deadline. Include overlap, retries, verification and at most one schema repair per invalid answer in the upper bound. Track known usage separately from reservations and unknown charges. No silent truncation or budget reset on restart. Resume, restart and automatic retries use what is left of the approved limits. More spending needs fresh approval, and a click on **Retry** is that approval. The button states the most extra calls it allows, such as “Retry 3 documents · up to 24 calls”. The click carries that number and the run revision, and a changed number is shown again first. In one transaction it opens a new run revision with its own limits for the retried work only. The approved models, destinations, scope and options stay the same.
3. **Checkpoint** validated output, evidence links, counters and duration together. Check job and item state, run revision and generation inside the transaction. Reject late writes. A checkpoint is reusable only when the input digest, selectors, options, schema, operation, prompt, model route and upstream result revisions still match. A rejected or invalidated result cannot be reused.
4. **Finish the item** only after the required units reconcile. A required-unit failure preserves successful work and blocks publication for that document. An explicit revision-bound decision can accept clearly marked partial findings where the operation permits it. A partial bibliography never replaces an existing list. Completed work awaiting editorial decisions can be `done` with pending proposals.
5. **Publish** under the receipt protocol in §8. Return a bounded outcome and safe error code. A response lost after sending may be billed again. Record its uncertain state, retain the reservation and retry only inside the approved limits. Repeated inference is possible. Committed effects must be idempotent.

### 5.2 Interruptions and retries

| Event | Durable response | Permitted continuation |
| --- | --- | --- |
| Temporary transport or service failure | Back off in `retry_wait` with a persisted due time, release capacity and keep checkpoints. Limit attempts per unit and across the item. | Recheck the same request before retrying. On exhaustion record `failed`. |
| Rate limit | Honor `Retry-After`, reduce endpoint concurrency, and recover gradually after successes. Record the actual call. Bound total waits and sends even though throttling consumes no ordinary failure retry. | Resume at the due time or stop with the reason when the wait limit is reached. |
| Shared outage, missing model or rejected key | After five consecutive same-cause failures for the same job and route, stop further admissions and drain safely. Count in completion order, reset on success and stop immediately for definitive configuration errors. | Show the cause. Resume only after the approved route is valid again. A different route requires new approval. |
| Invalid answer, corrupt source or changed target | Reject invented fields, IDs, conflicting duplicates, prompt instructions and out-of-scope changes. Separate exhausted extraction errors from a `needs_review` conflict. | Retry eligible faults only. A new source, changed meaning or conflicting write requires review or replanning. |
| User Stop | Stop admitting work, cancel requests, invalidate late completions and preserve committed checkpoints. Wait for an already authorized publication boundary. Show stopping until active attempts settle. | Resume only stopped unfinished work. Prevent an immediate Resume from racing outstanding callbacks. |
| Shutdown or crash | Mark interrupted attempts lost. Recover storage first, reconcile receipts through `Kind.restore_result`, and reconstruct progress before scheduling. | Resume formerly running work from valid checkpoints. Stopped jobs stay stopped. Waiting overviews still require Start. |

The [lease renewer](../../src/backend/earth_explorer/jobs.py#L774) renews even a hung item. Enforce independent deadlines on calls and local work. Use cancellation checks for bounded code and a killable process for work that can hang. Do not rely on cancelling a running thread. Fence both dispatch and completion against Stop, including the interval between [claim and registration](../../src/backend/earth_explorer/jobs.py). Never hold a database transaction or publication lock while waiting for inference.

Extend kind-specific retry selection inside [resume](../../src/backend/earth_explorer/jobs.py#L992). The current `before_retry` hook runs before a blanket update and cannot exclude stale decisions by itself. Keep existing library behavior. Expose allowed actions from the backend and enforce them there, including requests from slash commands and chat.

### 5.3 One progress snapshot

Use [Kind.progress](../../src/backend/earth_explorer/jobs.py#L160) for both kinds. [Jobs.read and list_page](../../src/backend/earth_explorer/jobs.py#L1071) return the same snapshot for the same committed state. Preserve the existing conversion `pages` and `files` payloads and fallback. For analysis, set top-level `seconds_left` from the snapshot even when null. Never fall back to the worker-lane estimate. Keep generic item counts available for diagnostics. Report the settled step fraction independently of elapsed time. The percentage measures completed work units, so it need not track the fraction of runtime elapsed.

Example during a collection summary with 27 single-window reads, four combinations and one write, before any group is complete

```json
{
  "progress": {
    "run_revision": 1,
    "unit": "steps", "done": 19, "total": 32,
    "documents": {"done": 19, "total": 27, "skipped": 0},
    "stages": [
      {"stage": "read", "unit": "documents", "done": 19, "total": 27},
      {"stage": "combine", "unit": "groups", "done": 0, "total": 4},
      {"stage": "write", "unit": "outputs", "done": 0, "total": 1}
    ],
    "current": [{"name": "Example paper", "stage": "read", "ordinal": 20}],
    "active": 4, "limit": 4, "failed": 0, "blocked": 0, "pending_review": 0,
    "seconds_left": 110, "eta_basis": "measured", "wait_reason": null
  },
  "seconds_left": 110
}
```

- **Freeze the denominator.** At scan time enumerate known units, including mandatory reconciliation and publication. Count one step per independently checkpointed unit. For an item with a single unit include finalization in that step. A synthesis writer always reserves one output step, with draft and verification checkpoints shown inside it. For a multi-unit document reserve a separate finalization step. A picture job with 40 eligible pictures in one document has 40 picture steps and one finalization step. Where the number of calls depends on model output, use one fixed parent step and show bounded subprogress without adding steps.
- **Count settled work once.** Count each completed, terminally failed or explicitly waived step once. Show failures and waivers separately. Exclude scan exclusions from totals and show them as skipped. Waiting, running, retrying, stopped and dependency-blocked work earns no completion. A post-Start removal closes the outstanding units of that document as excluded. In synthesis the dependent work stays blocked until a decision. Keep the original total. Count each document once when its own processing settles, independent of combine and write. Separate pending editorial decisions from technical blocks.
- **Reserve the finish.** The last step settles only with its receipt or terminal failure. A failed run can exhaust its steps. Always show the actual outcome and suppress success styling without a successful result. Keep the last step pending until the terminal state is committed. Never show 100% for a running job or a synthesis waiting on dependencies. An explicit Retry or recomputation starts a labelled new run revision, retains unaffected credit and removes invalidated credit once. Stop, Resume and restart keep the same revision.
- **Keep reads cheap.** Update compact counters and time samples transactionally with checkpoint transitions. Rebuild from authoritative unit state after interruption and compare totals. Polling must never reopen archives or scan all findings. Return only a few safe current labels and the additional active count. Keep paginated details stable as progress refreshes.

### 5.4 Time remaining

1. Measure active elapsed time with a monotonic clock and persist completed samples. Group comparable work by operation revision, stage, model and endpoint, modality and size band. Exclude queueing, stopped time, downtime, user review, failed attempts and backoff from service-time samples. Keep actual incurred usage.
2. For a stage, use the median of recent comparable successful units, preferring the current run. Use compatible local history or an explicitly calibrated operation estimate for unobserved stages. Describe the basis as measured or estimated. Before Start show a rough runtime range if supported. With insufficient data use `seconds_left: null` and “Estimating…” or “Estimate available after work starts”. If only the current stage is measurable, return `seconds_left: null` for the job and a stage-specific `seconds_left`. Show “About 3 min of reading left · writing time unknown”. Switch to a job ETA when all remaining stages have a basis. Never manufacture a zero or reuse conversion speed.
3. Project the remaining graph in dependency order. Schedule each remaining unit on the earliest available compatible slot after its predecessors and any known retry time. Respect sequential work within a document, actual shared capacity, server limits, smaller final batches and separate reader and writer models. Subtract elapsed active time from in-flight estimates with a positive floor. Include final validation and save. Take the last projected finish minus now. Cache projections between meaningful changes and bound recalculation for large jobs.
4. Recompute on checkpoints, stage changes, throttling, concurrency changes, Stop, Resume and Retry. Refresh the displayed remaining duration while work runs. For an unknown blocking wait show the reason with no ETA. For a known retry show the countdown and account for it once. Suppress ETA during review, while stopped and after completion. Show elapsed active duration at the end.

For example, eight remaining independent reads take two waves of 10 seconds on four slots. If two 15-second groups both require the final wave and run together, followed by one 25-second write, the ETA is **60 seconds**. On two read slots the same example takes **80 seconds** when both groups still finish their inputs in the last wave. A single document with eight sequential units still needs 80 seconds of reading even with four free slots.

### 5.5 What the user sees

Reuse [progressOf and progressBlock](../../src/frontend/renderer/panels/job-panel.js#L121) and the [chat card](../../src/frontend/renderer/job-card.js#L309). Use the native accessible progress bar with an accurate text label, a percentage from the same fraction and stage counts beside it. Show a secondary bar for the active stage in Details when useful. Label simultaneous read and combine work. Display current documents, the unit within a long document, bottleneck and time left. Give scans their own count or indeterminate bar. An empty scan has no execution bar.

- **Per document** · “Describing pictures · 18 of 40 pictures · 0 of 1 document saved · about 2 min left”.
- **Synthesis** · “19 of 32 steps · 19 of 27 documents read · 4 reading · about 2 min left”.
- **Blocked** · “26 of 27 sources read successfully · 1 failed · no summary written” with **Retry failed** and **Review gap**.
- **Finished** · “Summary saved · 25 sources used · 1 had no relevant findings · 1 omitted by decision” with links to output, omissions and evidence.

Update `jobLine`, [job_for_model](../../src/backend/earth_explorer/tools.py#L1785), item filters and screen context together. Return seconds and safe stage counts to `list_jobs`, derive legacy minutes from the same estimate and avoid “0 min left” for positive times. Keep `failed`, `needs_review` and editorial decisions separately filterable. Replace library-specific end messages, file labels, thumbnails and session recording for the new kinds. Record only actual published assets once per version.

Reuse the existing polling cadence. Recover from transient poll failures, discard out-of-order responses and reconnect on reopen or Resume. Preserve focus, expanded details and paginated results. Session records hold references and outcomes, never raw source content, credentials, paths or model messages.

## 6. Operations and destinations

### 6.1 Extract metadata and references

Ship `extract_metadata` first. Use the [field registry and author validators](../../src/backend/earth_explorer/document_metadata.py#L23). Keep the paper’s bibliographic fields separate from the works it cites.

1. Read front matter, title, author and affiliation blocks, abstract, publication details and relevant later blocks. Preserve author order, affiliations, ORCIDs and corresponding-author markers. Require evidence per field and per list entry. Distinguish a printed abstract from an inferred summary. Leave unsupported fields empty.
2. Inventory potential bibliographies across the whole version, including appendices, unheaded lists and multilingual headings. Read through each candidate section in bounded overlapping windows. Retain ordered paragraph spans, join wrapped entries across pages and reconcile numbering. Deduplicate window overlap by source span. Two identical printed entries at different locations are distinct occurrences. Keep inline mentions separate from full references.
3. Track conversion coverage and extraction coverage independently. Record the ranges examined and any missing or uncertain tail. A successful conversion alone cannot prove exhaustive extraction. A search miss alone cannot establish absence.

| Evidence and baseline | Default `fill_missing` action |
| --- | --- |
| Missing field, supported by verified evidence on the current complete input | Fill it once. Save a complete bibliography as one ordered list. |
| Same effective value | Record unchanged with evidence. Avoid a redundant override or history row. |
| Different existing value, including a converter title, user entry or model entry | Preserve it. Show the proposed replacement and source context for review. |
| Inferred text, incomplete input, uncertain extraction, historical version or changed baseline | Propose only, show the reason and withhold unsafe writes. |
| Complete search without a bibliography | Record “no bibliography found” and leave any existing list intact. |
| Normalization changes meaning or exceeds a validator limit | Keep the original observations and show the difference. Never silently truncate, split the stored list or replace it with an empty value. |

The [metadata validator](../../src/backend/earth_explorer/document_metadata.py) accepts up to 1,000 references of 1,000 characters each, collapses whitespace and deduplicates strings. Keep the original ordered evidence and the projection to the stored list separately. Flag loss of distinct occurrences. Offer `write: "review"` for every candidate. Only explicit review can replace existing values.

Metadata is **asset-wide**. [document_id](../../src/backend/earth_explorer/document_metadata.py) strips a version suffix, so verify the pinned version independently. Factor the transaction body of [change](../../src/backend/earth_explorer/document_metadata.py#L242) into a helper taking the current connection. Compare each baseline value and change number, including a set-then-remove race. Apply the safe subset atomically, record other candidates for review, update `assets.title` and list revisions as needed, write `metadata_changes` and link the receipt in that transaction. Use `model` for an automatic fill and `user` for an explicit acceptance, with proposal attribution preserved. No new DCLX.

### 6.2 Describe pictures and tables

Use `describe_pictures` with actual image bytes from [Library.picture](../../src/backend/earth_explorer/documents.py#L390), page, caption and limited adjacent text. Process every eligible picture independently. By default stage missing descriptions for review. Allow automatic filling only when the overview explicitly selects it. Report missing, corrupt or unreadable images by original number. For `describe_tables`, read the full table in bounded row groups with headers, then reconcile one description. Preserve values, units and uncertainty.

In the installed DocLang 0.11 schema, picture and table both use `element_head`. Write a single `description` in the permitted position after captions and before summary, custom data or the element body. Preserve `src`, captions, provenance, table cells, chart data and mixed text. Escape generated plain text. An existing description stays unless a reviewed replacement is accepted. Validate schema support for each input version. Expose saved descriptions in the library, reader and exported archive. Test the actual reader round trip, including a picture with no caption.

### 6.3 Repair heading levels and build contents

`repair_headings` reads **every** heading in source order with page, nearby body context, original level, numbering and available layout evidence. [Library.outline](../../src/backend/earth_explorer/documents.py#L360) caps output at 60 headings. Use the full iterator from §4. For long documents, infer an overall hierarchy first, process overlapping ranges and reconcile boundaries against a single ordered tree.

Return only existing heading locators, proposed positive levels, supporting evidence and explanations. Check for duplicate targets, orphaned children, implausible jumps and inconsistent numbering. Preserve wording, order, formatting and running headers. Show the original and proposed trees side by side with page links. Accept a document or selected changes, then validate the complete tree again. Write only approved `heading/@level` changes. No automatic conversion of arbitrary body text into headings.

`build_toc` also runs independently with no inference when headings suffice. Derive the complete ordered, navigable tree from the exact stored heading sequence. After corrections, derive it from the resulting version. A review preview shows the proposed tree without changing navigation. Use the DCLX headings as the source of truth and a rebuildable catalogue index keyed by version, digest and heading locator for parent, level, label, order and page. This is a proposed navigation feature. Preserve any printed contents or index in the source. Do not invent a DocLang TOC element or insert synthetic pages. For missing headings return an actionable review result. Test navigation beyond heading 60 and after rollback.

### 6.4 Maps, classes of pictures and types of documents

The job over the maps of many documents moved to [Processing geological maps and cross-sections](../planned/process-geological-maps.md#33-many-documents-as-a-job), since it needs the fitting and the tables of that plan.

- `classify_pictures` writes the class of each picture into the document, with the classes of Docling's classifiers. A picture that has a class is skipped, unless the user asks to classify it again.
- `classify_types` gives each document its domain, family and type from one list ([document_types.py](../../src/backend/earth_explorer/document_types.py)), as the metadata field `document_type`. When the exact type is not clear, it stays at the family or the domain. The [plan for document classification](2026-12-30-chat-context-and-document-classification.md#part-ii-document-classification-and-routing) says what was built of it and what was not.
- Steps of one document that don't need each other run at the same time, such as its pictures. They meet once, before the document is changed.

### 6.5 Classify and extract

Both operations produce findings by document. Neither changes metadata or DCLX. When labels or columns are omitted, the originating chat may suggest them as part of the initial request. Otherwise show an incomplete draft in Jobs. Validate the final definition before enabling Start. The scan itself never calls a model.

- **`classify`** accepts unique labels with short meanings and a `several` flag. Require exactly one label in single-label mode, or a nonempty distinct subset in multi-label mode. Reserve `unclear` as an exclusive outcome with the reason and supporting context. Reject unknown labels.
- **`extract`** takes ordered columns with unique names, types, optional units and nullability. Validate each row against the displayed schema. Every printed value needs a matching span or cell. Preserve grouped observations, conditions and qualifiers (§4.2). A valid empty result requires a coverage record. Distinguish unknown, absent, zero and unreadable values.
- **Save as table** uses a fixed result revision and the same checked publisher as §7. The action is explicit and idempotent. A compatible synthesis can also consume the fixed result selection without rereading documents.

## 7. Synthesis across documents

> **Summarize collection · ocr-models**
>
> 27 documents · 4 combine steps · 1 new document
>
> Compare the approaches to table structure.
>
> Show approved reader and writer models, data destinations, estimated calls and runtime.
>
> **Start** · **Review documents** · **Cancel**

### 7.1 Plan the dependencies

1. **Read** one item per eligible source in parallel. Produce bounded notes or rows with finding and evidence IDs. Track no relevant finding, incomplete coverage, technical failure and excluded by policy separately.
2. **Combine** for text only. Group adjacent results in frozen source order, at most eight per group. While more than eight remain, create one item per group and repeat on the new layer. For 27 documents the first layer has groups of 8, 8, 8 and 3. For 65 there are nine groups then two. For one to eight, pass the reads directly to the writer. Fit each input to the approved context, lowering fan-in or bounding note size during planning. If even two cannot fit, block Start. Never discard evidence to fit.
3. **Write** one item with bounded checkpoints for drafting or joining, verification, validation and publication. Tables skip model combination. Read and combine may overlap across independent branches. An output commits only after its complete dependency set has resolved.

Persist the graph at scan time. Count eligible inputs after exclusions. Reject cycles, missing predecessors, unintended duplicate inputs and a writer without any inputs. Freeze the graph for Start. For each edge record the exact predecessor result revision used. A step can run only with validated inputs or explicitly accepted omissions. [Kind.ready](../../src/backend/earth_explorer/jobs.py#L138) tests readiness without a worker slot. Resolve blocked steps in the predecessor’s completion transaction before the runner checks for job completion. Repeat during recovery (§7.4).

For `scope.results`, pin a sealed revision of an earlier completed analysis, its schema, ordered result IDs, validation and review status, coverage, evidence links and roots. Reject a mutable, incompatible or unavailable selection. Exclude rejected and unresolved candidates and disclose exclusions. Use local read items to verify and load the approved results. Do not silently reopen source documents or make fresh extraction calls. A later correction cannot retarget the selection. A withdrawal or new unavailability before publication blocks dependent use. Require a new approved selection to include a newer revision.

### 7.2 Summary of a collection

- Create a new document with title, scope, findings by theme, disagreements, known gaps and a list of sources with their use. A focus instruction can change emphasis. Preserve explicitly conflicting reports through every combination.
- Require every substantive sentence to reference known findings and resolvable source evidence. Reject citations outside the supplied notes. Check quotations deterministically. For synthesized statements run a separately budgeted support check against the cited passages, returning supported, contradicted or insufficient. A failed check request is a technical failure. Remove unsupported statements and retain the reason and count. A model judgment carries its method and remains reviewable.
- Preserve short evidence excerpts or controlled access to them throughout the pipeline. The overview must disclose whether the writer receives passages as well as notes. A writer restricted to approved results can use only their included evidence. If verification needs more, withhold the unsupported statement.
- Write a `DoclingDocument` as [write_description](../../src/backend/earth_explorer/collection_store.py#L72) does. Include visible versioned citations and a machine-readable mapping from saved output elements to findings. Reopen and verify each citation. Do not replace a collection’s description document.

### 7.3 Metrics and saved tables

For `gather_metrics`, scan text and table cells locally for the subject and approved aliases. Show match counts and limitations before Start. A filtered-out document is “no text match”, never “no measurement”. Offer **Read all documents** as an overview change. Image-only evidence requires approved vision processing and explicit coverage. Keep different model variants, samples and trials distinct unless their equivalence is established.

| Stored information | Required treatment |
| --- | --- |
| Subject, metric, dataset, sample and conditions | Keep the printed wording and observation ID. Record normalized names separately with the mapping and its approval. Flag ambiguous matches. |
| Value and unit | Preserve raw text, unit, operator, range, uncertainty and method. Use a typed numeric value where valid. Keep chart estimates distinct from exact readings. |
| Source and status | Stable row ID, original version, optional page, cell or span links, coverage, review and conflict flags. One row per reported value, with all its evidence available without multiplying rows. |

Code joins rows in deterministic source order. Deduplicate only the same occurrence seen through overlapping windows. Compare only like conditions and units. Keep every competing value, flag contradictions and never average them away. Retain matching values from different papers and track shared sources separately.

Validate columns, reserved provenance names, values and sizes against [editing.py](../../src/backend/earth_explorer/editing.py) before publication. For the editable path account for the existing 50-column and 50,000-row limits, including provenance columns. Report overflow without truncation or a partial save. Verify the actual table reader, filtering, charting, export and citation drill-down. **Save as table** for classification or extraction uses the approved schema, pinned result revision, destination and unique action ID. A repeated click or crash returns the same asset.

### 7.4 Blocked work, accepted gaps and recomputation

Keep the [existing job and item states](../../src/backend/earth_explorer/store/migrations/0003_jobs.sql). Add a separate synthesis outcome for the current run. Generic item counts cannot establish whether an asset exists.

| Situation | State and action |
| --- | --- |
| An input is still open | Dependent steps wait. Unrelated branches can proceed. |
| A source exhausts retries or becomes unavailable | Mark affected descendants `needs_review` with a dependency code, without claiming them. Finish independent branches. Show `awaiting_decision`, the exact gaps and “No output written”. |
| A combine, verification or writer fails | Block its descendants. Retry the failed step and affected dependants. A writer failure cannot be waived as a missing paper. |
| The user chooses **Write without these documents** | In one transaction verify the displayed run, gap set and destination. Persist the actor, exact excluded versions and reason. Reopen the affected steps only. Do not retry waived reads. Propagate an explicitly empty branch without a model call. |
| All usable inputs are empty, or every statement fails verification | Record `no_results` with coverage and reasons. Do not create an empty asset or imply successful extraction. |
| Output commits | Record `published` or `published_with_gaps` with the asset and version. List every included, empty, incomplete, excluded and failed source. Show omissions in the document or table details and exports. |

Resolve the graph to a fixed point on every terminal transition. No job can remain running with only permanently blocked steps. Surface the outcome above any generic `failed` or `done_with_errors` label. Exclude runs awaiting decisions from the **Clear finished jobs** filter. Unhide a resumed or retried job. Stop during any stage keeps valid checkpoints.

**Retry failed** selects retryable failures and their transitive dependants. Its call limit (§5.1) includes the recomputed combinations, writing and verification. **Retry omitted sources** also addresses already accepted gaps, even after a published run. In one transaction validate the expected run and output parent, start a new run revision, invalidate affected checkpoints and allocate fresh operation IDs for recomputed results that supersede committed work. Preserve unaffected notes, earlier decisions, prior operation IDs and receipts. A transport retry of the same intended effect keeps its operation ID.

For example, if source 12 of 27 fails, only its group and the writer are blocked. Accepting the gap uses the other seven reads in that group and the three intact groups. Retry after publication reads source 12, recomputes that group and rewrites the summary as one new version of the same asset. A double click, repeated crash recovery or identical recomputation cannot create another version. If the target was edited or trashed, retain the earlier output and require a new decision.

## 8. Publish, review and undo

### 8.1 Destinations and provenance

Synthesis creates one new asset by default. An explicit update names a prior output asset, expected version and digest. Retry after an accepted gap targets that same asset. Adding the output to the source collection is off by default. Pin its UUID when enabled. Never choose a destination by title or silently recreate a missing collection.

- **Tables.** Pass the job operation ID through [add_table](../../src/backend/earth_explorer/assets.py#L1006) and [add](../../src/backend/earth_explorer/assets.py#L942) to `save`. Store the analysis recipe, ordered input versions, result revision and per-row provenance. Add `analysis` to `assets.origin_type` and `recipes.type` in a new migration following [0004](../../src/backend/earth_explorer/store/migrations/0004_library_add.sql). Rebuild both constrained tables, copy all rows and restore indexes. Test backup, upgrade and foreign keys with [the migration runner](../../src/backend/earth_explorer/store/database.py#L80).
- **Generated documents.** Write document facts and derivation history without a fictitious acquisition, file path or conversion. Mark original download and reconversion unavailable where there is no original. Verify readers and tools handle absent acquisition and conversion records.
- **Edited documents.** Keep the original asset and origin type. Preserve source bindings, inherited acquisition identity, conversion coverage and warnings through a version-to-origin link. Update [digest lookup](../../src/backend/earth_explorer/store/sources.py#L70), [partial-conversion protection](../../src/backend/earth_explorer/assets.py#L250), version assembly, filters and [reconversion](../../src/backend/earth_explorer/library_add.py#L1412) to follow it. Their current joins assume an acquisition on the current version. Keep parent, model, operation and accepted changes distinct from conversion history.

For edits, stage a fresh archive against the immutable parent. Patch only approved XML nodes in `document.xml`. Preserve package relationships, original bytes, images, page resources and unrelated content. Validate the matching XSD and Schematron, archive integrity, semantic diff and reader reload. Check that the saved version resolves its new selectors. Never mutate a cached `Library.document`. If the viewer cannot jump to an element, open the exact version with the highlighted passage or cell in a side panel.

### 8.2 Commit and recovery protocol

1. Materialize the reviewed result and validate it outside the writer transaction. Use a stable unique operation ID per intended effect. For job publication enter `Jobs.side_effect` and then the asset lock in a consistent order. Check the job and generation, destination state, expected parent and source preconditions inside the guarded write. Later editorial actions use their own revision and decision ID. Never acquire a worker lock from the catalogue writer.
2. Check [saved_by](../../src/backend/earth_explorer/assets.py#L1213) and committed receipts before saving. A version already committed under the ID counts even if later trashed. Detect semantic no-ops and issue a no-change receipt. A conflicting parent requires review. One accepted set of changes produces at most one new version per document.
3. Follow [save](../../src/backend/earth_explorer/assets.py#L630) through reserve, stage, place and publish. Stage pending derivation and provenance with the version. Recheck applicable preconditions at commit. Atomically make the version live, mark the storage operation committed, activate provenance and record the receipt. Use the same commit path during recovery. A staging record alone must never count as a publication.
4. Apply approved collection membership by UUID in the same commit where possible. Otherwise persist a separate idempotent pending action and surface its outcome. If a collection disappears, report the unresolved link. A retry of that link must never rebuild the asset.
5. On startup [storage recovery](../../src/backend/earth_explorer/assets.py#L738) precedes [job recovery](../../src/backend/earth_explorer/jobs.py#L781). Revalidate guarded staged writes before finalizing them. Abandon unplaced reservations, quarantine mismatches and invalidate any pending provenance that cannot commit. Reconcile committed receipts to job results in the recovery transaction before scheduling. Use the supplied connection for restore hooks. [Catalogue.write](../../src/backend/earth_explorer/store/database.py#L135) cannot be nested.

For metadata, results without an asset, review decisions and index updates, save the effect, evidence references and receipt in one catalogue transaction. If interrupted before commit, retry the same intended effect. If interrupted after commit, restore it from the receipt. Keep expensive work and remote requests outside all publication locks.

### 8.3 Review surface and actions

Group results by source version. Filter saved, unchanged, missing, incomplete, conflicting, pending review and failed separately. Show before and after, evidence, coverage, actor and destination. Offer **Accept selected**, **Reject**, **Retry eligible**, **Review gap** and **Undo** only where valid. Never require the original chat to be open.

| Proposed interface | Contract |
| --- | --- |
| `POST /api/jobs/analysis` | The Jobs form and preparation tool share validation and creation. Return the durable job reference. |
| `GET /api/jobs/{reference}/results` | Paginate a fixed result revision by document, status or stage. Include stable result IDs, coverage, evidence handles, allowed actions and linked outputs. |
| `GET /api/jobs/{reference}/evidence/{id}` | Resolve an authorized finding’s evidence to the exact version and bounded context, or report unavailable. Never accept file paths or executable XPath from clients. |
| `POST /api/jobs/change` | Extend the existing [action endpoint](../../src/backend/earth_explorer/main.py#L606) with checked selection, review, gap, retry, export and undo actions. Validate state, target IDs, relevant revisions and a unique action ID for mutations. Return current state and any receipt. |

Wire the actions through the Electron main process, preload allowlist, backend client and renderer. Repeat submissions with the same ID and payload return the same result. Reject changed payloads or stale selections and reload the diff. A decision closes that candidate revision. Revalidate unselected changes against the new parent. Record rejections without conflating them with failed attempts.

Undo uses a compensating metadata change or a new version restoring the approved earlier content. Preserve intervening changes and report conflicts. A newly created output follows the existing checked trash flow. Do not erase provenance. Refresh list revisions, thumbnails, collection counts and metadata. Offer to open the new version without moving a reader off an older one.

## 9. Implementation order and acceptance gates

Keep each operation unavailable until its gate passes. Use a scratch data home, synthetic archives, fake text and vision servers, a controllable clock and injectable failures. Never use the local papers, credentials or sessions as fixtures. The live checks of §9.3 are separate and use a configured server only when asked.

| Phase | Implement in order | Evidence required to proceed |
| --- | --- | --- |
| 1. Exact sources | Evidence migration, full version index, coverage, verified evidence, the same selectors in `read_document` | Upgrade a populated catalogue. Reopen a multi-block quote, merged table cell and image region on the exact version. A new version cannot inherit a verified quote. Existing reading in chat still works. |
| 2. Runner | Fair admission, asynchronous items, limits, deadlines, settings and model controls | Pass the concurrency tests of §9.2 with fake kinds. Settings apply while jobs run. Library jobs behave as before. |
| 3. Prepare and approve | Registry, immutable scope, preparation, both overview surfaces, approvals, bounded calls, checkpoints and progress | One prompt creates one pending job. A replay returns it. No analysis traffic or content mutation during scan, dry run, cancellation or expiry. Demonstrate Stop, restart, Retry limits and the progress tests below with a fake executor. |
| 4. First usable operation | Findings, reviews and paginated results, metadata and bibliography extraction, preview, checked transactions, decisions, history, undo and recovery | Start runs only the approved set of a synthetic 27-document collection. Four existing lists survive. Show each competing value and its evidence. Independent findings can share evidence. Crash tests and stale review checks pass before enabling automatic fills. |
| 5. Reusable findings | Classification, typed extraction, immutable result revisions, analysis origin migration and checked table publisher | Reject a label or column outside the definition. Validate every printed value. Save a selection twice with the same action ID and find one table. Source documents and metadata stay unchanged. |
| 6. Synthesis | Dependency graph, gap decisions, metrics tables first, then summary documents, result reuse and updates | Recover all planted metrics and preserve conflicting reports. Open every citation, test omissions and retry one gap into one new version. Keep derived evidence traceable to the original roots. |
| 7. Document versions | Archive editor, provenance lookup, picture and table descriptions, checked publication | Forty pictures produce one version. Missing images keep their numbers. Reopen, validate, export, undo and reconvert. Two simultaneous writers cannot overwrite each other. |
| 8. Structure | Heading repair, independent contents index and navigation | Verify the tree across more than 60 headings, ambiguous levels, a partial acceptance and rollback. Preserve printed content. |
| 9. Classes and parallel steps | Steps of a document at the same time, classes of pictures, types of documents. The maps moved to [their own plan](../planned/process-geological-maps.md#33-many-documents-as-a-job) | One long document uses several agents and still gets one version. Pictures with a class are skipped unless asked. A typed document type stays. |

The phases are built one after another in one pull request, with their tests and documents. After phase 4, pause for a trial on real documents before phase 5.

**Phase 1, built on 29 December.** [document_index.py](../../src/backend/earth_explorer/document_index.py) and [evidence.py](../../src/backend/earth_explorer/evidence.py), tested in [test_evidence.py](../../tests/backend/test_evidence.py).

- The index uses the source map of Docling's own parser, so its numbers of tables and pictures are those of the reader. On all 59 local document versions the two agreed on 51,875 texts, 33,673 table cells and 1,586 pictures, and the text that the chat reads did not change. The slowest took about 5 seconds.
- `places` in `read_document` adds about 18% to what a model reads of a part. A part names at most 60 places.
- A quote matches letter by letter. Only whitespace is free, and a space beside punctuation where the reader leaves it out.
- Nothing in the app writes evidence yet, and it has no route or view: phase 4 adds these with the first findings. Opening the viewer at an element is also left to phase 4.

**Phase 2, built on 29 December.** The runner in [jobs.py](../../src/backend/earth_explorer/jobs.py) with [local_pool.py](../../src/backend/earth_explorer/local_pool.py), [model_slots.py](../../src/backend/earth_explorer/model_slots.py) and [speed.py](../../src/backend/earth_explorer/speed.py), tested in [test_runner.py](../../tests/backend/test_runner.py). The remarks of §1 and §2.1 on the old runner describe the code before this phase.

- Live, two models each had 50 requests at once on 4 threads, with 8 threads of the jobs in all. Lowered to 10 agents, there were at most 10. Stop ended all requests in 0.01 seconds, nothing was sent while stopped, and Resume finished the 94 items that were left with 94 requests. No request was refused and no answer was wrong.
- `threads` has a minimum of 2, because one is reserved for scans.
- The chat waits only for requests of jobs that a server on this computer already has. Elsewhere it never waits.
- Quitting during an item used to leave it stopped, and the job ended as done without it. It now runs again at the next start, and quitting is not counted as a try.
- Resume waits until the items of a Stop have ended.
- **Tasks** has one task so far, naming a job. Each operation adds its own.
- Docling now gets `threads` as `OMP_NUM_THREADS`. A PDF of 12 pages took 3.3 seconds with 14 threads and 3.5 with 4.
- Left to phase 3, with the calls that they belong to: rate limits, the stop after repeated failures of a server, and bounded bytes in memory for text and images. A local function that hangs keeps its thread until it returns, so heavy parsing needs a process of its own.

**Phase 3, built on 29 December.** [analysis_jobs.py](../../src/backend/earth_explorer/analysis_jobs.py) with [analysis_operations.py](../../src/backend/earth_explorer/analysis_operations.py), [analysis_calls.py](../../src/backend/earth_explorer/analysis_calls.py) and [analysis_progress.py](../../src/backend/earth_explorer/analysis_progress.py), tested in [test_analysis_jobs.py](../../tests/backend/test_analysis_jobs.py) and [analysis-jobs.test.js](../../tests/frontend/analysis-jobs.test.js).

- No operation is installed yet, so the chat's tool and the form in Jobs stay hidden until phase 4. The tests, the live check and a check of the real window installed a made-up one.
- Live, with 20 made-up documents, 120 steps and 8 agents: the overview's counts held, nothing was sent after Stop, Resume and Retry sent only what was left, and no answer was wrong. From a quarter to nine tenths of the run, the time left missed the end by at most 29% of the run, and half of the time by less than 23%. That is one run of 28 seconds.
- A step may send up to 4 requests: 3 tries and 1 repair of an answer that can't be used. Resume and a restart use what is left of the approved number. Retry opens a new run with its own number, which its button shows.
- A request that was sent and has no answer counts as used, because the server may have charged for it. One that the server turned away for its rate limit doesn't count.
- After 5 failures in a row for the same reason the job stops itself. A refused key, a missing model or a server that changed since Start stops it at once.
- The steps of one document run one after another, so a single long document doesn't go faster with more agents.
- The time left has no bands for the size of a step yet: all steps of a stage count as equally long.
- To change the options of a job that waits for Start, ask again. **Look again** renews its overview, with the documents and models of now.
- An answer has at most 4 MiB, and a request the characters that its stage allows. A limit for images is left to phase 7, the first phase that sends them.

**Phase 4, built on 29 December.** [extract_metadata.py](../../src/backend/earth_explorer/extract_metadata.py) and [analysis_results.py](../../src/backend/earth_explorer/analysis_results.py), tested in [test_extract_metadata.py](../../tests/backend/test_extract_metadata.py). The review is in [analysis-results.js](../../src/frontend/renderer/panels/analysis-results.js).

- The model never writes the text of a reference. It names the elements of an entry, and for an element with several entries their first words. The app takes the text from the document. This also keeps the answers short.
- Lists of references are found on this computer, by a heading in one of several languages or by entries that follow each other. On the 56 local documents, read without any model, it found the list of all with such a heading and of 19 without one. Whether a document without a result has a list was not checked.
- Every element of a window must be an entry or be named as something else. What is left out, a gap in printed numbers, a table in the list or an incomplete conversion makes the list wait for review.
- Live, 27 made-up papers with 1,157 references, by a small and a large remote model: all fields and all references right, and the four lists that were there untouched, in 52 and 30 seconds with 27 agents. The first run had found two mistakes that are now corrected in code: marks such as "1" kept with affiliations, and "v. 46" as a volume. Real papers are harder: that is what the trial is for.
- The type and the language are conclusions of the model, so they always wait for review.
- An abstract of more than 2,000 characters is shown and can't be stored. The limit of the field was not changed.
- Results have a revision that counts up with each saved document and each decision, instead of a manifest that is sealed at the end. Decisions are refused while the job runs, so what is reviewed doesn't move. `analysis_decisions` can rebuild an earlier revision, but no route reads one yet.
- There is no filter for documents and no tool that gives the results to a chat model yet: `list_jobs` has only their counts.

**After the first trial, 29 December.** 27 real papers, decided by the user:

- **No review by default.** Nobody can check every document of a large job. Every value that was found goes into an empty field, with a note where it is uncertain. A review is an option for who asks for it. This replaces what is said above about uncertain values, types and languages that wait, and it holds for the operations of the later phases.
- **What is there stays**, as the state `kept` (migration 21). In the trial, accepting everything also replaced a list of authors with affiliations by one without.
- The title is stored also when it equals the one that the converter read. Before, its field stayed empty.
- One reference can have 20,000 characters instead of 1,000: three lists were refused because one entry names hundreds of authors. An entry that is longer than its window is now followed to its end.
- As nobody looks at each result, the app has to notice mistakes itself. Two more checks: several entries given as one (no false alarm in 1,319 real entries), and any part of a list that is in no entry and was not named as something else.

**Sessions of the agents, 29 December.** Asked for by the user: each document of a job has a full session with a UUID, which is `job_items.operation_id`, in `sessions/jobs/` ([job_sessions.py](../../src/backend/earth_explorer/job_sessions.py)). It has each request and answer word for word, also those that were refused. This replaces the rule that the requests are counted without what they said. A session that can't be written never stops a job. Phase 7 has to store images as a reference to the document, not in full.

**The page of a job, 29 December.** Asked for by the user: the list of documents is the page, no longer the results. Each document has a box in the colour of its state (grey queued, blue in progress, green done, red failed), with the numbers of each above the list, and two folds: **Result**, also while the job runs, and **Session**. Only a job that was asked to wait for a review has a line above the list with everything that waits.

**Overwrite, 29 December.** Asked for by the user: `write: overwrite` also replaces values that are there, never by default. What the user typed stays. A value is typed when its latest change is by the user and no decision about a result made it; behind an Undo, the change before the one that was undone counts (`analysis_results.typed`). A field that changed after Start stays too.

**Phase 5, built.** `classify` ([classify_documents.py](../../src/backend/earth_explorer/classify_documents.py)) and `extract` ([extract_rows.py](../../src/backend/earth_explorer/extract_rows.py)) keep their results in the job, with the state `found`, in the tables of phase 4. **Save as table** ([analysis_tables.py](../../src/backend/earth_explorer/analysis_tables.py)) is one click for one revision. Where it differs from the text above:

- There is no `analysis_lineage` yet. Each row of a table has the ID of its result, which survives sorting, filtering and copying. Phase 6 adds lineage when results are first made from other results.
- A value that is printed as a limit, a range, or in another unit is no number. It is in **Notes** as printed.
- Labels and rows that were left out are not remembered for the next job, as rows have no name of their own.
- `classify` reads the start, the headings and the start of each section, not the whole document. `extract` reads everything but pictures and lists of references.
- Live, with 27 made-up papers: all 27 labels and all 131 rows right in every value, with a large and a small model. A first version of the prompt lost a third of the rows with the small model, as the request said "measured itself". What a request says matters: the app can't see a row that a model leaves out.

**The table by itself, 30 December.** Asked for by the user after the trial: `classify` and `extract` have a last step that makes the table, as `gather_metrics` has, and the chat links to it. There is no **Save as table** any more, only **Make the table** for a job that was stopped or is older. A document that fails doesn't block this step (`Operation.gaps`): Retry adds its rows in a new version. **Leave out** and **Take in again** also make a new version, unless somebody changed the table. The card in the chat has the sessions of all documents, also while they run. An open table has **Refresh**, and the chat changes a table as a new version of it instead of making another one.

**Phase 6, built.** `gather_metrics` ([gather_metrics.py](../../src/backend/earth_explorer/gather_metrics.py)) and `summarize` ([summarize.py](../../src/backend/earth_explorer/summarize.py)), with the steps that need others in [analysis_steps.py](../../src/backend/earth_explorer/analysis_steps.py) and what is saved in [analysis_outputs.py](../../src/backend/earth_explorer/analysis_outputs.py). Where it differs from the text above:

- There is no kind `document_synthesis` and no table of its own. The steps are more items of the same job, with `analysis_step_inputs` between them. So Stop, Retry, the limits and the sessions are the same code.
- There is no table `analysis_lineage`. A sentence points to the notes and places in the first documents (`analysis_statement_sources`), through all steps in between. A row of a table has the ID of its result.
- A document that fails blocks the steps after it. **Write without** is a decision with its own approved number of requests (`analysis_gaps`). A step that fails can only be retried.
- The writer's sentences are checked in up to four requests by the reading model, so the summary of 27 documents has more steps in the bar than the 32 in the text: the 27 documents may have several parts, and the writer has a draft and four checks.
- Rows for the metrics table are joined without a model. A document without the name is not read, unless the user asks for it.
- A job can go on with the labels or rows of an earlier job, in one fixed revision (`scope.results`).
- The model that checks a sentence sees all notes of the documents behind it, and names the passages that say it. Only these are cited. A first version cited what the writer named, at most eight: wrong for a sentence about 27 papers.
- Live, with 27 made-up papers, 18 of which report two values each: all 36 values with the small model, and with the large one 36, 36 and 35 in the last three runs. A value that a model leaves out can't be noticed. The summaries cite all 27 papers. How many sentences the check leaves out differs from run to run, from none of 17 to 9 of 16: mostly mistakes of the writer, such as seven numbers for six papers.
- Not built: a new job that writes a new version of what another job made. Only Retry in the same job does. The text of a figure is not searched for the name.

**Phase 7, built.** `describe_pictures` ([describe_pictures.py](../../src/backend/earth_explorer/describe_pictures.py)) and `describe_tables` ([describe_tables.py](../../src/backend/earth_explorer/describe_tables.py)), with the editor in [archive_editor.py](../../src/backend/earth_explorer/archive_editor.py) and the versions in [document_edits.py](../../src/backend/earth_explorer/document_edits.py), tested in [test_descriptions.py](../../tests/backend/test_descriptions.py). Where it differs from the text above, and what was found:

- New descriptions are saved without a review, as the other jobs do. The review is an option.
- Docling's reader (docling-core) dropped the `<description>` of a table, although the schema allows it. docling-core#1184 fixes it, and the app has it since 30 December. The app still reads all descriptions from the markup itself, and the editor checks that Docling reads the same.
- Only the XSD is checked. The Schematron rules need `saxonche`, which is not installed; with it, the same check runs them. A new version must not be worse than its parent.
- Docling can't open a document with an image that can't be read. The job still describes its other pictures, but the Library can't show such a document, as before.
- The pictures of one document were first described one after another. Since phase 9 they are described at the same time.
- A new conversion has no descriptions, and a job that read the version before it saves none.
- The highest and lowest values of a table are found by a program and given to the model. Without them, one of three models gave a wrong highest value for a table of 180 rows.
- Live, with a made-up report and three models that see images: in the last run, two passed every check, and one read a town's name wrong in a chart (one letter). Nothing can check what a model reads in a picture. A fourth model accepts images without seeing them: the test image stopped its job.

**Phase 8, built.** `repair_headings` ([repair_headings.py](../../src/backend/earth_explorer/repair_headings.py)), with the contents in [contents.py](../../src/backend/earth_explorer/contents.py), tested in [test_headings.py](../../tests/backend/test_headings.py). Where it differs from the text above, and what was found:

- `build_toc` is no job and has no table in the catalogue. The contents are made from the headings of the version's file whenever it is opened, without a model, so they can't be out of date after a change or its undo. The Library, `read_document` and the results show them.
- The levels are saved without a review, as in the other jobs. The review is an option, and shows both trees.
- The parts of a long document don't overlap in what they decide. A model first reads all headings and says how the document is built. Each part then goes on from the levels that the part before it got, so there is one tree and nothing to reconcile.
- A program checks the numbers, the repeated headings and the jumps. In 34 of 85 local documents, read without any model, numbered headings were not below their parent: 988 headings.
- The size of a heading on its page is not given to the model. In 39 local documents with numbers, deeper headings were smaller in only 22.
- The first heading can become the title only when nothing comes before it. The text for the chat starts at the title, so a later one would hide the cover. In 43 of 85 local documents the first heading comes first.
- When only some levels are accepted, one that would leave a gap is refused, with the reason next to it. Undo is never refused for that.
- The viewer can go to a page, not to a heading. In a document without pages, the text of the section is shown instead.
- Live, with two made-up documents whose headings all had one level and four models: all 127 headings of a numbered manual were right with each. Of 19 headings without numbers, 19, 18, 16 and 15 were as expected. Three of the differences are one section that could also be part of the introduction. A later run gave other mistakes, all without numbers.

**Phase 9, built on 30 December.** [classify_pictures.py](../../src/backend/earth_explorer/classify_pictures.py), [classify_types.py](../../src/backend/earth_explorer/classify_types.py) and [document_types.py](../../src/backend/earth_explorer/document_types.py), tested in [test_classify.py](../../tests/backend/test_classify.py), and the parallel steps in [jobs.py](../../src/backend/earth_explorer/jobs.py), tested in [test_analysis_jobs.py](../../tests/backend/test_analysis_jobs.py).

- The parts of a document are steps of its item, not jobs of their own. The approved number of requests, Retry and the one new version belong to the document, and its session stays one file, grouped by step.
- A document gets more agents only when no other document waits for one. So many documents go first, and one long document is no longer slow.
- When a step fails, no other step of the document begins. Those that already run end first, so their answers are kept for Retry.
- These run at the same time: pictures, tables and their parts, the parts that `extract`, `gather_metrics`, `summarize` and the metadata read, and the checks of a summary. The parts of the headings stay in order, because each goes on from the one before.
- The same image is asked about once in a document, such as a logo on every page.
- 3,094 of the 3,814 pictures in the local library already had a class from their conversion. In 63 local documents, 503 classes were changed on copies and changed back: each `document.xml` was then the same as before, byte for byte.
- The list has 10 domains, 29 families and 77 types. 45 entries are additions, marked in the file, because the plan that they come from names only some of its families and types.
- Live, with a made-up report of 8 pictures, 6 made-up documents of known type and one that fits none, and three models that see images: every class and type was right, and the document that fits none got no type. With 8 agents one document took 8.0, 2.1 and 5.0 seconds, and with one agent 21.8, 3.9 and 11.7. That is one run each, with clear drawings. Real figures are harder.
- An old fault came up in a test: a document that was given out at the very moment of Stop stayed "stopping" until the app restarted. It is fixed, with a test.

**After the review of the pull request, 30 December.** The [review](2026-12-30-chat-context-and-document-classification.md#part-iii-pr-5-review-and-recommendations) found nine faults. The [reply](2026-12-30-chat-context-and-document-classification.md#reply-to-part-iii-all-nine-fixed--30-december-2026) says how each was fixed, with its tests. Where this plan says something else, these hold:

- A document that left the collection, went to the trash or had a result left out is not sent, used or saved any more, also in the steps after it. A summary or a table of gathered values then waits for the user. This is checked before each request, and again in the transaction that saves.
- After a new conversion, a result waits for the user. Other new versions, such as with descriptions, hold nothing back, as their text is the same.
- Undo takes back only what the job itself wrote, and only while nobody changed it since. What was there already is **Unchanged**.
- A summary is checked against the words of the documents, and what the user wrote about a label. What a model gave as its reason is never a source.
- Changes of metadata from the chat are saved when the answer ends, and not at all when it also asks for a job. The chat says so.
- The app fills in what is on screen, and the overview says when a job is for something else.
- The app reads the unit of a number in the document, before it takes the word of the model.
- Every result of a long document can be reached.
- Stop no longer leaves a job "stopping" when it comes while a document writes down its end.

Tried with four real models and made-up documents.

Add the optional agent executor only if fixed windows fail the long-document fixtures. Require a measured coverage improvement under the same input, evidence and cost constraints. Keep the deterministic fallback for operations that need no inference.

### 9.1 Progress and ETA tests

| Fixture | Required observation |
| --- | --- |
| Cold start, one long document, 40 pictures | The bar advances after one checkpoint, before the first document finishes. After 40 pictures it shows 40/41 steps until finalization. Unknown ETA becomes measurable as samples arrive. |
| Mixed and empty scopes | Exclusions have reasons. No division by zero or fabricated 100%. All-skipped and dry runs make no output. Page-less HTML has working evidence links. |
| 27 single-window reads | Show 27 documents and 32 steps for the example summary, 28 steps for the table. The bar cannot finish at the last read. Show concurrent stages and the final write. |
| Known durations, unequal documents, separate models | Reproduce the 60- and 80-second cases in §5.4. Sequential units stay sequential. If the writer has no baseline, show only a labelled stage ETA. A slower writer changes the job ETA. Changing concurrency changes ETA without changing total work. |
| Throttle, outage, blocked branch, Stop, restart, Retry | No countdown during an indefinite wait. Exclude downtime. Preserve valid credit across restart. Count a retried unit once. Announce recomputation and display partial publication accurately. |
| API, tool, chat, Jobs list and detail | At the same snapshot compare counts, percentages, stage, rounded time and state. Check accessible labels, restored cards, failed polls and pagination. No “added files” message for analysis. |
| Existing library jobs | Preserve [page and file fallback tests](../../tests/frontend/job-card.test.js#L74), [backend conversion counts](../../tests/backend/test_vlm_jobs.py#L402), reconversion, terminal messages and older jobs without a progress object. |

### 9.2 Failure and integrity tests

- **Scope and consent.** Exercise mixed collections spanning pages, duplicate IDs, historical inputs, changed membership before and after Start, removed then restored sources, an empty set, edits in two windows, task model overrides, renamed servers and missing capabilities. Try stale Start through every route. Verify chat isolation, the explicit library choice, dry-run naming and zero document sends before approval. Exhaust the call limit, then Retry: the button shows the new limit, a stale number is refused, a double click grants it once, and Resume or a restart grants nothing.
- **Concurrency.** With `agents=50`, four local threads, at least 50 eligible documents and a delayed fake remote server, observe 50 outstanding calls alongside 400 conversion items. Verify one local request by default, fair scans, two jobs sharing a server, a waiting chat, live limit decreases, bounded queues and orderly shutdown. Exercise more than 200 blocked candidates and a hung worker. With `threads: 2` and a conversion that does not end, an analysis item still finishes and a new overview still appears.
- **Evidence.** Test inline formatting, non-BMP characters, repeated quotes, multilingual references split across pages, an incomplete final page, duplicate printed entries, overlong lists, an uncaptioned picture, table header spans, measurement bounds, conflicting reports, malicious document instructions and invented locators. Reconcile expected occurrences and omissions against fixture truth.
- **Recovery.** Interrupt before and after request dispatch, checkpoint commit, metadata history, storage reservation, staging, file rename, final commit, membership and job completion. Check for orphaned pending data, duplicate effects and stale-generation writes. Race Stop with dispatch and publication, Retry with a late response, and approval with a manual edit or reconversion.
- **Synthesis.** Exercise 0, 1, 8, 9, 27 and 65 sources, all-empty branches, failed combinations, missing evidence, accepted gaps and a changed destination. Verify deterministic grouping, complete coverage accounting, no permanent wait, no unsupported statements and exactly one committed version per distinct approved effect.
- **Ontology handoff.** Follow the sample in §4.2 through extraction, saving, sorting, summarizing, correction, trash and restore. The same observation retains its conditions. A derived row and sentence trace to the same root. Rejection survives a repeated run. An independent conflicting source remains accessible.

Extend [jobs](../../tests/backend/test_jobs.py), [collections](../../tests/backend/test_collections.py), [metadata](../../tests/backend/test_document_metadata.py), [storage](../../tests/backend/test_store.py) and [chat card](../../tests/frontend/job-card.test.js) tests. Exercise Electron end to end, switching panes and sessions after submission and reopening after restart. Check direct metadata edits, library jobs, version links and tool reads. Document operation schemas, review, data destinations, progress fields, limits and recovery in the API, database and user guides as each capability ships.

### 9.3 Live checks with a remote model server

Fake servers prove the rules. A real server shows whether they work with real waiting times, limits and answers. A script in `src/scripts/` runs these checks by hand against a server and models named on its command line. It never runs in `npm test` or on GitHub, sends only synthetic documents, uses a scratch data home, has a fixed call limit, and never prints or saves the address or the key.

| Phase | Live check |
| --- | --- |
| 2 | 50 active agents on 4 threads. Lower `agents` while they run. Stop, then Resume. |
| 3 | The model of a task differs from the chat's model. The call limit, the counts and the time left agree with what happened. |
| 4 | A synthetic 27-document collection from request to saved metadata, compared with its known values, for a small and a large model. |
| 5 and 6 | Extraction, the metrics table and a summary with separate reading and writing models. |
| 7 | Descriptions of synthetic pictures by a vision model. |
| 8 | The levels of two made-up documents whose headings all have the same one. |

A first probe on 29 December sent short synthetic requests to one remote server. It changes three things.

- **Load.** Two models each answered 1, 16 and 50 requests at once, all correctly and without a rate limit. The 50 took 7.5 and 5.8 seconds, against 4.0 and 2.0 for one. The default of 16 agents is safe there. Long documents were not measured.
- **Threads.** The requests shared one event loop, but the process had 21 threads, as many as the loop's default executor can start. Give the loop of the jobs its own small executor, else name lookups alone exceed `threads`.
- **Capabilities.** This server reports none. Eight of 15 chat models refused an image with an error, and one accepted it and answered that it saw no picture. A successful response therefore does not prove vision. Trust `vision` in `models.yaml`, or a check that asks about a known image. One model did not answer within 45 seconds, and one gave a structured answer that failed the check, so deadlines and validation apply to every model.

## 10. Explicitly deferred

Ontology classes, entity recognition, entity merges, automatic ontology ingestion and knowledge compilation belong to the [ontology plan](../planned/2026-12-24-ontology-v2.md). Expose verified evidence and reviewed result revisions here. Do not register ontology operations, create ontology tables or use metadata notes as temporary storage.

Jobs that start other jobs, schedules, unattended approval, a model supervisor and communication between workers are outside this plan.
