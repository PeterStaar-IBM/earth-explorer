-- Evidence: exact places in versions of documents that were checked once, such as the words of a sentence, a cell of
-- a table or a part of a picture (evidence.py, plan of the analysis jobs, §4). What a job finds will point to these.

CREATE TABLE analysis_evidence (
  evidence_id     TEXT PRIMARY KEY,
  -- The version that says it. No foreign key: a purge of the version must not wait for its citations.
  asset_id        TEXT NOT NULL,
  number          INTEGER NOT NULL CHECK (number >= 1),
  -- The DCLX file that was read, and how its elements were read (document_index.REVISION).
  archive_sha256  TEXT NOT NULL,
  index_revision  INTEGER NOT NULL CHECK (index_revision >= 1),
  kind            TEXT NOT NULL CHECK (kind IN ('text', 'cell', 'picture')),
  -- Where, as JSON: the paths of the elements with the places in their texts, the cell, or the box in pixels.
  selector        TEXT NOT NULL,
  -- The words there, as they are written. Empty for a picture, or when they were removed with the version.
  excerpt         TEXT,
  -- SHA-256 of the elements, or of the image, so that the place can be checked again.
  content_sha256  TEXT NOT NULL,
  page            INTEGER NOT NULL CHECK (page >= 1),
  created         TEXT NOT NULL,
  -- The same place in the same version is one piece of evidence, however often it is found.
  UNIQUE (asset_id, number, index_revision, selector)
) STRICT;
