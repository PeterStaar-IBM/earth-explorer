-- The address of Docling Serve that the scan found and the overview showed (review L2). Start approves it, and the
-- files of the job go only to it: if /services has another address when an item runs, the item needs review.
-- NULL: the job sends nothing to Docling Serve, or it was planned before this migration.
ALTER TABLE library_add_options ADD COLUMN service_url TEXT;
ALTER TABLE library_reconvert_options ADD COLUMN service_url TEXT;
