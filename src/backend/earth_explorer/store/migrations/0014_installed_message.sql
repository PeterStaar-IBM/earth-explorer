-- A job no longer says that an engine was installed, such as "mlx-vlm 0.8.6 is installed.": a success needs no line
-- of its own. The jobs from before lose it too.
UPDATE jobs SET message = NULL WHERE kind IN ('library_add', 'library_reconvert') AND message LIKE '% is installed.';
