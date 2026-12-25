# Ontology design review by Astra

24 December 2026 · [Alternatives](2026-12-24-ontology-links.md) · [Original plan](2026-12-24-ontology.md) · [Revised plan](2026-12-24-ontology-v2.md)

**Recommendation** — Proceed with an entity catalogue and evidence-backed scientific statements. Settle the identity, evidence and transaction contracts before filling it. Once a source or a measurement condition has been discarded, knowledge compilation cannot reliably reconstruct it.

## Decisions following the review

- A UUID uniquely identifies an entity. Several entities can share a name. Each has one preferred name and can expose additional names through `to_synonyms`.
- Separate facts from the evidence that supports them. Treat each proposed fact as a claim so conflicting reports can coexist.
- JSONL need not be authoritative. The revised design uses SQLite for durable transactions and DuckDB for analysis.

The other changes below are design recommendations. Keep the shared catalogue, typed SQL views, versioned sources, raw units, direct attributed writes and user-controlled merges. Defer automatic text mining. The selected design combines the hub from option C with document occurrences from D. The original options remain useful as a decision record.

## Findings in the workspace

| Check | Result and consequence |
| --- | --- |
| First fill (§7.4) | Across 16 current structured assets, seven yield 51 distinct subject QIDs. Eight library items supply eight QIDs, five shared. The union is **54**, down from the predicted 59. |
| Counting links | Five shared entities connect four structured assets to pages in **11** distinct asset–page pairs (4 + 4 + 1 + 1 + 1). The alternatives' seven links have no clear counting unit. Count repeated rows and historical versions separately. |
| Junggar citation (§2) | The saved v1 XML has 21 direct text children. `/doclang/text[57]` cannot resolve and the example area was absent. Use the verified synonyms in `/doclang/text[1]`. |
| Document search | [Plain text and passages](../../backend/documents.py#L301) flatten structure and cut windows around matches. A single window can span several elements. Preserve offsets and paths before flattening. |
| Version lifecycle | [Asset storage](../../backend/assets.py#L207) allows trashing individual versions. Historical citations need an availability flag and a restore path. [Web acquisition](../../backend/tools.py#L1296) already records redirect information. |
| Query execution | Reuse the [restricted DuckDB query path](../../backend/tables.py#L182) and expose committed views with explicit version bindings. |

These are local observations. Freeze small fixtures for continuous tests. Reproduce the inventory by selecting the latest available version per asset, taking distinct validated subject IDs per table and page IDs from archived Wikipedia metadata, then counting the union, intersection and distinct asset–page pairs.

## Where the original design can lose information

### 1. Identity and location

A unique name constraint makes Georgia the country and Georgia the US state compete for one record. Case folding and accent removal improve search but cannot decide identity. Require unique accepted external mappings by namespace and identifier. Treat ambiguous matches as candidates, including synonyms and abbreviations. Respect case-sensitive abbreviations.

A key such as Q1156656 correctly groups both Junggar rows. It cannot identify which one supports the classification “depression”. A well identifier has the same problem when measurements vary by depth. Keep membership and precise evidence locations separately. Record the immutable version, physical row and column or XML element and cell. Allow compound keys. Sorting a table must leave citations unchanged.

### 2. Claims and evidence

Original §6.1 promises multiple sources but §4.1 allows one source per row. Three documents reporting the same observation should give one claim with three evidence links. Withdrawing one link must preserve the others. Distinct estimates of a basin's area may reflect different boundaries or dates. Keep each estimate, its conditions and its source. Mark disputes explicitly and preserve superseded claims.

A model may withdraw its own contribution without gaining control of another contributor's work. Separate acquisition method, actor and source. An exact identity match says little about an unrelated scientific measurement. Avoid assigning numerical certainty based on who entered a value.

### 3. Scientific observations

Promote statement IDs to atomic records. At 1,100 m a well may have TOC 2.4 wt% and porosity 12% at 85 °C. Both values share conditions and evidence. A failed write must never leave the values detached from depth. A retry with a fresh UUID must find the same observation.

Preserve original property wording alongside resolved property IDs. Distinguish exact values, bounds, intervals, approximations and uncertainty in charts. Preserve observation time, publication time and acquisition time independently. Geological intervals may be named periods. Unit conversion and property vocabulary consolidation can wait.

### 4. Versions, corrections and derived data

A URL may redirect to a new subject. Re-evaluate the page identity and distinguish current links from historical associations. A manual rejection must survive an unchanged rule rerun. Keep the reason, source and rule version. Preserve lineage when an ontology query produces an asset, or the next ingestion may count a copy as independent corroboration.

### 5. Persistence and concurrency

An append lock alone lets two windows both observe a missing QID and create separate UUIDs. Monthly rotation, partial lines and heterogeneous snapshots add recovery work. Use a single SQLite transaction for resolution, validation, writes and audit events. Enforce uniqueness in the database. Test crash recovery, idempotent retries and concurrent discovery. Keep a durable queue and reconcile missed saves after restarts.

### 6. Model behaviour and research use

A valid XPath proves that a passage exists. Its text may describe a neighbouring basin. Require a verified quotation and an actual source record, show the context, and distinguish extraction, calculation and inference. Bind chat evidence to a user message. Paginate large results and expose ingestion progress.

Bring forward a small entity relation table for questions such as “Which fields lie in this basin?” Keep typed views for common predicates. Later spatial calculations should cite the geometry versions and operation. Defer automatic inference and graph infrastructure.

## Delivery and review criteria

Deliver navigation before general model writes. Budget roughly **19–34 engineering days** for the expanded scope, with uncertainty around viewer integration and recovery. The [v2 milestones](2026-12-24-ontology-v2.md#13-steps) give the breakdown. The original 11–17 days looks optimistic for this scope.

Use the [acceptance tests](2026-12-24-ontology-v2.md#12-acceptance-tests) to judge readiness. The decisive demonstration is a user tracing a value to an exact source, seeing disagreement, withdrawing one contribution and recovering the same state after restart.

