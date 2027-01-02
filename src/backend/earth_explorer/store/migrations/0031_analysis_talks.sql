-- What a step said that is an agent of its own, with tools (picture_agents.py): written down after each answer, so that a
-- job that was stopped goes on where it was. The images are left out. A step has one, of its last run.
CREATE TABLE analysis_talks (
  job_no       INTEGER NOT NULL,
  ordinal      INTEGER NOT NULL,
  position     INTEGER NOT NULL,
  run_revision INTEGER NOT NULL,
  -- JSON: the messages after the first two, what the agent wants to save, and what it said at the end.
  talk         TEXT NOT NULL,
  updated      TEXT NOT NULL,
  PRIMARY KEY (job_no, ordinal, position),
  FOREIGN KEY (job_no, ordinal, position) REFERENCES analysis_units (job_no, ordinal, position)
) STRICT;
