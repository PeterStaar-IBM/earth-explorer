# Library imports, SQL catalogue and background jobs

Execution plan by Astra · 25 December 2026 · [Version 3 proposal](2026-12-25-library-add.md) · [Ontology v2](2026-12-24-ontology-v2.md) · [Earlier assets plan](2026-12-17-assets.md)

**Decision.** SQLite is authoritative for the catalogue of both documents and structured assets. All lists are paginated from the first implementation. A researcher should be able to browse page 200, open an earlier report and return to the same position while thousands of new documents are being imported.

This proposal replaces the earlier recommendation of a rebuildable metadata index. Losing the database now loses metadata, provenance and jobs. Back up the database together with its immutable content files. The execution steps in §10 specify when to switch over.

## 1. Storage boundary and invariants

- Keep one local `assets/catalogue.sqlite` for assets, source records, typed metadata, collections, jobs, publication records, session associations and pending notifications. No live `asset.json`, `assets.json`, `areas.json.gz`, JSON manifests, serialized dictionaries, JSON columns or generic metadata blobs. Add typed tables through migrations for new kinds. Existing HTTP and IPC messages may still use JSON in transit.
- Keep immutable DCLX archives and Parquet datasets at versioned paths. A JSON document intentionally imported as source material may remain inside its DCLX. Existing session transcripts are outside the catalogue migration. Index their asset references in SQL so list requests never scan logs. Ontology claims remain in the ontology database. Use the shared scheduler here for ingestion.
- SQLite owns identity, visibility, current versions, history and relationships. DuckDB reads approved Parquet versions for analytics. A directory scan is a migration or repair tool only. Never infer a new asset from an unexplained folder during startup.
- Use full UUIDs internally. Preserve the existing eight-character asset references such as `11111111_v1` with a unique prefix index including trashed assets. Use increasing integer job numbers in commands. The current Python 3.13 environment lacks standard-library UUIDv7 and its timestamp prefixes would be ambiguous anyway.
- One active catalogue writer coordinates short transactions. Enable WAL, foreign keys on every connection, bounded busy retries and durable commits. Readers use separate short snapshots. No network, hashing, Docling work or directory walking inside a write transaction.

## 2. Relational contract

### 2.1 Core schema and first page query

The following executable SQLite excerpt fixes the key relationships and query order. Apply it in a migration alongside the companion tables below. All times are UTC integer milliseconds, byte counts are integers and hashes are lowercase SHA-256 hex. Use strict tables. Foreign keys never cascade away historical evidence.

