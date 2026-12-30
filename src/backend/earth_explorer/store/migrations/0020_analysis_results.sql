-- What analysis jobs find in documents, where they found it, what they changed, and what the user decided
-- (analysis_results.py, plan of the analysis jobs, §4 and §8).

-- One thing that a job found in one version of a document. It never changes: what follows from it is in
-- analysis_changes.
CREATE TABLE analysis_findings (
  finding_id   TEXT PRIMARY KEY,
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  -- The step that found it.
  unit         INTEGER NOT NULL,
  run_revision INTEGER NOT NULL,
  asset_id     TEXT NOT NULL,
  number       INTEGER NOT NULL,
  -- What it is about, such as year or references, and its place in a list, from 1.
  field        TEXT NOT NULL,
  position     INTEGER NOT NULL CHECK (position >= 1),
  -- JSON: the value.
  value        TEXT NOT NULL,
  -- transcribed: the words are in the document. inferred: the model concluded it.
  method       TEXT NOT NULL CHECK (method IN ('transcribed', 'inferred')),
  -- The name of the model, and the revision of the operation and its prompts.
  model        TEXT NOT NULL,
  operation_revision INTEGER NOT NULL,
  created      TEXT NOT NULL,
  UNIQUE (job_no, ordinal, field, position),
  FOREIGN KEY (job_no, ordinal) REFERENCES document_analysis_items (job_no, ordinal)
) STRICT;

CREATE TABLE analysis_finding_evidence (
  finding_id  TEXT NOT NULL REFERENCES analysis_findings (finding_id),
  position    INTEGER NOT NULL CHECK (position >= 1),
  evidence_id TEXT NOT NULL REFERENCES analysis_evidence (evidence_id),
  PRIMARY KEY (finding_id, position)
) STRICT;

CREATE INDEX analysis_finding_evidence_by_evidence ON analysis_finding_evidence (evidence_id);

-- What a job made of its findings for one field of a document.
CREATE TABLE analysis_changes (
  change_id    TEXT PRIMARY KEY,
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  asset_id     TEXT NOT NULL,
  number       INTEGER NOT NULL,
  field        TEXT NOT NULL,
  -- JSON: the value that the document had, or empty, and the latest change of the field then.
  before       TEXT,
  baseline     INTEGER,
  -- JSON: the value that was found. Empty when nothing was found.
  after        TEXT,
  -- The digest of the value as it is compared, to know it again in a later job.
  digest       TEXT,
  -- saved: by the job. unchanged: the document said so already. pending: waits for the user. unsavable: it is too long
  -- or has too many items. none_found: looked for, and not there.
  state        TEXT NOT NULL CHECK (state IN ('saved', 'unchanged', 'pending', 'accepted', 'rejected', 'undone', 'unsavable', 'none_found')),
  -- Why it waits, or what to know about it.
  reason       TEXT,
  -- The change of the metadata that saved it.
  change_no    INTEGER REFERENCES metadata_changes (change_no),
  UNIQUE (job_no, ordinal, field),
  FOREIGN KEY (job_no, ordinal) REFERENCES document_analysis_items (job_no, ordinal)
) STRICT;

CREATE INDEX analysis_changes_by_state ON analysis_changes (job_no, state, ordinal);
CREATE INDEX analysis_changes_by_value ON analysis_changes (asset_id, number, field, digest);

-- The states of the results of a job, counted up with each document that is saved and each decision. A view names the
-- revision that it shows, so that nobody decides about something else than they saw.
CREATE TABLE analysis_result_revisions (
  job_no    INTEGER NOT NULL REFERENCES analysis_requests (job_no),
  revision  INTEGER NOT NULL CHECK (revision >= 1),
  -- document: a document was saved. accept, reject, undo and reopen: what the user decided.
  action    TEXT NOT NULL CHECK (action IN ('document', 'accept', 'reject', 'undo', 'reopen')),
  -- A UUID from the app for one click, so that a click that is sent twice counts once, and the digest of what it asked.
  action_id TEXT UNIQUE,
  asked     TEXT,
  -- JSON: what came out of it, for a click that is sent twice.
  result    TEXT,
  created   TEXT NOT NULL,
  PRIMARY KEY (job_no, revision)
) STRICT;

-- Every decision about a change, so that the results of an earlier revision can be put together again.
CREATE TABLE analysis_decisions (
  job_no       INTEGER NOT NULL,
  revision     INTEGER NOT NULL,
  change_id    TEXT NOT NULL REFERENCES analysis_changes (change_id),
  state_before TEXT NOT NULL,
  state_after  TEXT NOT NULL,
  -- The change of the metadata that it made, or empty.
  change_no    INTEGER REFERENCES metadata_changes (change_no),
  PRIMARY KEY (job_no, revision, change_id),
  FOREIGN KEY (job_no, revision) REFERENCES analysis_result_revisions (job_no, revision)
) STRICT;

CREATE INDEX analysis_decisions_by_change ON analysis_decisions (change_id, revision);

-- Written with the results of a document, in the same transaction: a document with a receipt is never saved again.
CREATE TABLE analysis_receipts (
  -- job_items.operation_id.
  operation_id TEXT PRIMARY KEY,
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  revision     INTEGER NOT NULL,
  -- JSON: what was looked at, and what to know about the document.
  notes        TEXT NOT NULL,
  created      TEXT NOT NULL,
  UNIQUE (job_no, ordinal),
  FOREIGN KEY (job_no, revision) REFERENCES analysis_result_revisions (job_no, revision)
) STRICT;
