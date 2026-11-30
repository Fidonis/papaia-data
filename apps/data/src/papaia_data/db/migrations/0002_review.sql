-- Review status with the reviewing person (DAT-03; d&a 1.4, E-18).
--
-- data.definition_versions gains the review: who set "geprueft" (reviewed_by),
-- when (reviewed_at) and whether it was the creator while four eyes were off
-- (self_review, DAT-03-A6). Whether four eyes are on is a platform setting,
-- read by the service from the catalog; it is not stored here.
--
-- The trigger of 0001 now also holds the transitions, as the last line behind
-- the service: entwurf -> geprueft, geprueft -> veraltet, and every other
-- status -> zurueckgezogen. The review columns are written once, with the
-- step to "geprueft", and never changed afterwards.

ALTER TABLE data.definition_versions
    ADD COLUMN reviewed_by text CHECK (length(reviewed_by) BETWEEN 1 AND 255),
    ADD COLUMN reviewed_at timestamptz,
    ADD COLUMN self_review boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT definition_versions_review CHECK (
        (reviewed_by IS NULL) = (reviewed_at IS NULL)
        AND (status NOT IN ('geprueft', 'veraltet') OR reviewed_by IS NOT NULL)
        AND (status <> 'entwurf' OR reviewed_by IS NULL)
        AND (NOT self_review OR reviewed_by = created_by)
    );

CREATE OR REPLACE FUNCTION data.keep_definition_versions() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'definition versions are never deleted'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF (to_jsonb(NEW) - ARRAY['status', 'reviewed_by', 'reviewed_at', 'self_review'])
        IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['status', 'reviewed_by', 'reviewed_at', 'self_review'])
    THEN
        RAISE EXCEPTION 'a definition version is unchangeable except for its review status'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
        (OLD.status = 'entwurf' AND NEW.status = 'geprueft')
        OR (OLD.status = 'geprueft' AND NEW.status = 'veraltet')
        OR (OLD.status <> 'zurueckgezogen' AND NEW.status = 'zurueckgezogen')
    ) THEN
        RAISE EXCEPTION 'review status cannot change in this direction'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF NOT (OLD.status = 'entwurf' AND NEW.status = 'geprueft')
        AND (NEW.reviewed_by, NEW.reviewed_at, NEW.self_review)
            IS DISTINCT FROM (OLD.reviewed_by, OLD.reviewed_at, OLD.self_review)
    THEN
        RAISE EXCEPTION 'the review of a definition version is written once'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;
