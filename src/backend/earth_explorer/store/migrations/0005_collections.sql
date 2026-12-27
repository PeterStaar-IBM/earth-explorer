-- Collections (plan of the library, §7): named, flat groups of documents and tables. An item can be in many
-- collections. Each collection has one description document, an asset with the origin type 'collection'.

CREATE TABLE collections (
  collection_id     TEXT PRIMARY KEY,
  name              TEXT NOT NULL,
  -- The name in lower case (casefold), so that names are unique without counting case.
  name_key          TEXT NOT NULL,
  -- The document with the name, the short description and the topics. Each change is a new version of it.
  description_asset TEXT NOT NULL REFERENCES assets (asset_id),
  -- A copy of the short description of its current version, for the lists.
  description       TEXT NOT NULL,
  created           TEXT NOT NULL,
  updated           TEXT NOT NULL,
  -- A collection is in the trash when its description document is: it follows that document.
  state             TEXT NOT NULL CHECK (state IN ('live', 'trash'))
) STRICT;

CREATE UNIQUE INDEX collections_by_name ON collections (name_key) WHERE state = 'live';
CREATE UNIQUE INDEX collections_short_id ON collections (substr(collection_id, 1, 8));
CREATE UNIQUE INDEX collections_by_description ON collections (description_asset);
CREATE INDEX collections_in_order ON collections (state, name_key, collection_id);

CREATE TABLE collection_members (
  collection_id TEXT NOT NULL REFERENCES collections (collection_id),
  asset_id      TEXT NOT NULL REFERENCES assets (asset_id),
  -- The path inside the collection, such as 2019/survey.docx from a folder, or empty.
  path          TEXT,
  added         TEXT NOT NULL,
  -- The job that added it, or empty when you did.
  added_by_job  INTEGER REFERENCES jobs (job_no),
  PRIMARY KEY (collection_id, asset_id)
) STRICT;

CREATE INDEX collection_members_by_asset ON collection_members (asset_id);
CREATE INDEX collection_members_in_order ON collection_members (collection_id, added DESC, asset_id DESC);

-- Free text now; a topic can be linked to an entity of the ontology later.
CREATE TABLE collection_topics (
  collection_id TEXT NOT NULL REFERENCES collections (collection_id),
  ordinal       INTEGER NOT NULL CHECK (ordinal >= 1),
  topic         TEXT NOT NULL,
  PRIMARY KEY (collection_id, ordinal)
) STRICT;

CREATE INDEX collection_topics_by_topic ON collection_topics (lower(topic));

INSERT INTO list_revisions VALUES ('collections', 0);
