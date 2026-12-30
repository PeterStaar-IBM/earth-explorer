-- foreign_keys: off
-- Analysis jobs that make one new document or table from many documents (plan of the analysis jobs, §7): steps that need
-- the results of other steps, what the user decided about documents that could not be read, and what was made.

-- An item of a job is a document, or a step that puts results of others together. A step has no document of its own, so
-- position can be empty now. SQLite can't change that, so the table is made again.
CREATE TABLE document_analysis_items_new (
  job_no   INTEGER NOT NULL,
  ordinal  INTEGER NOT NULL,
  -- The document (analysis_sources), or empty for a step.
  position INTEGER,
  coverage TEXT,
  -- read: a document. combine: puts results of some others together. write: makes the document or the table.
  part     TEXT NOT NULL DEFAULT 'read' CHECK (part IN ('read', 'combine', 'write')),
  -- What people read for a step, such as "Combine documents 1 to 8".
  label    TEXT,
  PRIMARY KEY (job_no, ordinal),
  CHECK ((position IS NULL) = (part != 'read')),
  FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal),
  FOREIGN KEY (job_no, position) REFERENCES analysis_sources (job_no, position)
) STRICT;

INSERT INTO document_analysis_items_new (job_no, ordinal, position, coverage) SELECT job_no, ordinal, position, coverage
  FROM document_analysis_items;
DROP TABLE document_analysis_items;
ALTER TABLE document_analysis_items_new RENAME TO document_analysis_items;

-- What a step needs: items before it in the same job.
CREATE TABLE analysis_step_inputs (
  job_no  INTEGER NOT NULL,
  ordinal INTEGER NOT NULL,
  input   INTEGER NOT NULL CHECK (input < ordinal),
  PRIMARY KEY (job_no, ordinal, input),
  FOREIGN KEY (job_no, ordinal) REFERENCES document_analysis_items (job_no, ordinal) ON DELETE CASCADE,
  FOREIGN KEY (job_no, input) REFERENCES document_analysis_items (job_no, ordinal) ON DELETE CASCADE
) STRICT;

CREATE INDEX analysis_step_inputs_by_input ON analysis_step_inputs (job_no, input);

-- Write without these documents: a decision of the user about documents that could not be read.
CREATE TABLE analysis_gaps (
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  -- The run that the decision started (analysis_runs).
  run_revision INTEGER NOT NULL,
  -- Why the document could not be read, as the user saw it.
  reason       TEXT,
  accepted     TEXT NOT NULL,
  -- When a later Retry did read the document. The decision counts until then.
  withdrawn    TEXT,
  PRIMARY KEY (job_no, ordinal, run_revision),
  FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal),
  FOREIGN KEY (job_no, run_revision) REFERENCES analysis_runs (job_no, run_revision)
) STRICT;

-- What a job made: a row for each time that it wrote. The latest one counts.
CREATE TABLE analysis_outputs (
  -- job_items.operation_id of the step that wrote it, which is a new one when it writes again.
  operation_id TEXT PRIMARY KEY,
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  run_revision INTEGER NOT NULL,
  -- published_with_gaps: without documents that could not be read. no_results: there was nothing to write.
  outcome      TEXT NOT NULL CHECK (outcome IN ('published', 'published_with_gaps', 'no_results')),
  asset_id     TEXT,
  number       INTEGER,
  -- JSON: how many documents were used, and what to know about it.
  notes        TEXT NOT NULL,
  created      TEXT NOT NULL,
  CHECK ((asset_id IS NULL) = (outcome = 'no_results') AND (asset_id IS NULL) = (number IS NULL)),
  FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal)
) STRICT;

CREATE INDEX analysis_outputs_by_job ON analysis_outputs (job_no);

-- The sentences that a model wrote for a document, also those that were left out after the check.
CREATE TABLE analysis_statements (
  statement_id TEXT PRIMARY KEY,
  operation_id TEXT NOT NULL REFERENCES analysis_outputs (operation_id),
  position     INTEGER NOT NULL CHECK (position >= 1),
  heading      TEXT NOT NULL,
  text         TEXT NOT NULL,
  -- What the check said. Only supported ones are in the document.
  verdict      TEXT NOT NULL CHECK (verdict IN ('supported', 'contradicted', 'insufficient')),
  reason       TEXT,
  -- JSON: where it is in the document that was saved, as in analysis_evidence.selector. Empty when it was left out.
  place        TEXT,
  UNIQUE (operation_id, position)
) STRICT;

-- The passages behind a sentence: what was found in a document, and the exact place.
CREATE TABLE analysis_statement_sources (
  statement_id TEXT NOT NULL REFERENCES analysis_statements (statement_id),
  position     INTEGER NOT NULL CHECK (position >= 1),
  finding_id   TEXT NOT NULL REFERENCES analysis_findings (finding_id),
  evidence_id  TEXT NOT NULL REFERENCES analysis_evidence (evidence_id),
  PRIMARY KEY (statement_id, position)
) STRICT;
