-- Jobs that ask models about documents (analysis_jobs.py): what was asked for, the exact versions that they read,
-- their steps with the answers, and every request that was sent.

-- One row for each job. The same request (origin, request_id and intent) always finds the job that it made first.
CREATE TABLE analysis_requests (
  job_no             INTEGER PRIMARY KEY REFERENCES jobs (job_no),
  -- chat: request_id is the question that the app sent. jobs: it is one use of the form in Jobs.
  origin             TEXT NOT NULL CHECK (origin IN ('chat', 'jobs')),
  request_id         TEXT NOT NULL,
  -- The digest of the request with its defaults filled in, before anything is looked up in the library.
  intent             TEXT NOT NULL,
  -- The tool call that asked, for looking it up in the session log.
  call_id            TEXT,
  operation          TEXT NOT NULL,
  operation_revision INTEGER NOT NULL CHECK (operation_revision >= 1),
  -- How places in documents were counted (document_index.REVISION).
  index_revision     INTEGER NOT NULL,
  -- JSON: scope, options, parts, models and dry_run.
  request            TEXT NOT NULL,
  -- JSON, for each part of the operation: the model, where it runs, and a digest of its address.
  routes             TEXT NOT NULL,
  -- The digest of the operation, its revision and its models: jobs whose times can be compared.
  basis              TEXT NOT NULL,
  UNIQUE (origin, request_id, intent)
) STRICT;

CREATE INDEX analysis_requests_by_basis ON analysis_requests (basis, job_no DESC);

-- The versions that a job reads, as they were when it was asked for. No reference to assets: a source may go to the
-- trash after the job.
CREATE TABLE analysis_sources (
  job_no   INTEGER NOT NULL REFERENCES analysis_requests (job_no),
  position INTEGER NOT NULL CHECK (position >= 1),
  asset_id TEXT NOT NULL,
  number   INTEGER NOT NULL,
  title    TEXT NOT NULL,
  -- Of the DCLX file. Empty for a table.
  sha256   TEXT,
  -- JSON: the metadata that the operation may change, with the number of the latest change of each field.
  baseline TEXT NOT NULL,
  -- Why it is not read, or empty.
  excluded TEXT,
  PRIMARY KEY (job_no, position),
  UNIQUE (job_no, asset_id, number)
) STRICT;

CREATE INDEX analysis_sources_by_asset ON analysis_sources (asset_id);

-- One row for each document of a job.
CREATE TABLE document_analysis_items (
  job_no   INTEGER NOT NULL,
  ordinal  INTEGER NOT NULL,
  position INTEGER NOT NULL,
  -- JSON: what of the document can be read (document_index.coverage). Empty when it is skipped.
  coverage TEXT,
  PRIMARY KEY (job_no, ordinal),
  FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal),
  FOREIGN KEY (job_no, position) REFERENCES analysis_sources (job_no, position)
) STRICT;

-- The steps of a document, in their order. Each keeps its answer, so that no request is sent twice for it.
CREATE TABLE analysis_units (
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  position     INTEGER NOT NULL CHECK (position >= 1),
  stage        TEXT NOT NULL,
  -- Names the step in the document, such as window:3.
  key          TEXT NOT NULL,
  label        TEXT NOT NULL,
  -- JSON: what the step reads.
  selector     TEXT NOT NULL,
  -- answered: its answer is saved, and the document is not. excluded: no longer wanted, such as after its document
  -- left the collection.
  state        TEXT NOT NULL CHECK (state IN ('waiting', 'answered', 'done', 'failed', 'excluded')),
  -- The run and the attempt of the document that settled it.
  run_revision INTEGER,
  generation   INTEGER,
  -- JSON: the checked answer.
  result       TEXT,
  -- How long it took, without waiting for its turn.
  seconds      REAL,
  code         TEXT,
  reason       TEXT,
  updated      TEXT NOT NULL,
  PRIMARY KEY (job_no, ordinal, position),
  UNIQUE (job_no, ordinal, key),
  FOREIGN KEY (job_no, ordinal) REFERENCES document_analysis_items (job_no, ordinal) ON DELETE CASCADE
) STRICT;

CREATE INDEX analysis_units_by_state ON analysis_units (job_no, stage, state, ordinal);

-- What was approved: a row for Start, and one for each Retry, with the most requests that it may send.
CREATE TABLE analysis_runs (
  job_no       INTEGER NOT NULL REFERENCES analysis_requests (job_no),
  run_revision INTEGER NOT NULL CHECK (run_revision >= 1),
  documents    INTEGER NOT NULL,
  max_calls    INTEGER NOT NULL CHECK (max_calls >= 0),
  -- Counted before each request is sent. A request that the server turned away for its rate limit is given back.
  calls        INTEGER NOT NULL DEFAULT 0 CHECK (calls BETWEEN 0 AND max_calls),
  approved     TEXT NOT NULL,
  PRIMARY KEY (job_no, run_revision)
) STRICT;

-- Every request that was sent, also those without an answer. Never what it said.
CREATE TABLE analysis_calls (
  call_no       INTEGER PRIMARY KEY,
  job_no        INTEGER NOT NULL,
  ordinal       INTEGER NOT NULL,
  position      INTEGER NOT NULL,
  run_revision  INTEGER NOT NULL,
  generation    INTEGER NOT NULL,
  role          TEXT NOT NULL,
  -- Asks again after an answer that could not be used.
  repair        INTEGER NOT NULL CHECK (repair IN (0, 1)),
  started       TEXT NOT NULL,
  ended         TEXT,
  -- Empty while it runs. invalid: an answer that could not be used. limited: turned away for the rate limit.
  -- uncertain: it was sent, and nobody knows whether it was answered, and paid for.
  outcome       TEXT CHECK (outcome IN ('answered', 'invalid', 'limited', 'failed', 'uncertain')),
  code          TEXT,
  status        INTEGER,
  seconds       REAL,
  input_tokens  INTEGER,
  output_tokens INTEGER,
  FOREIGN KEY (job_no, ordinal, position) REFERENCES analysis_units (job_no, ordinal, position),
  FOREIGN KEY (job_no, run_revision) REFERENCES analysis_runs (job_no, run_revision)
) STRICT;

CREATE INDEX analysis_calls_by_unit ON analysis_calls (job_no, ordinal, position, run_revision);
CREATE INDEX analysis_calls_open ON analysis_calls (job_no) WHERE ended IS NULL;
