-- Addresses in /library add, and /library reconvert (plan of the library, §2.1 and §3.4).

-- An address is downloaded by the scan, and waits in staging/ until Start.
ALTER TABLE library_add_items ADD COLUMN download TEXT;
-- The address after redirects, and the content type that the site gave.
ALTER TABLE library_add_items ADD COLUMN final_url TEXT;
ALTER TABLE library_add_items ADD COLUMN content_type TEXT;

CREATE TABLE library_reconvert_options (
  job_no INTEGER PRIMARY KEY REFERENCES jobs (job_no),
  via    TEXT CHECK (via IN ('app', 'service'))
) STRICT;

-- One item for each document: the version whose original is converted again, into a new version.
CREATE TABLE library_reconvert_items (
  job_no        INTEGER NOT NULL REFERENCES jobs (job_no),
  ordinal       INTEGER NOT NULL,
  asset_id      TEXT NOT NULL REFERENCES assets (asset_id),
  number        INTEGER NOT NULL,
  format        TEXT,
  route         TEXT CHECK (route IN ('app', 'app_models', 'service', 'keep')),
  -- The original, taken out of the DCLX by the scan, in staging/.
  extracted     TEXT,
  result_number INTEGER,
  PRIMARY KEY (job_no, ordinal),
  FOREIGN KEY (job_no, ordinal) REFERENCES job_items (job_no, ordinal)
) STRICT;

CREATE INDEX library_reconvert_items_by_asset ON library_reconvert_items (asset_id);
