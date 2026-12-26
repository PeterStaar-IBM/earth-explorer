-- foreign_keys: off
-- Files and folders in the library (plan of the library, §6 and §11): the requests of library_add jobs, their
-- items, and where each document came from. The first line makes the runner turn foreign keys off while this
-- runs, as SQLite asks for a table that is made again; it checks all foreign keys before the commit.

-- assets.origin_type gets 'file' (a file that /library add read) and 'collection' (the description of a
-- collection). SQLite can't change a CHECK, so the table is made again, with the same columns in the same order.
CREATE TABLE assets_new (
  asset_id       TEXT PRIMARY KEY,
  kind           TEXT NOT NULL CHECK (kind IN ('table', 'document')),
  title          TEXT NOT NULL,
  created        TEXT NOT NULL,
  updated        TEXT NOT NULL,
  license        TEXT NOT NULL,
  origin_type    TEXT NOT NULL CHECK (origin_type IN ('search', 'web', 'derived', 'edited', 'copy', 'extracted', 'app',
                                                      'chat', 'file', 'collection')),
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

-- Where documents come from. A source is a file path or an address; it is bound to one document at a time.
CREATE TABLE sources (
  source_id INTEGER PRIMARY KEY,
  kind      TEXT NOT NULL CHECK (kind IN ('file', 'web')),
  -- The absolute path, or the address as it was typed.
  locator   TEXT NOT NULL,
  UNIQUE (kind, locator)
) STRICT;

CREATE TABLE source_bindings (
  source_id INTEGER NOT NULL REFERENCES sources (source_id),
  asset_id  TEXT NOT NULL REFERENCES assets (asset_id),
  bound     TEXT NOT NULL,
  -- When the source moved to another document, such as a copy that changed and split off.
  unbound   TEXT,
  PRIMARY KEY (source_id, bound)
) STRICT;

CREATE UNIQUE INDEX source_bindings_open ON source_bindings (source_id) WHERE unbound IS NULL;
CREATE INDEX source_bindings_by_asset ON source_bindings (asset_id) WHERE unbound IS NULL;

-- Conversions: the job item that made the version, and what Docling warned about.
ALTER TABLE conversions ADD COLUMN job_no INTEGER;
ALTER TABLE conversions ADD COLUMN ordinal INTEGER;

CREATE TABLE conversion_warnings (
  asset_id TEXT NOT NULL,
  number   INTEGER NOT NULL,
  ordinal  INTEGER NOT NULL CHECK (ordinal >= 1),
  message  TEXT NOT NULL,
  PRIMARY KEY (asset_id, number, ordinal),
  FOREIGN KEY (asset_id, number) REFERENCES conversions (asset_id, number)
) STRICT;

-- The request of a library_add job: its options, filters and roots. Written when the job is made.
CREATE TABLE library_add_options (
  job_no     INTEGER PRIMARY KEY REFERENCES jobs (job_no),
  flat       INTEGER NOT NULL CHECK (flat IN (0, 1)),
  dry_run    INTEGER NOT NULL CHECK (dry_run IN (0, 1)),
  again      INTEGER NOT NULL CHECK (again IN (0, 1)),
  -- app or service: only this converter. Empty: the route of each format.
  via        TEXT CHECK (via IN ('app', 'service')),
  -- The collection to put the documents in, by name (step 4 of the plan).
  collection TEXT
) STRICT;

CREATE TABLE library_add_filters (
  job_no INTEGER NOT NULL REFERENCES jobs (job_no),
  mode   TEXT NOT NULL CHECK (mode IN ('only', 'skip')),
  format TEXT NOT NULL,
  PRIMARY KEY (job_no, mode, format)
) STRICT;

CREATE TABLE library_add_roots (
  job_no  INTEGER NOT NULL REFERENCES jobs (job_no),
  ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
  -- As it was given, and as the backend resolved it.
  given   TEXT NOT NULL,
  locator TEXT NOT NULL,
  kind    TEXT NOT NULL CHECK (kind IN ('file', 'folder', 'web')),
  PRIMARY KEY (job_no, ordinal)
) STRICT;

-- One row for each item of a library_add job, written by its scan.
CREATE TABLE library_add_items (
  job_no          INTEGER NOT NULL,
  ordinal         INTEGER NOT NULL,
  root            INTEGER NOT NULL,
  -- The absolute path, and the path below its root (the name of a file that was given on its own).
  locator         TEXT NOT NULL,
  relative_path   TEXT NOT NULL,
  bytes           INTEGER CHECK (bytes >= 0),
  modified        TEXT,
  sha256          TEXT,
  -- Docling's name of the format, or empty when it has none.
  format          TEXT,
  -- What the scan expects: convert in the app, keep a DCLX as it is, link to a document with the same content,
  -- or nothing (skipped).
  route           TEXT CHECK (route IN ('app', 'app_models', 'service', 'keep', 'link')),
  -- 0 when a check box of the overview took its format out.
  selected        INTEGER NOT NULL DEFAULT 1 CHECK (selected IN (0, 1)),
  -- The document that the scan found for it, and what it expects: new, version, split, link or unchanged.
  expected_asset  TEXT,
  expected        TEXT CHECK (expected IN ('new', 'version', 'split', 'link', 'unchanged')),
  -- What happened, once done.
  result_asset    TEXT,
  result_number   INTEGER,
  outcome         TEXT CHECK (outcome IN ('new', 'version', 'split', 'link', 'unchanged')),
  PRIMARY KEY (job_no, ordinal),
  FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal),
  FOREIGN KEY (job_no, root) REFERENCES library_add_roots (job_no, ordinal)
) STRICT;

CREATE INDEX library_add_items_by_format ON library_add_items (job_no, format);
