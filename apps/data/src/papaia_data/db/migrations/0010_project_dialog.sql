-- The guided dialog keeps its choices at the project (DAT-01; d&a 1.3, 1.10).
--
-- data.projects gains
--   selection         the person's choices: dataset and metric (id and version) and at most
--                     one dimension, plus the outcome of the proposal for the question as a
--                     fixed word; ids only, never a value of a source
--   analysis_id,      the analysis the confirmation saved; every confirmed change is a new
--   analysis_version  version of the same analysis
--
-- The project belongs to its owner: every statement of the dialog names owner_sub.

ALTER TABLE data.projects
    ADD COLUMN selection jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(selection) = 'object' AND length(selection::text) <= 2000),
    ADD COLUMN analysis_id text CHECK (analysis_id ~ '^[a-z0-9-]{1,64}$'),
    ADD COLUMN analysis_version integer CHECK (analysis_version >= 1),
    ADD CONSTRAINT projects_analysis_pair
        CHECK ((analysis_id IS NULL) = (analysis_version IS NULL));
