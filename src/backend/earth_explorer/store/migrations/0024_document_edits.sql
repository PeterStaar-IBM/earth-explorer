-- Versions of documents that were made by changing an earlier version, and not by converting the original
-- (document_edits.py, plan of the analysis jobs, §8.1). Such a version has no acquisition and no conversion of its own:
-- those of its origin count.
CREATE TABLE document_edits (
  asset_id      TEXT NOT NULL,
  number        INTEGER NOT NULL,
  -- The version whose file was changed, and the converted version that it goes back to.
  parent_number INTEGER NOT NULL,
  origin_number INTEGER NOT NULL,
  -- The operation of the job (analysis_requests.operation), or what the user decided about its results.
  made_by       TEXT NOT NULL,
  job_no        INTEGER REFERENCES jobs (job_no),
  PRIMARY KEY (asset_id, number),
  CHECK (origin_number <= parent_number AND parent_number < number),
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number),
  FOREIGN KEY (asset_id, parent_number) REFERENCES versions (asset_id, number),
  FOREIGN KEY (asset_id, origin_number) REFERENCES versions (asset_id, number)
) STRICT;

-- The descriptions that differ from the parent.
CREATE TABLE document_edit_changes (
  asset_id    TEXT NOT NULL,
  number      INTEGER NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('picture', 'table')),
  -- The number of the picture or the table in the document.
  item_number INTEGER NOT NULL CHECK (item_number >= 1),
  -- Empty: no description.
  before      TEXT,
  after       TEXT,
  PRIMARY KEY (asset_id, number, kind, item_number),
  FOREIGN KEY (asset_id, number) REFERENCES document_edits (asset_id, number)
) STRICT;
