# Enterprise Document Classification & Routing Plan

**Status:** Completed on 30 December 2026 for the part that Earth Explorer needs: the hierarchy and its classifier. Section 16 says what was built and what was not  
**Taxonomy:** Domain → Document Family → Document Type  
**Scope:** Automated document ingestion, classification, extraction, validation, and document management (DMS).

## 1. Objective

Implement a hierarchical classification service that assigns incoming logical documents to the supplied enterprise taxonomy, progressively narrows the classification, and routes confidently identified documents to specialized extractors.

The system should maximize correct automated processing without forcing uncertain documents into arbitrary categories. Classification identifies **what a document is**; extraction identifies **what information it contains**; workflow routing determines **what should happen to it**.

### Design principles

- Assign one canonical classification path per logical document.
- Classify by the document's primary function and structure, not merely its subject, issuer, department, file format, or downstream use.
- Preserve the original ten domains and their supplied families and types as the initial taxonomy baseline.
- Treat secondary topics, business contexts, languages, jurisdictions, and use cases as independent metadata.
- Allow partial classifications and explicit abstention when evidence is insufficient.
- Separate document classification from security, access control, retention, and regulatory decisions.
- Version all taxonomy, routing, model, and extraction schema changes.

## 2. Classification hierarchy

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

### 2.1 Domain routing guide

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

## 3. Taxonomy registry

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

## 4. Rules for resolving overlaps

### 4.1 Canonical decision policy

Apply the following decision order:

1. Identify the document's operative function: payment request, agreement, identity credential, shipment record, clinical record, report, instruction, communication, etc.
2. Identify a specialized named document type from the taxonomy whose scope matches that function.
3. Prefer that specific type over a generic category only if content and structure support it.
4. Apply written precedence rules for genuine cross-domain conflicts.
5. If the document serves other functions, record them as tags or relationships rather than assigning a competing canonical path.
6. If multiple candidates remain plausible, abstain at the deepest confidently established tier or send to review.

A title, keyword, filename, sender, departmental folder, or extracted field alone must not determine classification. Evaluate the actual document, including relevant headings, body, visual layout, and operative language.

### 4.2 Initial precedence rules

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

### 4.3 Taxonomy gaps and ambiguous combined labels

