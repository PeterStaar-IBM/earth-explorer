-- A version can also differ from its parent in its annotations (materials.py), such as the materials that it names.
-- item_number is then 1, and before and after say how many there are, as JSON.
CREATE TABLE document_edit_changes_new (
  asset_id    TEXT NOT NULL,
  number      INTEGER NOT NULL,
  kind        TEXT NOT NULL CHECK (kind IN ('picture', 'table', 'heading', 'class', 'data', 'annotations')),
  -- The number of the picture, the table or the heading in the document, or 1.
  item_number INTEGER NOT NULL CHECK (item_number >= 1),
  -- Empty: no description, no class, no data, or no annotations.
  before      TEXT,
  after       TEXT,
  PRIMARY KEY (asset_id, number, kind, item_number),
  FOREIGN KEY (asset_id, number) REFERENCES document_edits (asset_id, number)
) STRICT;
INSERT INTO document_edit_changes_new SELECT asset_id, number, kind, item_number, before, after FROM document_edit_changes;
DROP TABLE document_edit_changes;
ALTER TABLE document_edit_changes_new RENAME TO document_edit_changes;
