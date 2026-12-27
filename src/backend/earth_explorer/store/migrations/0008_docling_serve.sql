-- Docling Serve (plan of the library, §4.4): the task of each file on the server, saved as soon as the server
-- accepts the file, so that after a restart the job asks for that task again instead of sending the file twice.
ALTER TABLE library_add_items ADD COLUMN service_task TEXT;
ALTER TABLE library_add_items ADD COLUMN service_url TEXT;
ALTER TABLE library_reconvert_items ADD COLUMN service_task TEXT;
ALTER TABLE library_reconvert_items ADD COLUMN service_url TEXT;