```sql
PRAGMA foreign_keys = ON;
CREATE TABLE assets (
  asset_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN ('structured','unstructured')),
  origin_type TEXT NOT NULL, created_ms INTEGER NOT NULL,
  high_water INTEGER NOT NULL DEFAULT 0 CHECK(high_water >= 0),
  licence TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE UNIQUE INDEX asset_prefix ON assets(substr(asset_id,1,8));
CREATE TABLE versions (
  version_id INTEGER PRIMARY KEY,
  asset_id TEXT NOT NULL REFERENCES assets,
  number INTEGER NOT NULL CHECK(number > 0),
  operation_id TEXT NOT NULL UNIQUE,
  revision_kind TEXT NOT NULL CHECK(revision_kind IN
    ('initial','content_changed','reconversion','import','edit','derived')),
  parent_version_id INTEGER REFERENCES versions,
  title TEXT NOT NULL, created_ms INTEGER NOT NULL,
  relative_path TEXT NOT NULL UNIQUE, bytes INTEGER NOT NULL CHECK(bytes >= 0),
  artifact_sha256 TEXT NOT NULL,
  availability TEXT NOT NULL CHECK(availability IN ('live','trash','missing','quarantine')),
  UNIQUE(asset_id,number), UNIQUE(asset_id,version_id)
) STRICT;
CREATE TABLE catalogue_entries (
  entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id TEXT NOT NULL REFERENCES assets, version_id INTEGER NOT NULL,
  kind TEXT NOT NULL, title TEXT NOT NULL, format TEXT NOT NULL,
  origin_type TEXT NOT NULL, updated_ms INTEGER NOT NULL,
  valid_from INTEGER NOT NULL, valid_until INTEGER,
  CHECK(valid_until IS NULL OR valid_until > valid_from),
  FOREIGN KEY(asset_id,version_id) REFERENCES versions(asset_id,version_id)
) STRICT;
CREATE UNIQUE INDEX current_entry ON catalogue_entries(asset_id)
  WHERE valid_until IS NULL;
CREATE INDEX browse ON catalogue_entries(kind,updated_ms DESC,entry_id DESC,valid_from,valid_until);
CREATE INDEX browse_format ON catalogue_entries(kind,format,updated_ms DESC,entry_id DESC);
CREATE TABLE contents (
  sha256 TEXT PRIMARY KEY CHECK(length(sha256)=64), bytes INTEGER NOT NULL CHECK(bytes>=0)
) STRICT;
CREATE TABLE sources (
  source_id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('file','web','archive')),
  canonical_locator TEXT NOT NULL, UNIQUE(kind,canonical_locator)
) STRICT;
CREATE TABLE acquisitions (
  acquisition_id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources,
  sha256 TEXT NOT NULL REFERENCES contents, version_id INTEGER NOT NULL REFERENCES versions,
  retrieved_ms INTEGER NOT NULL, modified_ms INTEGER, final_url TEXT, licence TEXT,
  operation_id TEXT NOT NULL UNIQUE
) STRICT;
CREATE INDEX by_source ON acquisitions(source_id,retrieved_ms DESC,acquisition_id DESC);
CREATE INDEX by_content ON acquisitions(sha256,version_id);
CREATE INDEX by_version ON acquisitions(version_id,source_id);
```

Catalogue entries are small, versioned list summaries maintained in the same commit as the underlying change. Allocate a monotonically increasing catalogue sequence per commit. Close the prior entry and open its replacement at that sequence. Trash of the last live version closes the entry. Enforce consistency with the version and asset on write and check it in repair tests. Retain closed summaries for the cursor lifetime. Expire old cursors explicitly. History remains in versions and events.

```sql
SELECT entry_id,asset_id,version_id,title,format,updated_ms
FROM catalogue_entries
WHERE kind = :kind AND valid_from <= :snapshot
  AND (valid_until IS NULL OR valid_until > :snapshot)
  AND (updated_ms,entry_id) < (:last_ms,:last_id)
ORDER BY updated_ms DESC,entry_id DESC
LIMIT :take;
```

Omit the tuple predicate for the first page. Bind `:take` to page size plus one. Return the last **displayed** tuple as the next cursor. Use the reverse comparison and order for Previous, then reverse the resulting page. Revalidate availability on open even when the list is pinned to an earlier snapshot.

### 2.2 Companion tables

These signatures specify the minimum columns. Use INTEGER for row IDs, version IDs, job numbers, sequences, counts, ordinals, times and checked boolean flags, TEXT for UUIDs, labels, enums, identifiers and hashes, REAL for measurements, BLOB only for standard WKB geometry. Each leading ID identifies one row unless a compound key is specified. Reference parent IDs with foreign keys. Index reverse lookups. Keep unknown fields nullable and distinguish zero from unavailable.

