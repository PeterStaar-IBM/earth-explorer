-- The index of the session logs. The logs themselves are files in sessions/: <time>.jsonl, one JSON entry for
-- each line, and <time>.data/<n>.json.gz for large data. The index can always be made again from the files.

CREATE TABLE sessions (
  -- The id in the first line of the log, or file:<name> for a log from before sessions had an id.
  session_id    TEXT PRIMARY KEY,
  -- The name of the log in sessions/.
  file          TEXT NOT NULL UNIQUE,
  -- The first question, or else the first /go, or else the commands that were used.
  title         TEXT,
  title_source  TEXT CHECK (title_source IN ('question', 'go', 'commands')),
  -- The time of the first entry, and of the last one.
  created       TEXT NOT NULL,
  updated       TEXT NOT NULL,
  -- The model of the last answer.
  model         TEXT,
  -- The number of lines that are in this index, and the bytes of the log that they are.
  entries       INTEGER NOT NULL CHECK (entries >= 0),
  indexed_bytes INTEGER NOT NULL CHECK (indexed_bytes >= 0)
) STRICT;

CREATE INDEX sessions_by_start ON sessions (created DESC, file DESC);

-- Every time that a session created, updated, reused or showed a version of an asset.
CREATE TABLE session_asset_events (
  session_id TEXT NOT NULL REFERENCES sessions (session_id),
  -- The line of the log, from 0.
  seq        INTEGER NOT NULL,
  asset_id   TEXT NOT NULL,
  number     INTEGER NOT NULL,
  action     TEXT NOT NULL CHECK (action IN ('created', 'updated', 'reused', 'used', 'shown', 'attached', 'detached')),
  time       TEXT NOT NULL,
  PRIMARY KEY (session_id, seq)
) STRICT;

-- "Which sessions use this version" is a DISTINCT on this index. No foreign key: the asset may be gone.
CREATE INDEX session_asset_events_by_asset ON session_asset_events (asset_id, number, session_id);
