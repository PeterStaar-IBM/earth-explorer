-- foreign_keys: off
-- Analysis jobs whose results stay in the job, such as labels and rows, and the tables that are saved from them (plan
-- of the analysis jobs, §6.5 and §8.1). SQLite can't change a CHECK, so three tables are made again, with the same
-- columns in the same order.

-- found: a result that stays in the job. It changes nothing in the library.
CREATE TABLE analysis_changes_new (
  change_id    TEXT PRIMARY KEY,
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  asset_id     TEXT NOT NULL,
  number       INTEGER NOT NULL,
  -- A field of the metadata; or labels, or row:1 and so on, for results that stay in the job.
  field        TEXT NOT NULL,
  before       TEXT,
  baseline     INTEGER,
  after        TEXT,
  digest       TEXT,
  state        TEXT NOT NULL CHECK (state IN ('saved', 'unchanged', 'kept', 'pending', 'accepted', 'rejected', 'undone',
                                              'unsavable', 'none_found', 'found')),
  reason       TEXT,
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

-- assets.origin_type and recipes.type get 'analysis': a table that was saved from the results of a job.
CREATE TABLE assets_new (
  asset_id       TEXT PRIMARY KEY,
  kind           TEXT NOT NULL CHECK (kind IN ('table', 'document')),
  title          TEXT NOT NULL,
  created        TEXT NOT NULL,
  updated        TEXT NOT NULL,
  license        TEXT NOT NULL,
  origin_type    TEXT NOT NULL CHECK (origin_type IN ('search', 'web', 'derived', 'edited', 'copy', 'extracted', 'app',
                                                      'chat', 'file', 'collection', 'analysis')),
  origin_key     TEXT,
  last_number    INTEGER NOT NULL CHECK (last_number >= 0),
  current_number INTEGER,
  state          TEXT NOT NULL CHECK (state IN ('live', 'trash'))
) STRICT;

INSERT INTO assets_new SELECT asset_id, kind, title, created, updated, license, origin_type, origin_key, last_number,
  current_number, state FROM assets;
DROP TABLE assets;
ALTER TABLE assets_new RENAME TO assets;

CREATE UNIQUE INDEX assets_short_id ON assets (substr(asset_id, 1, 8));
CREATE UNIQUE INDEX assets_origin ON assets (kind, origin_key) WHERE state = 'live' AND origin_key IS NOT NULL;
CREATE INDEX assets_by_update ON assets (kind, state, updated DESC, asset_id DESC);

CREATE TABLE recipes_new (
  asset_id     TEXT NOT NULL,
  number       INTEGER NOT NULL,
  type         TEXT NOT NULL CHECK (type IN ('derived', 'edited', 'copy', 'extracted', 'app', 'chat', 'analysis')),
  sql          TEXT,
  from_number  INTEGER,
  table_number INTEGER,
  PRIMARY KEY (asset_id, number),
  FOREIGN KEY (asset_id, number) REFERENCES table_versions (asset_id, number)
) STRICT;

INSERT INTO recipes_new SELECT asset_id, number, type, sql, from_number, table_number FROM recipes;
DROP TABLE recipes;
ALTER TABLE recipes_new RENAME TO recipes;

-- The documents behind a table that was saved from a job: each document of the job, also those that gave nothing.
CREATE TABLE analysis_artifact_sources (
  asset_id    TEXT NOT NULL,
  number      INTEGER NOT NULL,
  job_no      INTEGER NOT NULL,
  -- The document in the job (job_items).
  ordinal     INTEGER NOT NULL,
  -- The revision of the results that was saved (analysis_result_revisions).
  revision    INTEGER NOT NULL,
  -- used: it has rows in the table. none: it was read, and nothing was found or everything was left out. failed: it
  -- could not be read. excluded: it was not read.
  disposition TEXT NOT NULL CHECK (disposition IN ('used', 'none', 'failed', 'excluded')),
  rows        INTEGER NOT NULL CHECK (rows >= 0),
  PRIMARY KEY (asset_id, number, ordinal),
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number)
) STRICT;

CREATE INDEX analysis_artifact_sources_by_job ON analysis_artifact_sources (job_no);
