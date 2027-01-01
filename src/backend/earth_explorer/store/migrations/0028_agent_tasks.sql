-- Tasks that an agent does in the background by itself (agent_task_jobs.py): what was asked for, which agent does it and why, all
-- that it runs with, and everything that it did, in order. One task is one job with one item.

CREATE TABLE agent_tasks (
  job_no        INTEGER PRIMARY KEY REFERENCES jobs (job_no),
  -- chat: request_id is the question that the app sent. jobs: it is one use of the form in Jobs.
  origin        TEXT NOT NULL CHECK (origin IN ('chat', 'jobs')),
  request_id    TEXT NOT NULL,
  -- The digest of what was asked for, without the agent: the same task for two agents has the same one.
  intent        TEXT NOT NULL,
  call_id       TEXT,
  task          TEXT NOT NULL,
  task_revision INTEGER NOT NULL CHECK (task_revision >= 1),
  -- JSON: the subject, the regions, the saved table, the title, and who asked.
  request       TEXT NOT NULL,
  -- The agent that does it. chosen: how it was chosen. only: no other one can. default: nobody chose. chat and jobs: the model in
  -- the chat or the user in the form did.
  executor      TEXT NOT NULL,
  chosen        TEXT NOT NULL CHECK (chosen IN ('only', 'default', 'chat', 'jobs')),
  -- 1 when it was also what a request without an agent got then. Such a request finds this job, whatever the default is later.
  was_default   INTEGER NOT NULL CHECK (was_default IN (0, 1)),
  -- JSON: the instructions, the tools, the services with their addresses, the model, and the limits. What Start approves.
  profile       TEXT NOT NULL,
  -- JSON: the version of the saved table, with its digest. Empty without one.
  input         TEXT,
  -- Goes up with each Retry. The limits are for all runs together.
  run           INTEGER NOT NULL DEFAULT 1 CHECK (run >= 1),
  -- What it made. outcome: published, or no_results when there was nothing to put in a table.
  outcome       TEXT CHECK (outcome IN ('published', 'no_results')),
  asset_id      TEXT,
  number        INTEGER,
  -- JSON: for each region how many places there are, from where, and what was searched.
  notes         TEXT,
  CHECK ((asset_id IS NULL) = (number IS NULL) AND (outcome IS 'published') = (asset_id IS NOT NULL)),
  UNIQUE (origin, request_id, intent, executor)
) STRICT;

CREATE UNIQUE INDEX agent_tasks_default ON agent_tasks (origin, request_id, intent) WHERE was_default = 1;

-- Each request to the model, each tool that it called and each lookup at a service: written down before it starts, so that no
-- restart forgets it. The limits count these rows, so nothing can give a task more than was approved.
CREATE TABLE agent_task_events (
  event_no      INTEGER PRIMARY KEY,
  job_no        INTEGER NOT NULL REFERENCES agent_tasks (job_no),
  run           INTEGER NOT NULL,
  generation    INTEGER NOT NULL,
  -- The step: a request to the model and the tools that its answer calls have the same one. place: which of these tools.
  position      INTEGER NOT NULL CHECK (position >= 1),
  place         INTEGER NOT NULL DEFAULT 0,
  kind          TEXT NOT NULL CHECK (kind IN ('model', 'tool', 'lookup')),
  -- The model, the tool or the service.
  name          TEXT NOT NULL,
  -- The digest of what was asked.
  identity      TEXT,
  started       TEXT NOT NULL,
  ended         TEXT,
  -- As in analysis_calls. Empty while it runs. refused: a tool call that was not allowed, or not valid, and did nothing.
  outcome       TEXT CHECK (outcome IN ('answered', 'invalid', 'refused', 'limited', 'failed', 'uncertain')),
  code          TEXT,
  status        INTEGER,
  seconds       REAL,
  -- What a request could take, which counts until the server says what it took.
  reserved      INTEGER NOT NULL DEFAULT 0,
  input_tokens  INTEGER,
  output_tokens INTEGER,
  -- JSON: the message of the model, or what the tool answered. Never a key.
  result        TEXT
) STRICT;

CREATE INDEX agent_task_events_by_job ON agent_task_events (job_no, kind, position);
CREATE INDEX agent_task_events_open ON agent_task_events (job_no) WHERE ended IS NULL;
