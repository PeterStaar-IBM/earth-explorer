# Earth Explorer — use native DocLang for document reading and editing

31 December 2026 · Implementation plan · Baseline [c30b053](https://github.com/PeterStaar-IBM/earth-explorer/commit/c30b0531bd3eafbe4304c099707fad14982dbcc4)

**Prerequisite.** Begin implementation once the [DocLang implementation plan](2026-12-31-doclang-pr-189.md) has been completed in [DocLang PR #189](https://github.com/doclang-project/doclang/pull/189). Use the final tested wheel and its public API. The names below follow the proposed interface so the responsibilities are clear. Record the actual signatures, commit and wheel versions at integration time.

**Goal.** Retire the handwritten DocLang XML editor, ZIP reconstruction and duplicate format traversal. A user should be able to accept one or hundreds of proposed changes in one new version, open the result in the viewer, follow the same evidence, undo selected changes and reconvert the embedded original. Keep the existing chat tools, review flow, version history, result shapes and library files usable.

**Simplification.** The byte-level editor helpers in `archive_editor.py` (lines 93–168) and the `Walk` class in `document_index.py` (lines 327–540) account for about 290 lines before counting ZIP copying, source discovery and the duplicate XML parse. These are the clearest candidates for removal. The net change depends on the mapping and compatibility code still required.

**Approach.** Migrate one boundary at a time. Start with existing archives and the existing Python index as an independent check. Switch indexing after the editor is proven. Use the native index as the source of document structure, with a small application view for stable handles, numbering and evidence.

[Review findings](#1-baseline-and-success-criteria) · [Dependencies](#2-pin-a-compatible-stack) · [Archive access](#3-use-one-bounded-reader-for-archive-parts) · [Editing](#4-replace-the-xml-and-zip-editor) · [Index](#5-build-the-application-index-from-doclang) · [Rollout](#8-implementation-order-and-release-checks) · [Follow-up and open questions](#9-follow-up-and-open-questions)

## 1. Baseline and success criteria

The initial review compared the checked-in backend with a prebuilt Python 3.13 native wheel corresponding to [b517b05](https://github.com/doclang-project/doclang/commit/b517b05434b01045c214ebb74d5620a58e068fdd). These observations describe the earlier build. Repeat the checks on the completed PR. Do not copy private documents or identifiers into test fixtures.

| Observation from the read-only review | Integration requirement |
| --- | --- |
| 123 local DCLX versions, all declaring 0.11. Of 122 with an eligible heading, a native edit and inverse restored the original XML bytes in zero cases. Four had unexpected content changes confirmed by Docling. | A level change cannot introduce spaces, change unrelated text or shift evidence. Check exact bytes separately from semantic equivalence. |
| 116 archives used OPC source relationships. None used the native fixed path. Five sampled originals became undiscoverable by `original_in()` after a native save added four CSV parts. | Find originals by relationship, preserve their digest and MIME type and reconvert an edited version. Test input with annotations even if the local sample lacks them. |
| All 5,871 picture elements lacked an explicit structural `class`. | A classifier changes the label only. Preserve absence of `class` as well as existing chart data. |
| One archive carried all 25 descriptions. Docling agreed with the index there. The local data contained no multi-fragment table mapped to one table item. | Use synthetic coverage for continuations, nested pictures, cell metadata, unsupported documents and partially readable images before removing workarounds. |
| 105 archives exceeded 1,000 XML elements. The largest had more than 86,000. | Request the complete semantic index and detect limits. Never assume a bounded node list is exhaustive. |

### Initial measurements

Approximate local medians of three runs. XML timings include parse, mutation and serialization from in-memory markup. Archive timings compare writing to memory without the application's final verification. The early native writer used uncompressed entries and changed package contents. Treat these numbers as a guide to where time goes. Re-measure equivalent outputs before claiming a release improvement.

| Workload | Existing Python | Early PR wheel |
| --- | ---: | ---: |
| 82 heading edits, 245 KB XML | 6.53 ms | 1.06 ms |
| 101 heading edits, 535 KB XML | 16.40 ms | 2.46 ms |
| 533 heading edits, 2.17 MB XML | 95.04 ms | 52.87 ms |
| 316 heading edits, 3.31 MB XML | 135.13 ms | 50.62 ms |
| Full archive write, 5.4 MB | 140 ms | 50 ms |
| Full archive write, 17.5 MB | 503 ms | 154 ms |
| Full archive write, 38.5 MB | 1,040 ms | 361 ms |

For the 38.5 MB file, another index build was about 325 ms, the pair of Docling deserializations about 427 ms, `testzip()` about 86 ms and one file hash about 15 ms. The XML editing row overlaps the archive timing. The full workflow also includes validation, reload, publication and storage. Benchmark the complete workflow independently of model latency.

### Responsibilities

| Component | Responsibility after migration |
| --- | --- |
| DocLang | Bounded archive access, source relationships, document reading, semantic indexing, paths, table geometry, property edits, preservation, sidecars and validation |
| Docling and Docling Core | Source conversion, full reader compatibility, Markdown rendering and item bindings where the viewer or chat relies on them |
| Earth Explorer | Immutable versions, conflict checks, job receipts, review decisions, Undo, analysis policy, evidence, application numbering and presentation |

## 2. Pin a compatible stack

1. Add DocLang as a direct dependency in [pyproject.toml](../../src/backend/pyproject.toml) and regenerate [uv.lock](../../src/backend/uv.lock). The baseline locks DocLang 0.11.0, Docling Core 2.110.0 at `95d1f09` and Docling Slim 2.159.2 at `d840c65`. The [pinned Core revision](https://github.com/docling-project/docling-core/blob/95d1f094d769d2e4aa70d78d30650355a6575a3b/pyproject.toml#L55) restricts DocLang to `>=0.11.0,<0.12`. Choose a Core build that permits the completed PR and retains the source map and heading-note fixes. Preserve the existing flat-structure Docling changes until equivalent releases pass the fixtures.
2. Prefer an immutable released version or a pinned integration build. Verify resolution for the base, PDF, VLM and documents groups. If a temporary override is needed for an isolated compatibility run, keep it out of the shipping lockfile. Verify the installed native extension and matching runtime on target systems. Keep imports lazy so the backend starts without loading the converter or its models.
3. Replace the package-version inference in [document_index.supported()](../../src/backend/earth_explorer/document_index.py#L254-L261) with tested document versions. Preserve existing 0.9–0.11 inputs and explicitly qualify 0.12 through the reader, conversion, index and viewer. Keep handling of missing, old, unsupported and malformed declarations explicit. Existing leniency for patch-suffixed declarations needs a compatibility test. Never silently rewrite the source declaration.
4. Keep a single integration boundary for the new calls. Start with a small `doclang_io.py` in `src/backend/earth_explorer/` for opening, limits, package access, path conversion and error translation. Keep application mapping in `document_index.py` and mutation in `archive_editor.py`. Avoid wrapping each SDK method. Preserve `Unreadable`, `PlaceNotFound`, `NotEdited`, `ConversionError` and `DocumentError` with bounded, useful messages.

**Gate.** A clean locked setup, backend startup, one conversion with media and original, an explicit document-version check and one native archive reopen pass. Record the exact versions and platform used for later comparisons.

## 3. Use one bounded reader for archive parts

### 3.1 Open and inspect

Replace duplicate ZIP access in [converter.py](../../src/backend/earth_explorer/converter.py#L83-L128), [document_index.py](../../src/backend/earth_explorer/document_index.py#L272-L316), [documents.py](../../src/backend/earth_explorer/documents.py#L495-L513) and [describe_pictures.py](../../src/backend/earth_explorer/describe_pictures.py#L187-L205). Use the completed file-backed DocLang reader. A metadata query should not expand page images, embedded PDFs or the entire archive.

- Translate the current limits deliberately. Conversion allows 20,000 members and 2,000,000,000 expanded bytes. Markup is bounded at 128 MiB, picture members at 100,000,000 bytes, thumbnail input at 50,000,000 bytes and viewer transfer at 200,000,000 bytes. Preserve separate limits for compressed input, expansion ratio, nested XML, pixels and actual streamed bytes. Test around each boundary. Avoid silently inheriting smaller SDK defaults or unbounded reads.
- Keep exact member identity checks, duplicate detection, DTD rejection and external-resource restrictions. Accept legitimate encoded internal references through the SDK resolver. A URL or missing member never authorizes a fetch. Keep malformed-but-readable legacy input separate from validated new output.
- Hold a read-only handle for a bounded operation or worker, and close it promptly. Use independent handles for concurrent work unless the SDK explicitly permits sharing. Cache compact immutable results by verified version, digest and index revision. Never cache a mutable editor or hold an archive open across model waits. Bound memory and close evicted resources.

### 3.2 Originals, reconversion and page sources

Use `source_info()` and the bounded source stream for `original_in()` and `extract_original()`. Remove the list of filenames and directory prefixes that purports to identify the original. Read the relationship target even if it reuses an existing media part. Compute the actual digest and size while streaming. Extract into an application-created folder and choose a safe local basename using validated name and format information. Handle absent names, multiple suffixes, extensionless parts, duplicate names, unsafe descriptor names and zero-length sources.

[Reconversion](../../src/backend/earth_explorer/library_add.py#L1386-L1424) still verifies the acquisition digest from the original conversion. A DCLX originally imported as a DCLX remains ineligible for reconversion of its inner source. Preserve the import path in `convert_file()` that copies an existing DCLX unchanged. Exercise local conversion, web ingestion, Docling Serve wrapping and a subsequent edit followed by reconversion. For `source_headings()`, use the source relationship and effective media type to find the HTML before applying the existing HTML-specific extraction.

### 3.3 Pictures and pages

- Share one picture inspection helper across [describe_pictures.py](../../src/backend/earth_explorer/describe_pictures.py#L116-L147), [classify_pictures.py](../../src/backend/earth_explorer/classify_pictures.py#L57-L90) and [evidence.py](../../src/backend/earth_explorer/evidence.py#L61-L72). Compute digest and dimensions once per distinct member in a verified scan. Preserve per-picture numbers and reasons for skipped images. Keep classification deduplication by payload digest, including copies at different paths.
- Pass compact inspection facts to the finish step or retrieve them by verified revision. Avoid rescanning the same images just to reproduce notes. Preserve restart behaviour when an in-memory cache is empty. Decode and resize only for inference or display. Retain PIL decompression protections, transparent-image handling, dimensions and pixel coordinates.
- Continue verifying the archive and image when reopening evidence. A cache entry is never proof that a file on disk is unchanged. Keep the original compressed image bytes as the basis for the evidence digest.
- Use page-member metadata for [thumbnails and viewer preparation](../../src/backend/earth_explorer/documents.py#L706-L738). Retain the lowest available image for thumbnails and the count of present images for viewer mode. The markup page count can be different. Transfer the exact stored archive to the viewer.

**Gate.** Cover missing or broken images, repeats, a picture in a cell, an image-free archive, sparse pages, external URIs, a chart, arbitrary source names and an unrelated attachment. Compare with the best simple implementation. On a 255 MB archive, inspecting 100 pictures took 257 ms with repeated opens and 7.9 ms with a shared Python ZIP handle. Opening the early native reader and inspecting the same images took 241 ms. Require identical digests and dimensions and measure memory as well as time.

## 4. Replace the XML and ZIP editor

Keep the public [`archive_editor.edit(source, target, index, edits)`](../../src/backend/earth_explorer/archive_editor.py#L171-L214) entry point. Keep [`document_edits.publish()`](../../src/backend/earth_explorer/document_edits.py#L100-L149) responsible for choosing the current parent and resolving conflicts. Each attempt gets its own freshly opened document and a fresh staged destination.

### 4.1 Translate a verified edit batch

| Existing operation | Native operation | Application rules |
| --- | --- | --- |
| `heading` | `HeadingLevel` / `set_heading_level` | Use the Nth eligible running-text heading's actual path. Keep the title mapping and reject invalid types, including booleans. |
| `picture` | `Description` / `set_description` | Use the picture's actual number and path. Preserve captions, image, label, chart class and data. |
| `table` | `Description` / `set_description` | Edit the first physical fragment of the logical table. Cover `index`. Never target chart `tabular` as an independent table. |
| `class` | `Label` / `set_label` | Keep the stored job field and database kind `class`. Only change the picture label, including removal. Keep the image classifier vocabulary in the application. |

Resolve the application path from the trusted index. Convert `/d:doclang/d:picture[3]` to `/doclang[1]/picture[3]` only at the SDK boundary. Test mixed sibling names, nesting and round trips. Never construct an XPath from a display number or model output. Reject stale or ambiguous bindings. Distinguish the application-facing empty label from the raw absence or explicit `undefined` needed to undo it.

Keep whitespace-insensitive proposal comparisons, the 4,000-character description limit, XML character restrictions and class-name checks. The repair model currently proposes levels up to 8, while the editor permits 9. Keep these as separate named policies so Undo can restore an existing level 9. Preserve the no-new-jumps check on partial acceptance. Decide field-heading eligibility explicitly in §5.

Validate the current value for each property and collect the accepted subset before mutation. Deduplicate by `(physical path, property)`. A picture description and label may share a target. Duplicate requests for the same property remain invalid. Apply once and save once. Check native status returns as well as exceptions.

```python
# Integration sketch. prepare_batch resolves paths and policy before mutation.
document = open_for_edit(source, limits)
batch = prepare_batch(index, edits)
report = document.apply_edits(batch)
check_review_state(document, report)
document.write_updated(target)
verify_staged_version(source, target, index, batch, report)
```

After parity, remove `Node`, `nodes_at`, `spaces_before`, `change_of`, `changed_markup`, XML tag and attribute regexes, head-order constants and the manual ZIP loop. Retarget tests that currently mock `changed_markup` to inject an incorrect native change or corrupt staged result. Avoid optimizing the retired byte-splicing algorithm.

### 4.2 Keep the publication guarantees

- Preserve file SHA-256 verification, conversion ancestry, prior-job ownership, `fill_missing`, overwrite and review modes. Keep [whole_tree()](../../src/backend/earth_explorer/document_edits.py#L151-L174), job receipts, pending decisions and per-property before/after records. Preserve the existing distinction between unchanged, kept, refused and written results.
- Prepare and verify outside the catalogue write transaction. Recheck the parent, job operation ID and eligibility under the existing publication controls. On a race discard the stage and retry against the current version. Re-resolve paths and values. Never publish into the old parent or apply an edit across a reconversion.
- For a clean inverse use the upstream exact inverse when the expected revision matches. Determine whether the immutable parent can supply the original property spelling without new persistent data. If an inverse must survive restart and cannot be reconstructed, add a small forward migration keyed by version, kind and item number for that property and its provenance. Preserve [existing change rows](../../src/backend/earth_explorer/store/migrations/0026_picture_classes.sql) and their legacy Undo behaviour.
- Selective Undo, or Undo after another edit, must preserve unrelated accepted changes. Re-resolve the current property and check ownership. Never replay whole-document byte offsets across revisions or replace the entire version with an old archive. Cover absent level, explicit level 1, empty and self-closing elements, `undefined` labels and multiple edits to one picture.
- Preserve the distinction between evidence in an old immutable version and findings in a new one. Keep staging, atomic publication, recovery and abandoned-stage cleanup in [assets.py](../../src/backend/earth_explorer/assets.py#L631-L674). No publication on a failed batch or failed verification.

### 4.3 Verify staged changes and treat sidecars explicitly

Retain the independent checks in [`archive_editor.check()`](../../src/backend/earth_explorer/archive_editor.py#L236-L275) for the first rollout. Treat the native change report as evidence of intent. Reopen the staged file to check what was actually written.

1. Verify archive integrity, member identity, order, sizes and CRCs against the original, allowing only declared changes. Initially keep the full ZIP check. Check the source digest, effective type, relationships, compression and absence of new parts. Test byte equality of untouched payloads and XML outside the approved changes. Include an inline word joined to the preceding text with no space.
2. Compare the resulting application index with `expected_elements()` extended to apply all properties on a path. Recompute section ancestry after level changes. Compare text, cells, pages, markers, unread counts, item mappings, version and all unedited metadata. Compare normalized descriptions only where product policy explicitly permits normalization.
3. Retain an independent Docling comparison. [`read_by_docling()`](../../src/backend/earth_explorer/archive_editor.py#L278-L301) strips several mutable fields before comparing documents. Compare the full extracted property maps too, with only the approved values replaced. Check the DocLang title at level 1 and the +1 conversion from Docling section levels. Require `DoclingDocument.load_from_doclang_archive()` to continue working if it worked before. An existing broken image must not hide new damage or prevent a safe edit of another picture.
4. Replace the digit-stripping `problem()` comparison with structured issues by rule, severity, part, stable path and relevant parameters. Compare multiplicities. Block new errors, worsened issues, failed checks and unverified output. Preserve existing policy for known, unrelated input damage. Adjust `src/scripts/check-headings.py`, `check-descriptions.py` and `check-classes.py` to use the same verdict.
5. Inspect affected TOC links, labels, levels, CSV targets and offsets. Preserve unaffected parts verbatim. For a generated TOC with known options, allow a deliberate refresh and verify the resulting member and links. Keep manually curated order. If consistency cannot be established, stop publication with a specific reason. Never clear all review flags just to save, add an unsolicited TOC, or guess the text convention of imported spans.

Once fault-injection tests prove the checks still catch each failure, reuse a single Docling deserialization per markup for the source map and neutral comparison. Measure the separate media-aware reopen. Retain independent checks wherever a shared implementation could mask a regression.

## 5. Build the application index from DocLang

### 5.1 Adapt the native snapshot

Replace [`document_index.build()`](../../src/backend/earth_explorer/document_index.py#L283-L316) with a complete `doc.document_index()` request. Remove the extra `minidom` parse, the private Docling `_apply_whitespace_rules` import and the [`Walk` traversal](../../src/backend/earth_explorer/document_index.py#L327-L540) once the two implementations have been compared. Keep the existing `DocumentIndex`, `Element`, `Cell` and `Span` interfaces as the application view. Avoid keeping two entire trees alive.

| Native facts | Application view and tests |
| --- | --- |
| Source order, physical paths, reading, containment, layers, page breaks and virtual records | Preserve element order and `eN`, `by_path`, `body()`, `inside`, `section`, `page`, `last_page`, markers and unread coverage. Include nested lists, a page break inside text, captions, furniture, fields and unsupported text. |
| Heading depth and ancestry | Preserve `headings()` order, default levels and body-only navigation. Keep the raw tag to distinguish field headings. Check how a non-body heading affects subsequent ancestry. |
| Picture source, label, host properties and table fragments | Map image references to actual members. Preserve missing assets, first-fragment targeting and first applicable description. Exclude chart data from standalone numbering. |
| Table anchors, covered positions, header roles and fragment coordinates | Replace handwritten OTSL span counting. Convert zero-based coordinates once to one-based logical `e40:r3c2`. Preserve physical cell paths, merged-cell anchor selection and `headers()` ordering. Check irregular tables and repeated headers against Docling. |
| Paths and origin runs | Use the path adapter from §4.1. Preserve existing virtual list selectors based on the `ldiv` path. Keep zero-based half-open Unicode code-point offsets into the exact application text. Check accents, combining marks, emoji, line breaks, punctuation and decimal separators. |

Keep `DocLangSourceMap` as a bridge to Docling's actual item references, `by_item`, table row offsets and Markdown marks. A native path cannot predict `#/pictures/7` in a particular reader. Compare all available bindings for a threaded table before using the combined grid. Retain the existing fallback for unbound nested items only when the numbering is unambiguous. Refuse a write when the viewer and source bindings disagree. Include a synthetic multi-page table because the sample did not exercise that case.

Build the body heading list and dictionaries of pictures and table fragments by number once. Reuse these in edit resolution, `table()`, covered-cell and header lookup. In isolated lookup measurements, resolving 533 headings fell from 33.6 to 0.07 ms and 892 pictures from 36.2 to 0.12 ms using precomputed lookups. Include construction and memory in the full benchmark.

### 5.2 Resolve two semantic differences explicitly

- [`Walk.description()`](../../src/backend/earth_explorer/document_index.py#L410-L414) takes the first direct `description` anywhere under its host. After an `fcel` delimiter, a description can belong to the cell. With only that note present, `fill_missing` must still offer a table description. Insert it in the host head and preserve the cell note on edit and Undo. Test both descriptions together and a picture in that cell.
- `field_heading` currently enters the heading collection, while the Docling check recognizes only titles and section headers. Preserve its identity and position for existing handles. Exclude field-local headings from automatic document-wide repair unless the intended mapping is proven. Keep a separate list of eligible paths mapped to existing numbers. Check the resulting hierarchy before publishing a subset. Record any change to analysis behaviour under the operation's revision.

### 5.3 Protect stored evidence and pending jobs

Keep `at()`, `find_quote()`, `read()`, `section_of()`, span grouping, ambiguity handling and evidence digests under application control. Preserve reading across elements and distinct treatment of non-body text. Confirm the same selection and excerpt when reopening a saved text quote, merged cell or picture region.

[Evidence rows](../../src/backend/earth_explorer/store/migrations/0018_analysis_evidence.sql) store a file digest, index revision and selectors. [`open_evidence()`](../../src/backend/earth_explorer/evidence.py#L100-L149) and [`operation_of()`](../../src/backend/earth_explorer/analysis_jobs.py#L163-L168) currently reject revision mismatches. A version bump alone would strand earlier data.

1. Run both builders on identical immutable bytes in tests. Diff ordered records, fields, paths, excerpts, digests, operation inputs and viewer targets. Review every difference and encode intentional fixes in fixtures.
2. Keep `REVISION = 1` only if its observable contract is preserved. For changes, introduce a new revision and route existing selectors through a tested revision-1 reader or compatibility projection. Keep old evidence and files immutable. Test an upgraded database before switching defaults.
3. Handle operation revisions separately. Resume compatible jobs with their original interpretation. Where a unit or approval no longer means the same thing, require fresh planning and review before any write. Preserve access to completed results and receipts.
4. Keep [`analysis_jobs.index_of()`](../../src/backend/earth_explorer/analysis_jobs.py#L427-L435) and evidence reopening tied to the actual file SHA-256. Recheck the file even on a cache hit. Invalidate derived indexes, marks and lookups for changed versions.

## 6. Migrate readers, analysis jobs and generated documents

### Library, contents and viewer

- Coordinate [`Library.document()`, `marked()` and `index()`](../../src/backend/earth_explorer/documents.py#L264-L309). Keep Docling's Markdown output and item-to-text marks. Obtain metadata and structural facts from the native snapshot. Load only the views requested and preserve readable text when full indexing fails. Do not expose a partial index as complete.
- Replace the [raw `<description` byte scan](../../src/backend/earth_explorer/documents.py#L370-L388) and the table workaround with head-aware property queries. Preserve `{(kind, number): text}`, the first applicable value, the empty result and the existing text formatting. Benchmark the common case of no descriptions before forcing an entire index build on first read.
- Keep [`contents.py`](../../src/backend/earth_explorer/contents.py) as the product's live navigation view. Project the body heading tree to one-based numbers, `eN` places, title, page, level and parent. Reuse native ancestry when the filter matches. Retain 300-character labels, pages of 200 headings, the separate 60-entry outline and [`Library.section()`](../../src/backend/earth_explorer/documents.py#L331-L349) with its text fallback. Recompute after edit and Undo. Do not rewrite a printed table of contents.
- An optional `annotations/toc.dclg` can be curated, reordered or incomplete. It cannot replace full heading discovery, element handles or evidence. Keep TOC export separate, with explicit generation options and replacement approval if exposed later.
- Check the viewer pinned by [fetch-doclang-viewer.sh](../../src/scripts/fetch-doclang-viewer.sh) against both existing archives and the chosen new output version. Verify [library-panel.js](../../src/frontend/renderer/panels/library-panel.js) opens the expected Nth picture or table, correct page, cell and cited text. Include a nested picture, repeated label and continued table. Change the viewer pin only if compatibility requires it.

### Analysis workflows

| Callers in `src/backend/earth_explorer/` | Required behaviour |
| --- | --- |
| `repair_headings.py`, `document_edits.py` | Use eligible heading paths, retain title and numbering constraints, detect new level jumps and preserve review, partial acceptance and Undo. |
| `describe_tables.py`, `describe_pictures.py`, `classify_pictures.py` | Reuse native facts, surrounding text and member inspections. Keep the existing prompts, model decisions, deduplication, skip reasons, review rules and change ownership. |
| `document_windows.py`, `extract_rows.py`, `gather_metrics.py` | Preserve window boundaries, token budgets, header context, cell coordinates, unit selection, row provenance and the meaning of a missing value. |
| `classify_documents.py`, `extract_metadata.py`, `document_metadata.py` | Keep evidence selection, metadata policy, scope and confidence in the application. Test ambiguous quotes and superseded versions. |
| `analysis_jobs.py`, `analysis_results.py`, `analysis_outputs.py`, `summarize.py` | Preserve frozen version sets, result reuse, citations, sentence provenance, restart and retry. Verify identical model inputs with recorded responses, including failures and partial coverage. |

### New documents

Migrate [collection descriptions](../../src/backend/earth_explorer/collection_store.py#L72-L89) first, then [synthesis reports](../../src/backend/earth_explorer/summarize.py#L649-L676). Use `DoclangDocument.empty(version=...)`, `DoclangNode.element()`, text setters and `append_child()` with an explicit supported version, title at DocLang level 1, section headings at level 2, paragraphs and lists. Keep generation in one small helper if it eliminates duplicate construction. Validate the new DCLX, reopen with Docling and the viewer, and compare text counts, list markers, model attribution, source groups and `places_of()` sentence mappings. Keep the current builders until the new path is simpler and meets these checks. General file conversion, OCR and layout inference remain with Docling.

## 7. Tests and performance

Use synthetic, redistributable DCLX fixtures with known XML, member manifests, source bytes, expected readings and evidence rows. Add narrow adapter and index tests. Extend existing suites where they already exercise the user workflow. Run the old and new code against the same input in tests during each phase. Never publish two versions for comparison.

| Area | Coverage to add or extend |
| --- | --- |
| [Backend](../../tests/backend) `test_converter`, `test_docling_serve`, `test_library_add`, `test_library_more`, `test_thumbnails`, `test_pictures` | Import, web and server conversion, arbitrary and shared sources, extraction bounds, sparse images, thumbnail and viewer modes, edit then reconvert |
| `test_headings`, `test_descriptions`, `test_classify` | Mixed content, missing level, virtual cell note, label-only edit on a chart, same-host batch, absent versus empty, selective Undo after restart, byte-exact clean inverse |
| `test_evidence`, `test_analysis_jobs`, `test_runner`, `test_classify_extract`, `test_extract_metadata` | Revision-1 database, Unicode spans, grid coverage, stale SHA, cached file replaced on disk, cancellation, review conflict, crash before publication, retry and replay |
| `test_docs`, `test_collections`, `test_synthesis` | Text marks and sections, native generation, list counts, saved citations and evidence reopened from a new process |
| [Library panel](../../tests/frontend/library-panel.test.js), [analysis results](../../tests/frontend/analysis-results.test.js), [documents integration](../../tests/integration/documents.test.js) | Open a real staged result, follow a numbered item, accept or undo an edit, refresh navigation and reopen prior evidence |

Include deliberate failures after native mutation, short write, changed unrelated word, changed unrelated metadata, invalid relationship, corrupt member, dangling TOC link and a concurrent new parent. Assert no partial publication, lost receipt, changed ancestor or stale visible result. Verify cleanup on restart.

After updating the lock and installing the intended wheel, run from the repository root in a clean test environment.

```sh
npm run setup
(cd src/backend && EARTH_EXPLORER_HOME="" uv run --no-sync python -B -m unittest discover -s ../../tests/backend)
npm test
```

Run the standalone heading, description, classification, extraction and synthesis checks against a disposable test library. Exercise PDF, VLM and remote-service configurations separately where available. Record any skipped group and its reason.

### Benchmarks

- Compare the locked baseline, simple Python lookup and shared-ZIP improvements, and the final native path. Use the same hardware, inputs, compression policy, verification, storage and outputs. Separate model work using fixed responses. Record package versions, process startup, cache state and repetition counts.
- Include short reports, 86,000+ nodes, long flat sibling lists, large grids, a 255 MB media archive, absent descriptions, many repeated pictures and an embedded original. Test 1, 100 and 1,000 changes, mixed properties, no-op batches and Undo.
- Measure cold and warm open, digest, markup read, native index and application projection, Docling mapping, selection, batch edit, copy, validation, reader reopen, publication and total elapsed time. Record median and p95 over sufficient repeated runs, peak resident memory, bytes inflated and written, output size, archive opens and parser calls.
- Require the same approved semantic change, successful independent reread, preserved evidence and unchanged unrelated parts before comparing speed. Confirm one resolve pass, one save per attempt, bounded memory and no repeated full scans per item. Report slowdowns as well as gains. Investigate material regressions before rollout, especially on simple reads and large untouched media. Measure net lines removed after including new adapters and compatibility code.

## 8. Implementation order and release checks

Each row is a separately reviewable change. All depend on the completed upstream implementation in [PR #189](https://github.com/doclang-project/doclang/pull/189).

| Order | Deliverable | Ready when |
| --- | --- | --- |
| 1 | Pin dependencies and capture golden data | Locked install, reader, converter and viewer pass the version matrix. Baseline comparisons are reproducible |
| 2 | Bounded archive, original and image access | Correct member selection, preserved source digests, successful reconversion, limits and resource-use tests pass |
| 3 | Native edit batch with the existing application index | Reread, sidecars, conflict, crash recovery and inverse checks pass. Remove the old writer |
| 4 | Native index and application projection | Differences are classified and tested. Stored evidence, suspended jobs and old versions remain usable under the revision strategy |
| 5 | Switch library and analysis consumers, then document creation | Chat, viewer, jobs, collection and synthesis round trips pass. Remove duplicate traversal once compatibility permits |
| 6 | Measure and simplify | Publish comparable timings, peak memory, code removed and known trade-offs. Update [setup](../../docs/setup.md), [data](../../docs/data.md) and [development](../../docs/development.md) |

**Rollback.** Keep changes separable. Until the previous reader can reopen newly written output, keep the existing supported output version. Test downgrade paths against a copied catalogue, including any additive migration. On a rejected write stop with the existing user-facing error and preserve the original. Never retry a failed native write with the retired editor. No bulk conversion or rewrite of existing archives is required.

## 9. Follow-up and open questions

Added on 31 December 2026, after a review of this plan against the PR at `f139380` and `40584bb`. Where this section differs from the ones above, it counts.

**Decided.** We continue from PR #189 and don't wait for a DocLang release. The changes that the PR needs first are in the [upstream requests](2026-12-31-doclang-pr-189-earth-explorer-requests.md). Implementation here starts when its required changes are done.

**Decided.** There are no wheels to download for now. `npm run setup` compiles DocLang from a pinned commit. This was tested on macOS with Apple Silicon. For step 1:

- In `pyproject.toml`, add `doclang>=0.12,<0.13` to the dependencies, and to `[tool.uv.sources]` `doclang = { git = "https://github.com/doclang-project/doclang", rev = "<commit>" }`. Use the full commit, not the branch. Then lock `doclang` and `docling-core` again.
- In `setup.sh`, check for a C++ compiler before `uv sync`, and say what to install: on a Mac `xcode-select --install`.
- When the backend starts, check that `doclang._native` is there. The `doclang 0.12.0` on PyPI does not have it.
- Add the compiler to [setup](../../docs/setup.md) and the README, and check that the CI job stays within its 10 minutes.
- Return to a released version as soon as there is one with wheels.

### What the review found

- The existing backend tests pass with the native wheel. All 123 library files open, and all 116 originals are found. The zero exact restores in §1 no longer apply: edit and undo in one session restored the exact bytes in every file.
- The docling-core branch now asks for `doclang>=0.12,<0.13`, so the restriction in §2 is gone. It still writes DocLang 0.11, which suits the rollback rule in §8.
- Docling's own parse stays, for the item numbers. It is about half to 70% of the time of an index build. Expect less code from §5, and only a modest gain in speed.
- The native `undo()` does not work on a reopened file, so §4.2 can't use it for Undo in the app.
- The native heading list includes headings inside pictures. Used as it is, it would shift the numbers of stored `heading:N` changes in 8 library files.
- For cell text use `item_text()`. `Cell.text` puts a newline between blocks.

### Questions

Each has a recommendation, which holds unless you decide otherwise.

| # | Question | Recommendation | Needed before |
| --- | --- | --- | --- |
| 1 | Which systems must work now? Each needs a compiler and LibXml2, and only macOS was tested | macOS on Apple Silicon with Python 3.13 first. Others when somebody needs them | Step 1 |
| 2 | Must Undo restore the exact bytes, or is the same meaning enough? Today a missing level comes back as `level="1"` | The same meaning. Drop the possible migration in §4.2 and the byte-exact requirement for Undo in §7 | Step 3 |
| 3 | Must one batch mix descriptions, classes and levels? No job proposes more than one kind | No. Leave out the mixed batches of §4.1 and §7 | Step 3 |
| 4 | Do we still accept versions such as `0.11.0`? The native index refuses them, and no library file has one | No. Refuse them with a clear message | Step 4 |
| 5 | Do we switch to the native index (step 4)? It risks 9,075 stored evidence rows for less code and a modest gain | Decide after step 3, with new measurements. Switch only if `REVISION = 1` can stay | Step 4 |
| 6 | Do we move document creation to DocLang (§6, New documents)? | Not now. The present builders are short and work | Step 5 |
| 7 | May we depend on three open pull requests: DocLang #189, docling-core #1184 and docling #6042? | Yes, each pinned to a commit in the lockfile. Replace each with its release when there is one | Step 1 |
