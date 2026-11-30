-- Handovers of analysis versions to Studio (DAT-17, DAT-18; d&a 1.11).
--
-- data.handovers  one row per analysis version: the handover object as sent
--                 (a reference without data, papaia.data-handover/1), its
--                 idempotency key, the person, and Studio's answer: the draft
--                 (the way back shows it at the analysis) or Studio's code of
--                 a refusal.
--
-- Object, key, person and analysis version never change; only the answer
-- does. The trigger below refuses anything else.

CREATE TABLE data.handovers (
    kind             text        NOT NULL DEFAULT 'analysis' CHECK (kind = 'analysis'),
    analysis_id      text        NOT NULL,
    analysis_version integer     NOT NULL,
    idempotency_key  uuid        NOT NULL UNIQUE,
    responsible_sub  text        NOT NULL CHECK (length(responsible_sub) BETWEEN 1 AND 255),
    object           jsonb       NOT NULL CHECK (
                         jsonb_typeof(object) = 'object'
                         AND object ->> 'contract_version' = 'papaia.data-handover/1'
                     ),
    state            text        NOT NULL DEFAULT 'pending'
                     CHECK (state IN ('pending', 'accepted', 'refused')),
    draft_id         text        CHECK (draft_id ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,199}$'),
    draft_url        text        CHECK (length(draft_url) <= 2048 AND draft_url LIKE 'https://%'),
    studio_code      text        CHECK (
                         length(studio_code) <= 64
                         AND studio_code ~ '^(PK|FLOW|DATA|STUDIO|ASSIST|ME|CONNECTIONS|MCP)(-[A-Z0-9]{1,24}){1,5}$'
                     ),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (analysis_id, analysis_version),
    FOREIGN KEY (kind, analysis_id, analysis_version)
        REFERENCES data.definition_versions (kind, id, version),
    CHECK ((state = 'accepted') = (draft_id IS NOT NULL AND draft_url IS NOT NULL))
);

CREATE FUNCTION data.keep_handovers() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (to_jsonb(NEW) - ARRAY['state', 'draft_id', 'draft_url', 'studio_code', 'updated_at'])
        IS DISTINCT FROM
       (to_jsonb(OLD) - ARRAY['state', 'draft_id', 'draft_url', 'studio_code', 'updated_at']) THEN
        RAISE EXCEPTION 'a handover keeps its object, key, person and analysis version'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER handovers_kept
    BEFORE UPDATE ON data.handovers
    FOR EACH ROW EXECUTE FUNCTION data.keep_handovers();