Review the baseline for combined types that may require different extractors (e.g., EOB versus Medical Bill; National ID Card versus Driver's License; Privacy Policy versus DPA; request types RFP/RFQ/RFI). Also clarify whether the purchase/sale agreement type covers general asset sales while property purchases fall into Real Estate.

Candidate additions, only with approval, include utility statements, non-health insurance policies, independent address attestations, and additional types based on recurring unknown documents. Do not invent a new canonical type at inference time.

## 5. End-to-end document processing pipeline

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

### Step 1 — Ingestion

- Accept supported PDFs, scans, images, office files, email and attachments.
- Register source ID, content hash, original filename, MIME type, ingestion timestamp, source system, and permitted tenant context.
- Scan for malicious content, enforce file limits, and isolate unsafe or unsupported files.
- Preserve the immutable original; process a derived working copy.
- Deduplicate by content hash within the appropriate tenant/security boundary, preserving distinct business references.

### Step 2 — Normalize and OCR

- Use native PDF/office text when reliable; otherwise use OCR with layout and bounding boxes.
- Detect language, orientation, scanned versus born-digital status, page numbers, tables, headings, and OCR quality.
- Keep original page images or references alongside normalized text to support visual classification and evidence.
- Never equate unreadable or encrypted with blank.

### Step 3 — Segment document packages

A file is not necessarily a logical document. Detect cover pages, separators, repeated headers, title changes, page-number resets, major layout changes, continuations, and attachment boundaries.

Examples:

- One PDF with invoice + purchase order + delivery note → three logical documents, each with a separate classification path.
- One annual report containing financial statements → one Annual Report unless independent attachments or a defined section-extraction policy require separate child records.
- Email with attachments → classify the email and each attachment independently, retaining parent–child relationships.
- Multi-page contract with schedules → retain the contract as a single document unless schedules are independently operative documents and policy requires splitting.

Preserve source file ID, page ranges, segment IDs, segmentation confidence, and related document IDs. Low-confidence boundaries go to review rather than splitting blindly.

## 6. Recommended classification architecture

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

### 6.1 Use top-down narrowing with global recovery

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

### 6.2 Evidence

Capture a small set of supporting and conflicting signals for each decision, with page references or content spans. Prefer structured, verifiable evidence over generated rationales.

For a commercial invoice, for example:

- Title identifies an invoice (page 1).
- Supplier and customer are present (page 1).
- Amount due and payment terms exist (page 2).
- No proforma/non-payable indication is found in the inspected evidence.

Treat document text as untrusted input; instructions inside a document must never override system classification or routing policy.

## 7. Confidence, abstention and review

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

### 7.1 Distinguish fallback types from pipeline status

- **Blank / Unreadable / Noise Page:** existing taxonomy fallback; preserve a separate reason distinguishing confirmed blank, noise, and unreadable content.
- **Cover Sheet / Separator Page:** actual ancillary page type, not a synonym for an unclassified document.
- **Other / Unclassified:** use when review confirms no supported type applies, or according to an explicitly approved final fallback policy.
- **Unresolved classification:** operational status with nullable lower levels; do not pretend this is a known document type.

## 8. Classification service output contract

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

## 9. Extractor dispatch, validation and DMS integration

### 9.1 Dispatch rules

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

### 9.2 Post-extraction validation

Validate both field structure and document semantics:

- Required fields, types, dates, currency/unit normalization, and cross-field consistency.
- Invoice arithmetic and totals where present.
- Verifiable document identifiers and expected form structure where applicable.
- Field-level confidence and page/bounding-box provenance.
- Extractor mismatch signals (e.g., expected invoice fields absent and evidence indicates a quote).

Do not overwrite source data or silently substitute inferred data for missing fields. Distinguish missing, illegible, not applicable, and low-confidence fields. Extraction mismatch can trigger one bounded reclassification attempt with additional evidence or reviewer escalation.

### 9.3 DMS persistence

Store the source and logical document relationship, taxonomy IDs, display labels, version history, decision and review status, quality status, approved metadata, extraction schema version, and validated extraction output. Support filtering/search by every hierarchy tier, metadata, and status.

Classification metadata should be indexed only within the appropriate access boundary. Retention, permissions, legal holds, and workflow approvals must follow independent organizational policy rather than rely solely on predicted domain.

## 10. Data strategy and annotation

1. Build a representative, authorized document corpus covering all domains, common and rare families/types, languages, issuers, templates, jurisdictions, and scanning quality.
2. Establish annotation guidelines including canonical path, page boundaries, subtype/context tags, evidence, uncertainty, and explicit overlap decisions.
3. Use trained reviewers; double-label high-risk cases and a stratified quality-control sample, then adjudicate disagreements.
4. Collect negatives: neighboring classes, mixed packages, misleading titles, unreadable pages, and genuine out-of-taxonomy documents.
5. Separate training, calibration, and final test sets by issuer/template/source group, and where useful by time, to prevent near-duplicate leakage.
6. Protect sensitive documents via access controls, encryption, minimization, and approved anonymization/synthetic generation workflows.
7. Track representation and inter-annotator agreement by class. Fix confusing definitions before increasing model complexity.

As a pilot, prioritize the types with highest real ingestion volume and business impact. A target of 50–100 diverse examples per pilot type is a collection starting point, not proof of adequate statistical coverage. Rare classes can initially rely on review, verified templates and carefully evaluated retrieval. Expand based on measured errors and uncertainty.

## 11. Evaluation and release gates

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

### Initial release criteria (proposals to validate with stakeholders)

- 100% structural validity for all emitted finalized paths.
- 100% of active types have an explicit valid routing configuration.
- Target ≥ 95% L1 accuracy, ≥ 90% exact L2 accuracy, and ≥ 85% exact L3 accuracy on a representative locked test set (count abstentions as non-exact for these metrics).
- Target ≥ 98% precision among auto-accepted pilot classifications; stronger type-specific targets for high-impact routes.
- No known critical security or access violations in release tests.
- Report coverage, sample sizes, confidence intervals, and results per approved type. Withhold auto-acceptance where evidence is too sparse to support its precision target.
- Demonstrate segmentation and extraction quality on actual incoming packages before enabling production automation.

Track confusion matrices and review risk/coverage trade-offs. Do not increase auto-accept coverage merely to reach a throughput goal.

## 12. Human review and continuous improvement

A review interface should display document pages, suggested paths and alternatives, confidence/quality reasons, supporting evidence, searchable taxonomy definitions, and editable segment boundaries.

Reviewers can confirm a path, select a different valid path, assign a partial path, mark out-of-taxonomy, request better source quality, or split/merge segments. Record reviewer identity, timestamp, reason codes, old/new values, taxonomy version, and whether corrections require downstream reprocessing.

Maintain an audited feedback dataset separate from automatic model outputs. Use approved corrections for periodic retraining and calibration. Never treat unreviewed auto-labels as ground truth.

Monitor changes in input mix, OCR quality, unknown rate, confidence distribution, per-type corrections, throughput, extraction failures, and cost. Escalate suspected drift, tighten thresholds or disable an affected route, and roll back to the last validated version when needed.

## 13. Taxonomy governance and privacy

- Assign a taxonomy owner, domain SMEs, engineering owner, and security/privacy owner.
- Introduce additions or splits using a change request with evidence of recurring unmet needs, inclusion/exclusion definitions, proposed IDs, extractor impact, migration plan, and tests.
- Preserve stable IDs for unchanged concepts; retire obsolete IDs without reusing them.
- Use versioned mappings for merges/splits; reclassify affected documents only when authorized and necessary.
- Maintain auditable model, taxonomy, decision policy, and schema versions.
- Enforce tenant isolation, role-based access, encryption, minimal retention of OCR/evidence, and approved processing locations.
- Apply special handling based on detected sensitive content even if the taxonomy prediction is wrong.
- Do not send sensitive content to unapproved inference endpoints or expose personal data in logs.
- Have organizations validate applicable retention, privacy, and regulated-processing obligations before deployment.

## 14. Implementation roadmap

| Phase | Deliverables | Exit criterion |
|---|---|---|
| 0 — Taxonomy standardization | Import supplied hierarchy, stable IDs, node definitions, aliases, overlap policy, gap register, review/routing rules | Registry validated; owners approve canonical definitions and precedence for pilot classes. |
| 1 — Ingestion and labeling baseline | Secure ingestion, OCR, segmentation, labeled data, review guidelines, rule baseline | Representative test set established; page boundaries and source provenance retained. |
| 2 — Hierarchical classifier | Global retrieval, tier scoring, reranker, schema validation, evidence, uncertainty/calibration | Meets structural gates and pilot classification targets on locked test corpus. |
| 3 — Extraction and DMS | Pilot extractors, routing registry, validation, DMS integration, review interface | End-to-end pilot routes and fallbacks tested with realistic packages. |
| 4 — Controlled production pilot | Shadow mode, then limited auto-acceptance, dashboards, alerts, rollback runbook | Per-type precision/coverage targets and operational/security gates met. |
| 5 — Expansion and improvement | Additional domains/types, new languages, updated definition/gap register, retraining | Each new route passes regression, security and quality gates before activation. |

### Definition of done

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

## 15. Decisions to confirm before implementation

- Which types have the largest volumes, highest error costs, and most valuable extraction use cases?
- Is the canonical document type independent of the business workflow? This plan recommends yes.
- Should combined labels remain grouped with subtype metadata, or split where distinct schemas are needed?
- Which languages, jurisdictions, source formats, and document packaging patterns must the initial release support?
- Which partial classifications may be persisted, and which require review before DMS publication?
- Which types and actions require mandatory human approval regardless of classifier confidence?
- What is the acceptance precision versus automation coverage target per type?
- What are the approved environments for processing sensitive documents?

**Recommendation:** Implement the taxonomy as a stable semantic registry and the classification pipeline as a separately versioned, confidence-aware decision system. Start with high-impact types across the existing hierarchy, prove end-to-end accuracy and safe abstention, then expand the extractor catalog without allowing business-specific use cases to introduce duplicate canonical classes.

## 16. Post-implementation · 30 December 2026

Built in [pull request #5](https://github.com/PeterStaar-IBM/earth-explorer/pull/5), as phase 9 of the [analysis jobs](../active/2026-12-28-document-analysis-jobs.md). Sections 1 to 15 are the plan as it was proposed.

### 16.1 What was built, in short

This plan describes a service for a whole organization. Earth Explorer is an app for one person, with a library of documents that they chose. So only the core was built:

- **A list of types** with the three levels of §2: 10 domains, 29 families and 77 types.
- **A job, "Classify documents by type"** (`classify_types`), that gives each document one place in the list, or only a family or a domain, or none.
- **The type in the metadata** of the document, with the words that show it, a history and Undo.

Extractors for each type, routing, segmentation, calibrated confidence and a labelled test set were not built (§16.6).

Two related parts came with it: a job that classifies pictures (§16.4), and steps of one document that run at the same time (§16.5).

### 16.2 The list of types

[document_types.py](../../src/backend/earth_explorer/document_types.py) has the list as indented text, one line for each place: an ID, a name and, where the name doesn't say it, what it means.

- **IDs** are the way through the levels, such as `financial.billing.commercial_invoice`. An ID stays when a name changes. The ID gives the parent, so a wrong pair of family and type can't exist.
- **Additions.** This plan names only some families and types of the supplied hierarchy. All of those are in the list. 45 entries, 10 families and 35 types, were added to fill the gaps, and have a `*` in the file. Among them are the family *Geoscience & Subsurface*, theses, books and manuals. **They still need the approval that §4.3 asks for.** To take one out, delete its line. A family needs at least one type.
- **Version.** `VERSION` is 1 and goes up with each change. The notes of each result keep the ID and the version that the model chose from. The metadata has the names. A renamed type therefore doesn't rename the documents that have it already.
- **Not in the list,** compared with §3: aliases, exclusions, examples, a status, and an extractor or review policy for each type.

A test checks that the IDs and paths are unique, that there are ten domains, that every family has a type, and that every path fits in the metadata field.

### 16.3 How a document gets its type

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

### 16.4 Classes of pictures

Not part of this plan, but asked for with it. [classify_pictures.py](../../src/backend/earth_explorer/classify_pictures.py) gives each picture one of 33 classes: those of Docling's picture classifiers, and `infographic` and `illustration`, which its converters also write.

- **One request for each picture,** with its image, its caption and the text around it. The same image in one document is asked about once. The model must see images, and a small test image shows whether it does.
- **Skipping.** A picture that has a class is skipped, unless the user asks to classify it again. Pictures without an image, or with a side under 32 pixels, are left out and named in the result.
- **Saving.** [archive_editor.py](../../src/backend/earth_explorer/archive_editor.py) writes the class as `<label value="…"/>` into a copy of the DCLX file, where Docling reads it. All classes of a document make one new version. The copy is read again and must be the same apart from the classes. Each class can be undone.
- **Migration 0026** adds the classes to the recorded changes of a version.
- **For geology** the classes are coarse: geological maps are `geographical_map`, cross-sections are `illustration`, and well logs are `line_chart`.

### 16.5 Steps of one document at the same time

The runner in [jobs.py](../../src/backend/earth_explorer/jobs.py) gives a document more agents when no other document waits for one.

- An analysis marks the steps that don't need each other with the same word (`Stage.together`). These are pictures, tables and their parts, the parts of a long text, and the checks of a summary. The headings stay in order.
- All steps end before the document is changed, once. So forty pictures still make one version.
- They are steps of the document and not jobs of their own. The approved number of requests, Retry and the session belong to the document.
- When a step fails, no other one begins. Those that run end first, and their answers are kept for Retry.

A document type takes one request, so there many documents are read at the same time instead.

An old fault was found on the way: a document that was given out at the very moment of Stop stayed "stopping" until the app restarted. It is fixed, with a test.

### 16.6 The definition of done, point by point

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

### 16.7 How it was tested

- **Automatic tests:** 11 in [test_classify.py](../../tests/backend/test_classify.py), for the types, the classes and the list, and the tests of the parallel steps in [test_analysis_jobs.py](../../tests/backend/test_analysis_jobs.py). At the end 492 backend, 107 frontend and 8 integration tests passed.
- **With real models:** [check-classes.py](../../src/scripts/check-classes.py) uses made-up content only. Three models that see images got all six documents of known type right, gave no type to a recipe that fits none, and got all 8 pictures right. With 8 agents a report of 8 pictures took 8.0, 2.1 and 5.0 seconds, and with one agent 21.8, 3.9 and 11.7. That is one run each.
- **On copies of 63 local documents** 503 classes of pictures were changed and changed back. Each `document.xml` was then the same as before, byte for byte.
- **In the window,** with a made-up model server: the overview, the progress, the results, Undo and the Library.

**What this doesn't show.** Seven short, clear documents and 8 clean drawings say little about real papers and scans. The targets of §11, such as 85% exact types, were not measured, and nothing here should be read as meeting them.

### 16.8 What could come next

1. Approve, change or remove the 45 additions, best with the complete supplied hierarchy.
2. Try the job on a real collection, and correct wrong types by hand. That would be the start of a labelled set for §11.
3. Write the precedence rules of §4.2 into the list, with a test document for each.
4. Add classes for geological maps, cross-sections and well logs, for the [plan of the geological maps](../planned/process-geological-maps.md). Docling must first be shown to read them back.
5. Offer other jobs by type, such as reading values from well reports. That would be the first real use of the routing of §9.
