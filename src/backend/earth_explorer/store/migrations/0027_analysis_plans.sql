-- What the overview of an analysis job compared with the limits of its models (analysis_plan.py): JSON with the version of its
-- form, the limits of each model then, and for each kind of step how long its longest request is. Empty for jobs from before.
ALTER TABLE analysis_requests ADD COLUMN plan TEXT;
