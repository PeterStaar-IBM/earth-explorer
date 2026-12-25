-- The catalogue of assets: what is known of each table and document, and of each of its versions.
-- The files of a version are in assets/<asset_id>/v<number>/ and never change.
--
-- Times are ISO 8601 in UTC with milliseconds, such as 2026-12-25T07:41:56.123Z, so that text order is time order.
-- A folder is relative to the home (.local/), so that the home can be moved or copied.
-- A version is always known by (asset_id, number).

-- Assets

CREATE TABLE assets (
  asset_id       TEXT PRIMARY KEY,
  kind           TEXT NOT NULL CHECK (kind IN ('table', 'document')),
  title          TEXT NOT NULL,
  created        TEXT NOT NULL,
  -- The time of the current version: the order of the lists.
  updated        TEXT NOT NULL,
  license        TEXT NOT NULL,
  origin_type    TEXT NOT NULL CHECK (origin_type IN ('search', 'web', 'derived', 'edited', 'copy', 'extracted', 'app', 'chat')),
  -- What makes a new version of this asset instead of a new asset: the same search, or the same web address.
  origin_key     TEXT,
  -- The highest number given to a version, also of one that was never finished or that is in the trash.
  last_number    INTEGER NOT NULL CHECK (last_number >= 0),
  -- The version that is shown. Empty while the first version is being written.
  current_number INTEGER,
  state          TEXT NOT NULL CHECK (state IN ('live', 'trash'))
) STRICT;

-- References such as 08ea0d35_v1 use the first 8 characters of the id, so they must be unique, also in the trash.
CREATE UNIQUE INDEX assets_short_id ON assets (substr(asset_id, 1, 8));
CREATE UNIQUE INDEX assets_origin ON assets (kind, origin_key) WHERE state = 'live' AND origin_key IS NOT NULL;
CREATE INDEX assets_by_update ON assets (kind, state, updated DESC, asset_id DESC);

CREATE TABLE versions (
  asset_id TEXT NOT NULL REFERENCES assets (asset_id),
  number   INTEGER NOT NULL CHECK (number >= 1),
  created  TEXT NOT NULL,
  -- The title of a document version. A table version has the title of its asset.
  title    TEXT,
  -- Where its files are now: in assets/, or in trash/.
  folder   TEXT NOT NULL,
  bytes    INTEGER NOT NULL CHECK (bytes >= 0),
  -- pending: written, but not yet in its folder. quarantined: its files did not match, and went to the trash.
  state    TEXT NOT NULL CHECK (state IN ('pending', 'live', 'trash', 'quarantined')),
  PRIMARY KEY (asset_id, number)
) STRICT;

CREATE TABLE files (
  asset_id TEXT NOT NULL,
  number   INTEGER NOT NULL,
  name     TEXT NOT NULL,
  role     TEXT NOT NULL CHECK (role IN ('data', 'areas', 'document')),
  bytes    INTEGER NOT NULL CHECK (bytes >= 0),
  sha256   TEXT NOT NULL,
  PRIMARY KEY (asset_id, number, name),
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number)
) STRICT;

CREATE INDEX files_by_digest ON files (sha256);

-- Each change of files: a new version, or a move to or from the trash. See docs/database.md.
CREATE TABLE storage_operations (
  operation_id  TEXT PRIMARY KEY,
  action        TEXT NOT NULL CHECK (action IN ('publish', 'trash', 'restore')),
  asset_id      TEXT NOT NULL,
  number        INTEGER NOT NULL,
  source_folder TEXT NOT NULL,
  target_folder TEXT NOT NULL,
  -- reserved -> staged -> committed. abandoned: stopped before anything changed; its files, if any, are in the trash.
  state         TEXT NOT NULL CHECK (state IN ('reserved', 'staged', 'committed', 'abandoned', 'quarantined')),
  created       TEXT NOT NULL,
  updated       TEXT NOT NULL
) STRICT;

-- At start, only the operations that did not finish are read.
CREATE INDEX storage_operations_open ON storage_operations (state) WHERE state IN ('reserved', 'staged');

