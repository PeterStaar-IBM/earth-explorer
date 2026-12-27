-- Each job has a UUID, besides its number: the number counts up in this catalogue, the UUID names the job anywhere.
-- The jobs from before get a random one (version 4); a new job gets one from jobs.py.
ALTER TABLE jobs ADD COLUMN job_id TEXT;

UPDATE jobs SET job_id = lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4'
  || substr(lower(hex(randomblob(2))), 2) || '-' || substr('89ab', 1 + abs(random()) % 4, 1)
  || substr(lower(hex(randomblob(2))), 2) || '-' || lower(hex(randomblob(6)));

CREATE UNIQUE INDEX jobs_by_id ON jobs (job_id);
