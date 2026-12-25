-- Background work: jobs of any kind, with an overview that waits for Start, and their items (jobs.py).
-- And one revision counter for each list, so that a page knows when its list changed.

CREATE TABLE jobs (
  job_no            INTEGER PRIMARY KEY AUTOINCREMENT,
  -- library_add, library_reconvert, …: the kind decides what an item is (jobs.py).
  kind              TEXT NOT NULL,
  -- scanning -> waiting_for_start (or dry_run, failed, cancelled) -> running -> done, done_with_errors, failed, stopped
  state             TEXT NOT NULL CHECK (state IN ('scanning', 'waiting_for_start', 'dry_run', 'running', 'done',
                                                   'done_with_errors', 'failed', 'stopped', 'cancelled')),
  title             TEXT NOT NULL,
  -- The session in which it was asked for, if any.
  session_id        TEXT,
  created           TEXT NOT NULL,
  updated           TEXT NOT NULL,
  started           TEXT,
  ended             TEXT,
  -- Raised by each change of the overview, such as a format that is no longer selected. Start must name it.
  revision          INTEGER NOT NULL CHECK (revision >= 1),
  approved_revision INTEGER,
  -- A job that waits for Start until then is cancelled.
  expires           TEXT,
  -- Why it failed or was cancelled, for the user.
  message           TEXT,
  -- When Clear finished jobs hid it in the views. It stays here.
  hidden            TEXT
) STRICT;

CREATE INDEX jobs_by_kind ON jobs (kind, job_no DESC);
CREATE INDEX jobs_by_state ON jobs (state) WHERE state IN ('scanning', 'waiting_for_start', 'running');

CREATE TABLE job_items (
  job_no       INTEGER NOT NULL REFERENCES jobs (job_no),
  ordinal      INTEGER NOT NULL CHECK (ordinal >= 1),
  -- planned: found by the scan, before Start. skipped: not to do, with the reason. waiting -> running -> done,
  -- or failed, stopped, retry_wait (after retry_at), needs_review (it changed since Start).
  state        TEXT NOT NULL CHECK (state IN ('planned', 'skipped', 'waiting', 'running', 'done', 'failed', 'stopped',
                                              'retry_wait', 'needs_review')),
  -- The same for each attempt: the version that it saves names it, so it is saved once (storage_operations.job_item).
  operation_id TEXT NOT NULL UNIQUE,
  attempts     INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  -- Raised each time the item is given to a worker: an answer of an older generation is not kept.
  generation   INTEGER NOT NULL DEFAULT 0 CHECK (generation >= 0),
  lease_until  TEXT,
  retry_at     TEXT,
  error_code   TEXT,
  reason       TEXT,
  updated      TEXT NOT NULL,
  PRIMARY KEY (job_no, ordinal)
) STRICT;

CREATE INDEX job_items_runnable ON job_items (job_no, ordinal) WHERE state IN ('waiting', 'retry_wait');
CREATE INDEX job_items_by_state ON job_items (job_no, state, ordinal);

CREATE TABLE job_attempts (
  job_no      INTEGER NOT NULL,
  ordinal     INTEGER NOT NULL,
  generation  INTEGER NOT NULL,
  started     TEXT NOT NULL,
  ended       TEXT,
  -- app, app_models or service
  worker      TEXT NOT NULL,
  -- The task at Docling Serve, saved as soon as the server accepts the file.
  remote_task TEXT,
  outcome     TEXT CHECK (outcome IN ('done', 'failed', 'stopped', 'lost')),
  message     TEXT,
  PRIMARY KEY (job_no, ordinal, generation),
  FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal)
) STRICT;

-- A version that a job item saved names it, so that saving the item again finds it and saves nothing.
ALTER TABLE storage_operations ADD COLUMN job_item TEXT;
CREATE UNIQUE INDEX storage_operations_by_job_item ON storage_operations (job_item)
  WHERE job_item IS NOT NULL AND state = 'committed';

-- One counter for each list (assets, jobs, …), raised in the same transaction as each change of the list.
CREATE TABLE list_revisions (
  list     TEXT PRIMARY KEY,
  revision INTEGER NOT NULL CHECK (revision >= 0)
) STRICT;

INSERT INTO list_revisions VALUES ('assets', (SELECT count(*) FROM storage_operations WHERE state = 'committed'));
INSERT INTO list_revisions VALUES ('jobs', 0);
