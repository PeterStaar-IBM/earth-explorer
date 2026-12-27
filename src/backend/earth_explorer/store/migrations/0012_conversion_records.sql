-- How each version was made (plan of Docling's models, §3.6): the pipeline, the model and its exact revision, the
-- engine, and who reported it. Empty is unknown.
ALTER TABLE conversions ADD COLUMN pipeline TEXT CHECK (pipeline IN ('standard', 'vlm', 'simple', 'import'));
ALTER TABLE conversions ADD COLUMN model TEXT;
ALTER TABLE conversions ADD COLUMN model_repo TEXT;
ALTER TABLE conversions ADD COLUMN model_revision TEXT;
ALTER TABLE conversions ADD COLUMN engine TEXT CHECK (engine IN ('mlx', 'transformers'));
ALTER TABLE conversions ADD COLUMN engine_version TEXT;
-- app: the worker or the backend saw it. request: only what was asked of Docling Serve. server: Docling Serve said so.
ALTER TABLE conversions ADD COLUMN reported TEXT CHECK (reported IN ('app', 'request', 'server'));

-- The conversions from before: the pipeline only where it is certain, from the route and the format. Docling Serve was
-- sent no pipeline, so its default decided: unknown. The models and their revisions were not recorded: unknown.
UPDATE conversions SET pipeline = (
  SELECT CASE
    WHEN conversions.converter = 'import' OR d.format IN ('dclx', 'xml_doclang', 'json_docling') THEN 'import'
    WHEN conversions.converter IN ('app_models', 'docling') AND d.format IN ('pdf', 'image') THEN 'standard'
    WHEN conversions.converter IN ('app', 'docling') AND d.format NOT IN ('pdf', 'image') THEN 'simple'
  END
  FROM document_versions d WHERE d.asset_id = conversions.asset_id AND d.number = conversions.number
);
UPDATE conversions SET reported = 'app' WHERE pipeline IS NOT NULL;