| Area | Tables and column headers |
| --- | --- |
| Catalogue | `schema_migrations(number, applied_ms, checksum)`, `catalogue_changes(seq, committed_ms)`, `asset_events(event_id, asset_id, version_id, action, actor, occurred_ms, reason)` |
| Documents | `documents(version_id, format, pages, texts, tables_count, original_available, original_kind, original_sha256, reconvertible)`, `source_bindings(source_id, asset_id, from_seq, until_seq)` with one active binding per source |
| Conversion | `profiles(profile_id, config_hash, engine, engine_version, core_version, pipeline, ocr_engine, table_mode, image_scale, page_images, endpoint_id)`, `profile_languages(profile_id, ordinal, language)`, `profile_models(profile_id, model_name, revision)`, `conversions(version_id, profile_id, input_sha256, status, expected_pages, processed_pages, elapsed_ms)`, `diagnostics(version_id, ordinal, page_no, severity, code, message)` |
| Tables | `datasets(version_id, row_count, what, provider, found, search_query, search_key_hash, recipe_kind, sql_text, extracted_table_no)`, `dataset_columns(version_id, ordinal, name, physical_type, kind, role, filled)`, `column_options(version_id, column_ordinal, ordinal, label)`, `dataset_inputs(version_id, ordinal, input_asset_id, input_version_no, input_title)`, `search_kinds(version_id, wikidata_id, label, description)` |
| Maps | `areas(version_id, ordinal, kind, display_name, lat, lon, south, north, west, east, osm_type, osm_id, wikidata_id, is_country, category, feature_type, importance, geometry_wkb)`, `area_counts(version_id, ordinal, name, found)`, `circles(version_id, lat, lon, radius_km, label)`. Use WGS84 longitude/latitude for geometry and preserve shape topology. |
| Collections | `collections(collection_id, title, created_ms)`, `memberships(collection_id, asset_id, source_id, relative_path, import_item_id, pinned_version_id, from_seq, until_seq)`. A null pin follows the live version. Index collection plus path and asset plus collection. |
| Sessions | `session_refs(session_id, version_id, action, event_key, occurred_ms)`, `session_offsets(session_id, file_identity, byte_offset, modified_ms)`. Unique event key and indexes in both directions. |
| Scheduling | `jobs(job_no, kind, state, title, session_id, created_ms, approved_ms, ended_ms, manifest_revision, approved_revision, expires_ms, hidden_ms)`, `job_items(item_id, job_no, ordinal, state, operation_id, attempts, owner, generation, lease_until_ms, retry_at_ms, error_code, reason)`, `attempts(item_id, generation, started_ms, ended_ms, worker, remote_task_id, remote_expires_ms, outcome, error_code, diagnostic)` |
| Import plans | `import_options(job_no, flat, dry_run, force_reconvert, via, collection_id)`, `format_filters(job_no, format, mode)`, `import_roots(root_id, job_no, locator, kind)`, `import_items(item_id, root_id, resolved_locator, relative_path, bytes, modified_ms, sha256, format, selected, route, profile_id, endpoint_id, expected_asset_id, expected_version_id, staging_path, result_version_id)` |
| Execution | `job_counts(job_no, state, total)`, `endpoints(endpoint_id, normalized_url, approval_ms, credential_ref)`, `publication_intents(operation_id, item_id, generation, asset_id, number, staging_path, target_path, artifact_sha256, state)`, `outbox(event_id, event_type, version_id, job_no, session_id, created_ms)`, `deliveries(event_id, consumer, state, attempts, delivered_ms)` |
| Lifecycle | `trash_moves(move_id, version_id, prior_path, trash_path, requested_ms, state, restored_ms)`, `ingestion_items(item_id, version_id, rule_name, rule_version)` |

For ordered children use the parent key plus ordinal, for attempts item plus generation, for counts job plus state and for deliveries event plus consumer. Enforce unique operation IDs, job plus ordinal and ingestion version plus rule and rule version. Index runnable items by state, retry time, job and ordinal, running items by lease expiry, job detail by job, state and ordinal, jobs by kind and descending job number, conversions by input hash and profile. Add explicit migrations for new converter settings or search-specific details before accepting them. Store credentials outside the catalogue. Never use a free-form reason column to reconstruct state.

## 3. Responsive from the first screen

