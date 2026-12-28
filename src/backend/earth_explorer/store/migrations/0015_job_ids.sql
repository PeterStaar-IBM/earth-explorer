-- Each job has a UUID, besides its number: the number counts up in this catalogue, the UUID names the job anywhere.
-- The jobs from before get a random one (version 4); a new job gets one from jobs.py. Every job has one: a job saved
-- without it gets one from the trigger, and no change can take it away or change it.
ALTER TABLE jobs ADD COLUMN job_id TEXT;

UPDATE jobs SET job_id = lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4'
  || substr(lower(hex(randomblob(2))), 2) || '-' || substr('89ab', 1 + abs(random()) % 4, 1)
  || substr(lower(hex(randomblob(2))), 2) || '-' || lower(hex(randomblob(6)));

CREATE UNIQUE INDEX jobs_by_id ON jobs (job_id);

CREATE TRIGGER jobs_get_an_id AFTER INSERT ON jobs WHEN NEW.job_id IS NULL
BEGIN
  UPDATE jobs SET job_id = lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4'
    || substr(lower(hex(randomblob(2))), 2) || '-' || substr('89ab', 1 + abs(random()) % 4, 1)
    || substr(lower(hex(randomblob(2))), 2) || '-' || lower(hex(randomblob(6)))
  WHERE job_no = NEW.job_no;
END;

CREATE TRIGGER jobs_keep_their_id BEFORE UPDATE OF job_id ON jobs WHEN OLD.job_id IS NOT NULL
  AND NEW.job_id IS NOT OLD.job_id
BEGIN
  SELECT RAISE(ABORT, 'The UUID of a job never changes.');
END;
