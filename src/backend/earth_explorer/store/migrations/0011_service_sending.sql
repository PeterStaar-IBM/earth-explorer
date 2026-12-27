-- The upload of a file to Docling Serve (review §20 L9): 1 from just before the upload until the task id is saved.
-- An item that finds 1 and no task was stopped by a crash during its upload: the server may have the file, so it needs
-- review, and only Retry sends it again.
ALTER TABLE library_add_items ADD COLUMN service_sending INTEGER NOT NULL DEFAULT 0;
ALTER TABLE library_reconvert_items ADD COLUMN service_sending INTEGER NOT NULL DEFAULT 0;