Replace [AssetStore.all/find](../../backend/assets.py#L98), full [library responses](../../backend/main.py#L199) and [withSessions](../../main.js#L153) on every interactive path. The current repeated scans could read roughly 12.5 million metadata files during 5,000 sequential inserts. Do not retain a hidden full-list fallback.

1. Provide `GET /api/library`, `/api/assets`, `/api/jobs`, job items, asset versions, sessions, collection members, diagnostics and search results with the same bounded envelope. Default 50 rows, maximum 100. Return summaries, next/previous cursors, snapshot, has-more and optional cached counts. No DCLX bytes, large geometry, full histories or per-row session queries. Fetch one detail by ID. Mutations return changed IDs and new sequence only.
2. Use opaque validated cursors bound to kind, filters, sort, snapshot and last tuple. Allowlist sort columns and provide matching indexes. Use keyset pagination for deep lists. Stable version histories use version number and ID. Freeze job item ordering by ordinal while statuses update. For failed-first and state filters, snapshot matching IDs or explicitly refresh when membership changes. Never silently lose rows. Cache only the current page and a bounded number of neighbours.
3. Build indexed title, source filename and format search at cutover. Use FTS5 when available with a tested indexed prefix fallback. Keep search records tied to catalogue entry lifetimes. Filter on source and import date via indexed joins. Use stable order for search pages. Debounce input, cancel stale requests and ignore out-of-order results. Defer document-body search. Give models the same search and cursor contract, replacing the [40-document cap](../../backend/tools.py#L1412).
4. Page the preview, skipped items, folder trees and job failures too. Format checkboxes update a server-side selection and aggregate totals for **all** pages. Never send 50,000 IDs to the renderer. Bulk approval identifies a manifest revision. Maintain counts incrementally with state transitions.
5. Electron requests the first page immediately, renders only visible rows plus a small buffer and prefetches one next page when idle. Restore filters, scroll anchor and cursor on Back. Announce new items in a refresh banner. Load thumbnails, versions, sessions and tables on demand. Poll visible running summaries at most once per second, chat at most every ten seconds. Stop polling hidden or terminal views. Send one completion notification per job.
6. Replace [whole-archive base64 transfer](../../backend/main.py#L213) with a scoped, expiring read-only viewer handle for a validated version. Check viewer support for streaming and ranges first. Keep the existing size guard until peak memory is measured. For oversized or unsupported archives provide paged text, outline and table access without sending the archive to the renderer. Evict caches on trash, restore and replacement.

**Proposed release budgets.** On a documented reference laptop test 100,000 assets, 300,000 versions and a running 50,000-item job. Target warm p95 backend list latency below 100 ms and visible next page below 200 ms, cold first usable screen below 1 s after backend readiness, no import-induced renderer task over 50 ms, bounded memory after 200 page changes. Report idle and loaded numbers, cold and warm runs, worst-case filters and deep pages. Inspect query plans for full scans and temporary sorts. Test tied timestamps, rapid filter changes and concurrent imports. Treat these as targets until measured.

## 4. Identity, collections and source history

| Situation | Required behaviour |
| --- | --- |
| Same source, same bytes | Reuse the current version and log the acquisition after approval. Refresh means check again. Only explicit reconversion forces a fresh conversion. |
| Different source, identical bytes | Record the new source, licence, acquisition and collection path. Reuse an approved compatible result. Never infer independent scientific corroboration from a copy. |
| Single bound source changes | Propose a new content revision. If title, type or resolved identity suggests unrelated replacement, offer a new item in the overview. |
| Shared copies diverge | Default to branching the changed source into a new asset, retaining prior bindings. Offer an explicit revision choice. Never move the other sources silently. |
| Same content, different profile | Reuse only a compatible approved conversion or show reconversion. Record parent version, profile and input hash. |
| Source missing, original embedded | `/library reconvert <uuid> [--version N] [--via app\|service]` verifies and uses the archived original. Show an actionable reason when unavailable. |
| Existing DCLX, DCLG or Docling JSON | Preserve the imported artifact. Check DCLX before copying and distinguish an embedded precursor from the archive itself. Package DCLG or JSON as DCLX with the supplied original. Never claim an unavailable precursor PDF. |

Canonicalize local paths with platform-aware rules. Retain the requested URL as source identity and final URL per acquisition. Preserve meaningful query parameters in identity, redact secrets from display and logs. Do not equate different addresses merely because of redirects. Record membership for every approved discovery, including duplicate content, with root and relative path. One asset may be in many collections. A folder import offers a named collection, a flat import remains possible. Preserve the job association even without a collection.

## 5. Preview, approval and privacy

Support `/library add <sources…> [--only pdf,docx] [--skip image] [--flat] [--via app|service] [--again] [--dry-run]`, `/library jobs`, `/jobs [number]`, `/jobs stop|resume|retry <number>`, reconvert and delete. Preserve bare `/library` and aliases. Parse quoted paths, home-relative paths, local file URIs and public HTTP(S) addresses. Refuse unknown options, schemes, nonlocal file authorities and invalid filters. Apply inclusion then exclusion. Give filenames beginning with a dash an end-of-options marker.

- Return a job number immediately, within the [25-second ordinary request timeout](../../backend-process.js#L7). Scan off the event loop, with progress, cancellation and per-item errors. Skip hidden directories, dependency trees, incomplete downloads, Office lock files, internal storage, nonregular files and recursive symlinks. Show resolved targets of explicit file links. Recheck paths and file handles in the backend. Stop visibly at 50,000 files. Default local limit 500 MB. Bound total scanned bytes, staged bytes and remaining free space.
- Reuse public-address and redirect checks per hop, enforce them on the actual connection and stream bounded downloads to private staging. Four downloads maximum. Limit HTML to 15 MB, other downloads to 200 MB, enforce decoded limits and wall deadlines. Web service settings affect network sources only. Check MIME, final name, disposition, signatures and bounded container probes together. Conflicts require review. Fetch one document only. Preserve original HTML before cleaning.
- Explain before network scanning that even dry-run may download content. Dry-run has no Start, permanent imported files or asset mutations. Remove temporary working copies on cancellation, dry-run completion and expiry under a documented temporary-data policy. Preserve published assets and user originals. Protect active leases and resumable output from cleanup. Reconcile abandoned staging by operation ID.
- Every user route including a single URL, multi-address form, file picker and drop goes through the same preview. Show counts, exclusions, full paged details, local versus external destination, collection, revisions, warnings, model downloads, estimated duration, original and generated bytes, peak staging space and available space. Label sample-based estimates and unknowns. Offer Start and Cancel. Expire unapproved manifests after 24 hours.
- Freeze source digest, size, modification time, canonical location, selected format, target version, converter profile, endpoint and selection at approval. Increment revision on edits. Reject stale Start. Stage local input while hashing immediately before conversion. Changed bytes, target, destination or settings require review. Never silently fall back to another service. Retry unchanged approved work only.
- Restrict external transfer to the named approved endpoint. Require explicit first approval per remote destination, authenticated encrypted transport outside loopback and separate permission for model-initiated external PDF conversion. Never forward credentials across destinations. Use per-service secrets and sanitize errors, URLs and logs. A local user file is never selectable by a model.
- Add IPC for native file and folder selection, dropped file paths, browser links and Show in folder for an existing approved source. Validate sender and source IDs. Show format, conversion quality, collection, copyable ID and source. Keep preview interactions keyboard accessible.

## 6. Job lifecycle, publication and recovery

**States.** Scanning can fail, cancel, finish dry-run or await approval. Approved work queues, runs and ends completed, completed with errors, failed or stopped. No eligible items yields a summary without Start. All failed means failed. Interrupted scans restart from checkpoints with duplicate detection. Interrupted approved work resumes after reconciliation. Items move from pending through running, converted and publishing to completed or partial. Separate skipped, retry-wait, needs-review, stopped and failed. Keep attempts immutable after completion. Retry selects failed items, Resume selects stopped items. Revalidate the manifest for both.

1. Register each kind with a planner, typed item table, executor, recovery function and limits. Enforce Start in the scheduler. Group pending ontology versions only until approval. Later arrivals join the next manifest. Knowledge compilation has its own preview of exact changes.
2. Claim work and renew leases transactionally. Start with one local converter and up to four remote tasks across the app. Schedule fairly between jobs. Use ten-minute renewable leases, generation increments on reclaim and shorter heartbeat intervals. A worker owns no publication credentials. On shutdown stop admitting work, checkpoint and reap children. Restart expired work after checking remote tasks and publication receipts.
3. Produce an immutable staged artifact. Persist attempt diagnostics and remote task ID immediately on acceptance. Poll existing tasks after restart. If acceptance is uncertain, surface that state before a potentially billable resubmission. Use bounded backoff for transient failures and fail permanent errors promptly. Stop prevents new claims, terminates the local process tree and requests remote cancellation where available. Explain when remote processing may continue. Reject late output.
4. Under the exclusive writer, verify ownership, generation, approval, expected target and cancellation. Reserve a never-reused version number and persist a publication intent with a stable item operation ID. Make staging durable. Rename on the same filesystem to a unique destination without overwriting existing files. Serialize lease changes, trash and publication across this short boundary. Once publication starts, Stop waits for its result.
5. In one SQLite transaction record version, source, conversion, membership, summary change, terminal item status and outbox events. Enforce the unique operation key. Mark intent committed. On restart finish a valid staged or already renamed intent once, acknowledge a committed operation, quarantine inconsistent output or resume earlier work. Repeating conversion must never create two visible versions for one operation.
6. Handle low disk space by pausing outstanding work with a reason. Resume after checking space and ownership. Reap only verified temporary files. Rebuild any stale counts from typed item rows. Crash-test each boundary, including the interval after rename and before SQL commit.

## 7. Converter implementation

- Define common capability, readiness, estimate, convert, cancel and validate operations. Use the pinned Docling format registry and bounded content checks for XML, JSON, ZIP containers, extensionless files and misleading extensions. No converter is needed for verified archives. Honour explicit routes or explain incompatibility. Prefer local office/web and optional local PDF/image models. Legacy Office requires LibreOffice locally. Offer verified service capabilities for unavailable formats including XBRL and media. Distinguish unsupported, unknown, missing weights, unavailable OCR, offline and ready. Do not equate health with format support.
- Measure slim office, OpenDocument, Markdown, HTML, email, iWork, LaTeX and XML extras, cold startup and install size. Test each advertised format before enabling it. Extend `npm run setup -- --pdf` with an optional locked dependency group and platform-specific OCR. Verify the setup can retain existing optional groups. Show weight download size, offline readiness and progress. Record actual OCR language, engine and model revisions. Test page image scale 1.5 and table structure on representative scans.
- Use a supervised subprocess with approved staged input and private output, minimal environment, no inherited application tokens, no unrelated file or network access where platform controls permit. Separate model downloads from conversion. Limit decompressed archive sizes, entries, images, pages, total runtime and process-tree memory even during inspection. Starting worker budgets are ten minutes for PDFs, two for other documents and 6 GB memory. Monitor actual use on macOS. Report limits, reap child programs and fail repeated crashes on the same input.
- Add an inline switch and one default-off Serve endpoint in [services.py](../../backend/services.py#L151). Save explicit deviations from each default, test enable across restart and keep the web-search key separate. Use the asynchronous Docling client or bounded thread isolation for synchronous operations. Exercise health, upload, polling, results, timeout, expiry and key redaction against a fake service and a compatible real installation. Upload approved bytes only. Record server and local serializer versions, marking unavailable values unknown.
- Both routes package the original, document XML, available pages and pictures. Verify archive bounds, required parts, readable structure, referenced resources and embedded source hash before publication. Test full schema and round-trip validation separately. The installed client accepts partial success. Preserve warnings, unknown counts, page diagnostics and partial status visibly in the UI, model output and ingestion. Unreadable output is failed or quarantined. Never infer absence of a fact from an incomplete extraction.
- Keep [the existing script workflow](../../README.md#L270) functional until extraction tools read DCLX or an explicit compatibility export exists. Do not emit a second metadata file during normal import.

## 8. Deletion, sessions, models and ontology

**Trash.** `/library delete <uuid…> [--version N]` and the UI resolve unique prefixes, reject tables and ambiguous targets in the backend, list affected versions, sessions, collections, active jobs and byte counts, then require confirmation. Freeze the target set and recheck under the writer. Refuse concurrent publication conflicts. Journal moves and restoration with the same recovery protocol. Store tombstones and verify digests on restore. Select the latest surviving title and version without reducing the high-water mark. Preserve model references, collection links and session history. Report each outcome for multi-delete. Offer restore when a known trashed source is added again. Never modify the user's source file.

**Sessions.** Publish durable events for created, reused, updated, trashed and restored versions. Associate the initiating session even if its window closed. Index existing and newly observed usage from [session logs](../../session-log.js#L132) incrementally with offsets and stable event keys. Use an idempotent session-log consumer with replay detection and a per-session writer. Preserve SQL references if a transcript is missing. Invalidate document caches on lifecycle changes.

**Models.** Enable a read-only `list_jobs` tool with paged, sanitized failures and counts. No local import, deletion or control tool. Enforce HTML/PDF-only `read_webpage` on cache hits and downloads, one public resource, no crawling. Apply 50 MB and 100-page PDF caps, deadline, cancellation, progress and an import hint when unavailable. Track the last successful retrieval separately from conversion date. After one day or explicit refresh, recheck content and reuse identical bytes. Interactive calls use the same resource limits and publication contract. Return to the user for external permission when needed.

**Ontology.** Deliver the committed version ID through the outbox. Resolve acquisition, input digest, version, revision kind, source roots and conversion status from typed joins. Consumers deduplicate by event ID. Group ingestion for approval and reconcile missed deliveries by version and rule. Repeated OCR of one source preserves one scientific lineage, with distinct immutable XML locators. Flag partial coverage. Trash marks evidence unavailable and restoration rechecks it. Keep ontology facts independent of job-history retention.

## 9. Migration and recovery of the existing workspace

1. Inventory [current storage](../../backend/assets.py#L70) read-only, including trash, version gaps, references, origins, recipes, missing files and previous interrupted saves. Record a typed migration ledger keyed by legacy location, digest, state and error. Detect collisions and unsupported metadata before writing. Capture baseline UI results, sessions, row counts, map shapes and representative queries.
2. Take a verified, read-only rollback backup outside the live catalogue. Exclude old writers for final migration. Build a shadow SQLite database in resumable batches. Keep the existing app read-only during cutover. Allocate existing IDs unchanged and reserve historical version numbers.
3. Translate each legacy field explicitly. Parse serialized search keys into provider, parameters and a stable lookup digest. Migrate column options, recipes, input links, counts, circles, bounding boxes, geometry and Wikidata search details. Decode old compressed area files once. Add typed migrations for any unhandled fields before proceeding. No catch-all JSON fallback. Preserve unavailable inputs using historical identifiers.
4. Hash actual artifacts separately from embedded originals. Record unknown legacy converter versions and missing precursors honestly. Populate summaries, collections where known, search indexes and session references. Check referential and database integrity, source and artifact hashes, query parity, map round trips, version resolution, trashed references, edited tables and derived recipes. Re-running migration must create zero duplicates.
5. Under exclusive startup control activate the verified catalogue by atomic rename after closing connections and checkpointing its WAL. Use a schema-version gate to prevent mixing legacy writers with the new store. Move legacy metadata into the protected rollback backup outside the live tree after verification. Remove legacy JSON read/write paths from normal operation. Never open an empty catalogue over unexplained existing assets.
6. Rehearse restoring a consistent SQLite backup plus matching immutable files, including trash and pending intents. Use the SQLite backup interface and pin referenced files during capture. Verify recovery before retiring the legacy workflow. Before new writes, rollback can restore the old snapshot. After new writes, preserve the current database and files and use forward repair or a tested reverse migration. Never discard newer imports by restoring a stale snapshot.

## 10. Step-by-step delivery plan

Implement against temporary fixtures and shadow copies. Each step has an exit criterion. Estimates are engineering days for planning and include the expanded SQL migration.

| Step | Work in order | Exit criterion | Days |
| --- | --- | --- | --- |
| 1 | Freeze data contracts, approval rules and representative legacy fixtures. Add a scale generator, timing harness and crash injection points. | Record baseline startup, search, map and deep-list behaviour. | 1–2 |
| 2 | Build SQL migrations, writer, readers, indexed cursor queries and bounded API responses in `backend/assets.py` and `backend/main.py`. | Tied timestamps, concurrent updates, previous/next and invalid cursors pass. Inspect query plans. | 2–3 |
| 3 | Connect `backend-process.js`, `main.js`, `preload.js`, library and asset panels to paged fixtures. Replace full session joins and model listings. | Demonstrate a responsive 100,000-item catalogue before implementing imports. | 2–4 |
| 4 | Build the §9 migrator and backups. Port structured search, editing, copy, chart, map, table extraction and existing web document writes to the shared SQL store. | Dry-run a copy twice, compare old/new results, restore backup and verify no live metadata JSON writes. | 3–5 |
| 5 | Implement generic jobs, typed manifest revisions, preview, approval, leases, stop/resume/retry, outbox, publication and trash intents. Add commands, paged Jobs panel and a fake second kind. | No unapproved execution. Concurrent attempts and crash replay produce one visible result. | 3–5 |
| 6 | Deliver one local DOCX end to end through the worker, validation, version publication, session receipt and viewer. Add remaining tested text formats. | Source digest matches embedded bytes and a worker failure leaves the UI usable. | 2–3 |
| 7 | Add recursive scans, filters, duplicate handling, collections, preview estimates and disk controls. Wire native selection and drop. | Mixed folders preserve relative paths. Diverging copies, changed sources and low disk tests pass. | 2–4 |
| 8 | Add address ingestion, single-URL preview, retrieval cache, confirmation, whole-item/version trash, restore and notifications. | Public redirect, size, cancellation, missing session and concurrent delete tests pass. | 2–3 |
| 9 | Add optional local PDF/image setup, quality reporting, bounded viewer transport, reconversion and model PDF limits. | Scanned and text PDFs work offline after setup. Recover original after source removal. | 2–4 |
| 10 | Integrate Serve, capability checks, endpoint-specific approval, remote task recovery, sanitized jobs tool and ingestion events. | Test fake and real service, partial results, offline behaviour, changed destination and interrupted submission. | 2–4 |
| 11 | Run the complete test matrix, benchmark, rehearse cutover and recovery, document storage, privacy, setup, CLI and limits. | Release only after migration parity and performance checks. Record any unmet target explicitly. | 2–3 |

**Estimated total 23–40 engineering days.** Re-estimate after steps 3 and 4 using actual measurements. Keep the production store unchanged during development. The first usable milestone is a paginated, searchable catalogue of existing assets. The next is one reliable local import. Defer distributed workers, automatic folder monitoring, advanced collection editing and full-body search.

## 11. Release tests

Run backend tests, Node tests and manual Electron checks on disposable workspaces. Record versions, timings and resource use. Exercise these cases in addition to the exit criteria.

- **Paging and scale.** No omissions or duplicate IDs across a pinned result while inserting, renaming or trashing. No per-card requests, unbounded payloads, synchronous filesystem enumeration or full-history log reads on navigation. Verify stable memory, cancelled searches, session links and deep filter performance.
- **Migration.** Include structured and unstructured assets, deleted latest versions, missing originals, multiple revisions, mixed geometry, unknown fields and damaged legacy metadata. Block silent data loss. Confirm no catalogue sidecars, JSON job fields or JSON geometry remain in active storage.
- **Identity.** Test two URLs with identical bytes, a renamed directory, two diverging copies, same path replaced with unrelated material, simultaneous duplicate imports, reconversion with changed OCR and independent collection membership.
- **Approval and safety.** Test hidden files, symlinks, unsupported URIs, changed manifests, missing sources, changed server, expired previews, dry-run cleanup, malformed archives, folder cancellation, oversized inputs and sanitized model output. Verify the native dialog, drop and command produce equivalent previews.
- **Resilience.** Kill the worker or backend during scanning, submission, conversion, reservation, rename, SQL commit and session delivery. Resume stale workers after lease transfer. Stop and retry. Check one committed result, no stale publication, intact earlier versions and recoverable diagnostics. Simulate disk exhaustion and a missing catalogue.
- **Research integrity.** Verify partial pages, absent originals, changed redirects, PDF tool caps on cache hits, citation availability after trash and restore, session closure, and one evidence root across repeated conversions. Confirm exports, maps and existing extraction workflows still work.
