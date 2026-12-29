-- foreign_keys: off
-- An analysis job doesn't wait for the user any more, unless they ask for a review: a value that the document already
-- has stays, and the one that was found is shown next to it, as kept. SQLite can't change a CHECK, so the table is
-- made again, with the same columns in the same order.
CREATE TABLE analysis_changes_new (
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
  -- saved: by the job. unchanged: the document said so already. kept: the document says something else, which stays.
  -- pending: waits for the user. unsavable: it is too long or has too many items. none_found: looked for, and not there.
  state        TEXT NOT NULL CHECK (state IN ('saved', 'unchanged', 'kept', 'pending', 'accepted', 'rejected', 'undone',
                                              'unsavable', 'none_found')),
  -- Why it isn't saved, or what to know about it.
  reason       TEXT,
  -- The change of the metadata that saved it.
  change_no    INTEGER REFERENCES metadata_changes (change_no),
  UNIQUE (job_no, ordinal, field),
  FOREIGN KEY (job_no, ordinal) REFERENCES document_analysis_items (job_no, ordinal)
) STRICT;

INSERT INTO analysis_changes_new SELECT change_id, job_no, ordinal, asset_id, number, field, before, baseline, after, digest,
  state, reason, change_no FROM analysis_changes;
DROP TABLE analysis_changes;
ALTER TABLE analysis_changes_new RENAME TO analysis_changes;

CREATE INDEX analysis_changes_by_state ON analysis_changes (job_no, state, ordinal);
CREATE INDEX analysis_changes_by_value ON analysis_changes (asset_id, number, field, digest);
