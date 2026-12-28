-- What is said about a document, besides its content: a title that the user or a model gives, and metadata such as
-- authors, year, countries and basins (document_metadata.py). The content of a document never changes here: its
-- versions, files and the title that the converter read stay as they are.

-- One value for each field of a document, as JSON: a text, a number or a list of texts. A title here wins over the
-- title of the current version, also after a new version: assets.title is a copy of it.
CREATE TABLE document_metadata (
  asset_id TEXT NOT NULL REFERENCES assets (asset_id),
  field    TEXT NOT NULL,
  value    TEXT NOT NULL,
  set_by   TEXT NOT NULL CHECK (set_by IN ('model', 'user')),
  updated  TEXT NOT NULL,
  PRIMARY KEY (asset_id, field)
);

-- Every change of the title or of a field, with the value before and after (JSON, NULL when there was none), so that
-- a change can be looked up and undone.
CREATE TABLE metadata_changes (
  change_no INTEGER PRIMARY KEY,
  asset_id  TEXT NOT NULL REFERENCES assets (asset_id),
  field     TEXT NOT NULL,
  old       TEXT,
  new       TEXT,
  set_by    TEXT NOT NULL CHECK (set_by IN ('model', 'user')),
  time      TEXT NOT NULL
);
CREATE INDEX metadata_changes_by_asset ON metadata_changes (asset_id, change_no);
