-- A version can also differ from its parent in the data of its pictures (picture_tools.py): what was measured in a map or
-- a chart. item_number is then the number of the picture, and before and after are its rows as JSON, the header first.
CREATE TABLE document_edit_changes_new (
  asset_id    TEXT NOT NULL,
  number      INTEGER NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('picture', 'table', 'heading', 'class', 'data')),
  -- The number of the picture, the table or the heading in the document.
  item_number INTEGER NOT NULL CHECK (item_number >= 1),
  -- Empty: no description, no class, or no data.
  before      TEXT,
  after       TEXT,
  PRIMARY KEY (asset_id, number, kind, item_number),
  FOREIGN KEY (asset_id, number) REFERENCES document_edits (asset_id, number)
) STRICT;
INSERT INTO document_edit_changes_new SELECT asset_id, number, kind, item_number, before, after FROM document_edit_changes;
DROP TABLE document_edit_changes;
ALTER TABLE document_edit_changes_new RENAME TO document_edit_changes;