CREATE TABLE trash_moves (
  move_id     TEXT PRIMARY KEY,
  asset_id    TEXT NOT NULL,
  number      INTEGER NOT NULL,
  -- 1 when the whole asset folder moved, with its last version.
  whole_asset INTEGER NOT NULL CHECK (whole_asset IN (0, 1)),
  moved       TEXT NOT NULL,
  from_folder TEXT NOT NULL,
  to_folder   TEXT NOT NULL,
  restored    TEXT,
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number)
) STRICT;

CREATE INDEX trash_moves_by_asset ON trash_moves (asset_id, number);

-- Tables (structured assets)

CREATE TABLE table_versions (
  asset_id   TEXT NOT NULL,
  number     INTEGER NOT NULL,
  rows       INTEGER NOT NULL CHECK (rows >= 0),
  what       TEXT NOT NULL,
  source     TEXT,
  -- How many the search found. It can be more than the rows that were kept.
  found      INTEGER,
  -- For the model: which columns are years, and how they are written.
  years_note TEXT,
  PRIMARY KEY (asset_id, number),
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number)
) STRICT;

CREATE TABLE table_columns (
  asset_id TEXT NOT NULL,
  number   INTEGER NOT NULL,
  ordinal  INTEGER NOT NULL,
  name     TEXT NOT NULL,
  -- The type in the Parquet file, as DuckDB names it.
  type     TEXT NOT NULL,
  role     TEXT,
  kind     TEXT NOT NULL,
  -- How many rows have a value.
  filled   INTEGER NOT NULL,
  PRIMARY KEY (asset_id, number, ordinal),
  FOREIGN KEY (asset_id, number) REFERENCES table_versions (asset_id, number)
) STRICT;

CREATE TABLE column_options (
  asset_id       TEXT NOT NULL,
  number         INTEGER NOT NULL,
  column_ordinal INTEGER NOT NULL,
  ordinal        INTEGER NOT NULL,
  label          TEXT NOT NULL,
  PRIMARY KEY (asset_id, number, column_ordinal, ordinal),
  FOREIGN KEY (asset_id, number, column_ordinal) REFERENCES table_columns (asset_id, number, ordinal)
) STRICT;

CREATE TABLE searches (
  asset_id      TEXT NOT NULL,
  number        INTEGER NOT NULL,
  provider      TEXT NOT NULL CHECK (provider IN ('overpass', 'wikidata_kind', 'sparql')),
  service_url   TEXT,
  -- SHA-256 of the request in a fixed form. The same search makes a new version of the same asset.
  lookup_digest TEXT NOT NULL,
  -- The kind that was asked for, for a Wikidata search by kind.
  kind_text     TEXT,
  -- What was sent: Overpass QL, or SPARQL.
  query_text    TEXT NOT NULL,
  around_lat    REAL,
  around_lon    REAL,
  around_km     REAL,
  circle_label  TEXT,
  PRIMARY KEY (asset_id, number),
  FOREIGN KEY (asset_id, number) REFERENCES table_versions (asset_id, number)
) STRICT;

CREATE INDEX searches_by_digest ON searches (lookup_digest);

CREATE TABLE search_tags (
  asset_id TEXT NOT NULL,
  number   INTEGER NOT NULL,
  ordinal  INTEGER NOT NULL,
  key      TEXT NOT NULL,
  -- * is any value.
  value    TEXT NOT NULL,
  PRIMARY KEY (asset_id, number, ordinal),
  FOREIGN KEY (asset_id, number) REFERENCES searches (asset_id, number)
) STRICT;

CREATE TABLE search_kinds (
  asset_id    TEXT NOT NULL,
  number      INTEGER NOT NULL,
  ordinal     INTEGER NOT NULL,
  wikidata_id TEXT NOT NULL,
  label       TEXT NOT NULL,
  description TEXT NOT NULL,
  -- 1 for the kind that was used, 0 for the other kinds that matched the text.
  used        INTEGER NOT NULL CHECK (used IN (0, 1)),
  PRIMARY KEY (asset_id, number, ordinal),
  FOREIGN KEY (asset_id, number) REFERENCES searches (asset_id, number)
) STRICT;

