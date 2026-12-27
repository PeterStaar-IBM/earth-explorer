-- PDFs in the app (plan of the library, §4.3): the scan reads the number of pages of each PDF and image, and the
-- overview estimates the time from them.
ALTER TABLE library_add_items ADD COLUMN pages INTEGER;
ALTER TABLE library_reconvert_items ADD COLUMN pages INTEGER;
