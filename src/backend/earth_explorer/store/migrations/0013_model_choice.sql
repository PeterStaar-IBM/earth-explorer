-- The model of a job (plan of Docling's models, §3.5): the preset that was asked for, and the choice that the scan
-- made and Start approves, which resume and retry use. Empty model: the standard pipeline.
ALTER TABLE library_add_options ADD COLUMN model TEXT;
-- The engine, and the exact weights. Empty engine with a model: no choice, and model_problem says why.
ALTER TABLE library_add_options ADD COLUMN model_engine TEXT CHECK (model_engine IN ('mlx', 'transformers'));
ALTER TABLE library_add_options ADD COLUMN model_repo TEXT;
ALTER TABLE library_add_options ADD COLUMN model_revision TEXT;
ALTER TABLE library_add_options ADD COLUMN model_problem TEXT;
-- 1: the job installs the group vlm before its first conversion with the model, for at least model_needs.
ALTER TABLE library_add_options ADD COLUMN model_install INTEGER NOT NULL DEFAULT 0 CHECK (model_install IN (0, 1));
ALTER TABLE library_add_options ADD COLUMN model_needs TEXT;
-- The transformers weights that stand in for MLX if it can't be installed.
ALTER TABLE library_add_options ADD COLUMN model_fallback_repo TEXT;
ALTER TABLE library_add_options ADD COLUMN model_fallback_revision TEXT;

ALTER TABLE library_reconvert_options ADD COLUMN model TEXT;
ALTER TABLE library_reconvert_options ADD COLUMN model_engine TEXT CHECK (model_engine IN ('mlx', 'transformers'));
ALTER TABLE library_reconvert_options ADD COLUMN model_repo TEXT;
ALTER TABLE library_reconvert_options ADD COLUMN model_revision TEXT;
ALTER TABLE library_reconvert_options ADD COLUMN model_problem TEXT;
ALTER TABLE library_reconvert_options ADD COLUMN model_install INTEGER NOT NULL DEFAULT 0 CHECK (model_install IN (0, 1));
ALTER TABLE library_reconvert_options ADD COLUMN model_needs TEXT;
ALTER TABLE library_reconvert_options ADD COLUMN model_fallback_repo TEXT;
ALTER TABLE library_reconvert_options ADD COLUMN model_fallback_revision TEXT;
-- Convert again also a version that was converted with this model before (§3.7).
ALTER TABLE library_reconvert_options ADD COLUMN again INTEGER NOT NULL DEFAULT 0 CHECK (again IN (0, 1));