-- The areas of a search: their facts here, their shapes as GeoJSON in a file of the version.
CREATE TABLE areas (
  asset_id      TEXT NOT NULL,
  number        INTEGER NOT NULL,
  ordinal       INTEGER NOT NULL,
  name          TEXT NOT NULL,
  osm_type      TEXT,
  osm_id        INTEGER,
  wikidata_id   TEXT,
  south         REAL,
  west          REAL,
  north         REAL,
  east          REAL,
  -- How many the search found in this area.
  found         INTEGER,
  -- The file with the shape (areas.json.gz), and the place of the shape in its list.
  geojson_file  TEXT,
  geojson_index INTEGER,
  PRIMARY KEY (asset_id, number, ordinal),
  FOREIGN KEY (asset_id, number) REFERENCES searches (asset_id, number)
) STRICT;

CREATE INDEX areas_by_osm ON areas (osm_type, osm_id);
CREATE INDEX areas_by_wikidata ON areas (wikidata_id);

CREATE TABLE recipes (
  asset_id     TEXT NOT NULL,
  number       INTEGER NOT NULL,
  type         TEXT NOT NULL CHECK (type IN ('derived', 'edited', 'copy', 'extracted', 'app', 'chat')),
  sql          TEXT,
  -- The version that was edited.
  from_number  INTEGER,
  -- The table of the document that was extracted.
  table_number INTEGER,
  PRIMARY KEY (asset_id, number),
  FOREIGN KEY (asset_id, number) REFERENCES table_versions (asset_id, number)
) STRICT;

-- An input may be in the trash later, or gone: no foreign key to it.
CREATE TABLE recipe_inputs (
  asset_id       TEXT NOT NULL,
  number         INTEGER NOT NULL,
  ordinal        INTEGER NOT NULL,
  input_asset_id TEXT NOT NULL,
  input_number   INTEGER NOT NULL,
  -- Its title at the time.
  input_title    TEXT NOT NULL,
  PRIMARY KEY (asset_id, number, ordinal),
  FOREIGN KEY (asset_id, number) REFERENCES recipes (asset_id, number)
) STRICT;

CREATE INDEX recipe_inputs_by_input ON recipe_inputs (input_asset_id, input_number);

-- Documents (unstructured assets)

CREATE TABLE document_versions (
  asset_id TEXT NOT NULL,
  number   INTEGER NOT NULL,
  -- The format of the original, such as html or pdf.
  format   TEXT NOT NULL,
  pages    INTEGER,
  texts    INTEGER NOT NULL,
  tables   INTEGER NOT NULL,
  PRIMARY KEY (asset_id, number),
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number)
) STRICT;

-- Where the original came from, and when.
CREATE TABLE acquisitions (
  acquisition_id  TEXT PRIMARY KEY,
  asset_id        TEXT NOT NULL,
  number          INTEGER NOT NULL,
  source_kind     TEXT NOT NULL CHECK (source_kind IN ('web', 'file')),
  -- The address or path as it was given.
  locator         TEXT NOT NULL,
  -- The address after redirects.
  final_url       TEXT,
  original_sha256 TEXT NOT NULL,
  bytes           INTEGER NOT NULL CHECK (bytes >= 0),
  retrieved       TEXT NOT NULL,
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number)
) STRICT;

CREATE UNIQUE INDEX acquisitions_by_version ON acquisitions (asset_id, number);
CREATE INDEX acquisitions_by_locator ON acquisitions (source_kind, locator);
CREATE INDEX acquisitions_by_digest ON acquisitions (original_sha256);

CREATE TABLE conversions (
  asset_id    TEXT NOT NULL,
  number      INTEGER NOT NULL,
  converter   TEXT NOT NULL,
  docling     TEXT,
  docling_core TEXT,
  -- The Docling Serve address, or empty when Docling ran in the app.
  endpoint    TEXT,
  status      TEXT NOT NULL CHECK (status IN ('success', 'partial')),
  PRIMARY KEY (asset_id, number),
  FOREIGN KEY (asset_id, number) REFERENCES versions (asset_id, number)
) STRICT;
