# Clean layout review by Astra

25 December 2026 · [Plan under review](2026-12-25-clean-layout.md) · [Library and SQL plan](2026-12-25-library-add-review-by-astra.md) · [Ontology v2](2026-12-24-ontology-v2.md)

**Proceed with the refactor first. Approve the source layout now, and revise the migration before touching live data.** Moving files, changing the owner of session writes, making SQLite authoritative and changing list semantics are four independently testable changes. The proposed order activates new readers before the migrator exists. A perfectly valid empty database could then hide the user's entire library.

The goal for this release is behavioural parity, durable storage and bounded list reads. Defer library conversion, the general job scheduler, ontology ingestion and large tool-module changes. No app or live data changes are part of this review.

## 1. Decisions on the seven questions

| Question | Recommendation | Reason |
| --- | --- | --- |
| 1. Electron layout | Split main and renderer. Keep preload beside main and isolate its small IPC surface. | Privileged and page code have different responsibilities. Retain the current script order and viewer isolation. |
| 2. Split tools now? | Defer until storage and session parity pass. | The registry, Toolbox and shared helpers connect many handlers. Later extract interfaces and helpers first, then one domain per commit with tool-schema and output comparisons. |
| 3. Tests | Keep top-level tests. Use frontend, backend and integration directories. | Node tests starting Python exercise the process boundary. Four current suites do this, including [backend.test.js](../../tests/backend.test.js#L48), documents, models and tools. |
| 4. Electron data | Keep Chromium's existing profile for this migration. | This preserves preferences and avoids creating the target home before the migrator runs. If a portable profile is required later, configure it before Electron initialises, migrate app-owned preferences and exclude runtime caches from backups. |
| 5. Session ownership | Python owns persistence and indexing. Initially retain the JS recorder as an event adapter. | One writer simplifies ordering. A filesystem append and SQL commit still need a recovery protocol. |
| 6. Ontology database | Share catalogue.sqlite for core ontology records and jobs. Keep replaceable caches separate. | Enforce actual version foreign keys and publish work records atomically. Use separate modules and one migration sequence. Batch future ingestion and monitor writer contention. |
| 7. Data root | Use repository .local for development and an absolute EARTH_EXPLORER_HOME override. | Resolve the root once per launch, independent of working directory. Installed builds should use per-user application data. Never infer migration completion from directory existence. |

These choices amend the other plans where they disagree. Record one accepted storage decision in the architecture docs. In particular, future library and ontology work should reuse the same version key, paths, timestamps and connection manager.

## 2. Findings that should block live migration

### A. Activation and recovery need explicit states (§§3.2, 6.1–6.2)

Step 2 falls back when .local is absent. Step 3 creates the catalogue. Step 5 skips migration when that file exists. Startup, a failed migration, a settings write or an Electron profile can satisfy those tests prematurely. The proposed lock inside .local also moves if that directory is renamed on failure.

**Fix.** Use a shared OS-held migration/application lock at a stable path outside the directory being swapped. All new launch paths and the CLI must cooperate. Older versions do not observe this lock, so require them to be closed and check that the source inventory has not changed before activation. Keep the legacy implementation active until a verified cutover. Use a uniquely named private sibling directory on the destination filesystem for the candidate.

| Observed state | Permitted action |
| --- | --- |
| Empty destination, no legacy data | Explicit fresh initialization, schema checks, then record ready |
| Legacy data only | Keep the legacy reader or require migration before enabling writes |
| Candidate or incomplete database | Resume verified batches or quarantine that candidate. Never accept it as an empty library |
| Verified candidate | Close connections, checkpoint WAL, verify again, then activate with a same-filesystem rename into an absent target |
| Both roots populated or unknown schema | Refuse automatic merge or downgrade. Show both locations and recovery choices |
| Active database with completed migration receipt | Open after schema checks. A rerun verifies the receipt and outstanding cleanup |

Record the source identity, schema version, phase, per-file checksums and completion in typed migration tables. Keep activation separate from archiving legacy files. An interrupted or cross-volume archive must resume by verified copy. Never rename an arbitrary existing home to a failure folder. After new writes, restoring an old layout alone would lose those writes.

### B. Protect secrets before creating any candidate (§3.1)

The current [.gitignore](../../.gitignore) covers the original settings and data. I checked the proposed active and failure paths with Git. Neither `.local/config/models.yaml` nor `.local-failed-test/config/models.yaml` was ignored. The failed copy can contain the same credentials as the active home.

Add explicit root ignores for active, staging, failed, backup and lock names **in the first commit**. Test them with synthetic paths, including WAL files and both YAML files. Create private directories (0700) and files (0600) from the start. Redact logs, exclude secrets from baseline fixtures and verify permissions after copying. Restrict managed paths to validated relative descendants of the selected root. External source locators are provenance and can be absolute. Reject overlapping homes, source trees and destination aliases before copying.

A database backup alone cannot restore the application. Pair a SQLite backup with its referenced immutable files, session logs and attachments at recorded offsets and a protected settings backup. Freeze moves and session appends during the initial backup. Test restore to a different root. A second copy on the same disk helps rollback but offers no disk-failure protection.

### C. Session history already breaks the proposed key (§§3.3, 4.2)

Read-only inventory of this workspace confirmed 25 assets, 28 versions, 17 Parquet files, 17 area files and 11 DCLX archives. I found ten current and four legacy logs. **Two legacy logs start with a user entry and lack a session ID header.** [The existing opener](../../main.js#L134) falls back to the filename.

There are **40 asset events and 39 distinct (session file, asset ID, version, action) combinations**. The proposed primary key can reject or collapse a repeated event. The observed actions are created, shown, used, updated and reused. The [existing usage summary](../../session-log.js#L132) intentionally deduplicates versions. That is a different query from preserving event history.

- Preserve every event with `session_asset_events(session_id, seq, asset_id, number, action, occurred_at)`, primary key (session_id, seq). Index (asset_id, number, session_id). Derive distinct usage for the UI. Keep unresolved legacy references in a typed exceptions table with original locator and reason.
- Keep a unique relative legacy file mapping. Assign a repeatable internal ID for headerless sessions and support existing filename-based open calls. Preserve legacy visibility separately so archived sessions do not suddenly crowd the current menu.
- Maintain `session_progress(session_id, indexed_byte_offset, last_seq, next_attachment_no)`. Give new batches stable request IDs and events stable sequence numbers. Serialize writes per session and enforce ownership across windows. Replaying a request returns the prior acknowledgement.
- Write attachments exclusively, append complete log records with recoverable IDs, flush durably, then commit the SQL summary, usage and offset together. Acknowledge only after commit. Replay complete unindexed records on recovery. Preserve damaged tail bytes separately and report them. A missing attachment must be visible. Never overwrite an existing numbered file on continuation.
- Retain [held entries and lazy file creation](../../session-log.js#L28), compressed buffers, same-second filenames, malformed-line behaviour, size limits and [recorder ordering](../../session-recorder.js). Test stop, close, continuation, streaming tool calls and simultaneous sessions. Batch fragments and drain writes before backend shutdown. Surface persistence failures in the UI.
- Specify create, open, continue, hold, append, list, read, attachment preview and flush contracts. The proposed POST alone cannot replace [all current IPC handlers](../../main.js#L129). If asset creation must guarantee a session receipt, save a pending delivery row with the version and consume it idempotently. Otherwise explicitly define usage as recorded log events only.

### D. SQL cannot roll back a filesystem rename (§4.3)

A crash between rename and commit leaves an ambiguous folder. Scanning every folder on startup to find orphans conflicts with the scalability goal. Moving a valid new version directly to trash can also turn a retry into a duplicate.

Use a small `storage_operations(operation_id, action, asset_id, number, source_path, target_path, expected_digest, state)` journal and per-file digests. Reserve a unique operation and version in a short commit. Stage, validate and flush files outside SQL. Under the exclusive writer, recheck the expected current version and publish without overwriting. Commit files, version rows, current pointer and completed receipt together. Apply the same protocol to trash and restore.

At startup inspect pending operations through an index. Resume a verified stage, finish a verified rename, acknowledge a committed operation or quarantine mismatched output. Never reconstruct asset identity from arbitrary folders. Keep full scans for explicit repair. Test crashes on both sides of each commit and rename, duplicate requests, low disk space and concurrent saves against one origin.

## 3. Complete the relational model before freezing migration 0001

The current sample mostly exercises searches and web pages. A successful round trip of those files cannot prove coverage of all eight origin types.

| Gap in §4 | Change and test |
| --- | --- |
| Search key is serialized JSON | [tools.py](../../backend/tools.py#L425) serializes the original query. Parse its provider-specific inputs into typed columns and ordered children. Compute a versioned canonical lookup digest for identical requests. Preserve the actual executed query separately. Verify legacy cache hits, ordering and non-ASCII inputs. |
| Search details missing | [Other candidate kinds](../../backend/tools.py#L893) and [year explanations](../../backend/tools.py#L1192) occur outside the inventory. Add ordered candidate rows and year-column annotations with their explanatory text. Fixture both. |
| Recipe lineage incomplete | Preserve [from_version](../../backend/tools.py#L971), [input title at derivation](../../backend/tools.py#L1024), ordinal, SQL and extracted table number. Cover app, chat, copied, edited, extracted and derived assets. Support historical inputs that are no longer available. |
| Identity and deletion | Keep unique eight-character prefixes across live and trashed assets. Separate highest allocated number from current live number. Recompute summary title and current pointer on deletion. Use a partial unique index for non-null live origin keys. Prompt on restore collisions. |
| Document sources constrained to one per version | Give sources their own IDs. Use acquisitions linking source, version, original digest, requested and final locator and retrieval time. Distinguish DCLX digest from embedded input digest. Handle absent originals, changed redirects, duplicate sources and reconversion without fabricating historical metadata. |
| Conflicting version keys | Keep (asset_id, number) as the common unique public key. If adopting the library plan's integer version_id, introduce it once and use it consistently for internal references. Declare composite foreign keys or reference the surrogate everywhere. Index child keys. |
| Wire contract changes | Map SQL table/document to existing structured/unstructured at the API boundary. Keep optional versus absent values, version references, column order and URL semantics. Normalize UTC precision for sorting because [asset timestamps](../../backend/assets.py#L39) currently have seconds. Compare instants separately from exact original strings. |
| JSON geometry decision | §7 intentionally keeps compressed shapes as payloads. Given the earlier SQL-only request, I recommend typed area records with WKB geometry, bounds, identifiers and labels. If retaining compressed geometry, explicitly document the exception and move searchable area attributes to SQL. Compare actual polygon holes, bounds and marker output after conversion. |
| Configuration and cache | State clearly whether YAML remains authoritative for settings and which cache payloads are disposable. Preserve existing key permissions. Use the SQLite backup API for the place cache or rebuild it. Never copy a live SQLite main file in isolation. |

Verify STRICT support in the runtime and execute migrations in numbered transactions with checksums. Fail on changed applied scripts or unsupported newer schemas. Set foreign keys and busy handling per connection. Keep a single serialized write path off the async request loop. One Python process can still issue competing writes from several threads. Reject a second independent writer for the same home.

## 4. Pagination needs a whole application contract

[Library panel](../../library-panel.js#L108) calculates totals and replaces every card. [Opening a reference](../../library-panel.js#L274) searches only the locally known versions. After pagination, a chat link to document 51 can silently fail on page one. Resolve by reference through an indexed endpoint independently of list state.

1. Return summaries, next cursor, has-more and an optional aggregate total. Default 50, cap 100. Page assets, library, sessions, version histories, reverse session links and model discovery. Fetch detail by ID. Add/delete responses return changed IDs and references. Remove full refreshes through [main.js](../../main.js#L153) and [backend/main.py](../../backend/main.py#L199).
2. Match sort and index exactly, for example (kind, state, updated DESC, asset_id DESC). Use a strict tuple comparison and fetch one extra row. Bind cursor to sort and filters. Include session ID as the session-list tiebreaker.
3. Mutable updated times can move an unseen row ahead of a cursor. For this release include a per-list revision in cursors. On mismatch, preserve the current screen, offer refresh and restore the anchor. Do not silently mix generations. Before continuous imports, adopt versioned summaries or another stable snapshot if refreshes interrupt browsing.
4. Bound rendered cards and cached pages, cancel stale requests, batch related queries and avoid per-row IPC. Test deep links, equal timestamps, inserts, deletes, scrolling back, empty states and changes during loading. Compare concatenated logical results against the old API, since paginated response shapes intentionally differ.
5. Benchmark 1,000 and 100,000 assets, 300,000 versions and active writes. Report warm p95 backend and visible-page latency separately, cold start, memory after 200 pages, query plans and query counts. Initial targets are under 100 ms backend and 200 ms visible per warm page. Measure on a named machine before treating these as achieved.

## 5. Source relocation checklist

- Keep the two session JS files under main during the mechanical move. The proposed tree omits them before their replacement exists. Preserve the existing legacy data root through an explicit adapter in this commit.
- Separate application resource paths from data paths. [main.js](../../main.js#L13) derives the page, session folder and backend working directory from its old location. Fix the viewer's [vendor root](../../viewer-protocol.js#L9), preload, [Cesium stylesheet](../../index.html#L12), [dynamic Cesium and app loading](../../boot.js#L55), worker resources, panel paths and viewer config copy. Check fresh and cached [viewer setup](../../scripts/fetch-doclang-viewer.sh#L9). Both shell scripts currently ascend one directory.
- Give [the Python project](../../backend/pyproject.toml) an explicit build backend, package discovery and packaged SQL migration resources. Update subpackage imports, lockfile, CI audit, setup, CLI examples and the backend launcher. Recreate the environment at the new location. Launch from a different directory using an absolute project path. Verify imports and packaged migrations outside the checkout.
- Resolve home once in launch configuration. Python owns subpaths. Explicitly define legacy environment-variable precedence and reject conflicting destinations. Give every test process a fresh isolated home before it starts. Run CI with a sentinel outside it to detect accidental writes.
- Smoke-test clean install, relaunch, globe imagery and workers, offline viewer, chat, cancellation, restore, table editing and map rendering. Compare actual discovered test names before and after the move. Generate schema and API references from introspection and compare exact names, types, keys, indexes, HTTP methods and IPC channels. Handwrite the rationale and recovery instructions.

## 6. Recommended execution order

| Step | Deliverable | Exit gate |
| --- | --- | --- |
| 0 | Add ignore rules and capture a private read-only baseline before moves. Build synthetic fixtures for missing origins, legacy logs, partial trash, credentials and failure cases. | Verify protected paths, reproducible inventory and isolated tests. |
| 1 | Relocate code with legacy storage intact. | Clean setup, CI and GUI smoke checks pass in both launch contexts. |
| 2 | Implement root resolution, process exclusion, schema, operations journal and paged repositories against temporary homes. | No live path changes. Exercise rollback, constraints, concurrent updates and reference resolution. |
| 3 | Build the offline migrator and parity exporter before changing the default reader. | Run twice on copies. Interrupt each phase. Verify checksums for copied files, semantic equivalence for transformed data, database integrity and foreign keys. |
| 4 | Introduce backend session persistence behind the existing recorder adapter. | Replay fixtures and recover from log/SQL failure windows. Verify 40 events and 39 distinct combinations for this snapshot, plus both headerless logs. |
| 5 | Integrate paginated API, IPC, panels and tools as one compatible change. | Open off-page references, verify totals and meet measured performance budgets. |
| 6 | Rehearse cutover and restore on copies, then schedule the live migration separately. | Reopen old sessions, verify every origin, compare table results, document text and geometry, restore to a second root. No unapproved live migration. |
| 7 | Publish the architecture, data, database, API, commands, tools, services, session, setup and recovery docs. | Documentation checks pass and a fresh checkout can follow the recovery instructions. |

Document each step as it lands. Re-estimate the proposed 9–13 days after the session recovery prototype and first migration rehearsal. Those two tasks carry the most uncertainty. Use observed counts as evidence for this snapshot only. Derive production expectations from each source inventory.

**Release criterion.** A user can interrupt migration, reopen the correct library, resume an old conversation, follow a reference outside the first page, save another version, trash and restore it, then recover the same history on a different root. Demonstrate that sequence before building the import scheduler.
