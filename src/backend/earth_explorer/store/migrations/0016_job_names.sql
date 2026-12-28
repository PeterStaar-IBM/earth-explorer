-- A name of a job for people, such as "Carbonate reservoir field reports", that the chat model in use proposes when
-- the scan ends (job_names.py), or "8 PDFs from update111" without one. Empty until it is named; the title keeps what
-- was asked for, such as the folder.
ALTER TABLE jobs ADD COLUMN name TEXT;
