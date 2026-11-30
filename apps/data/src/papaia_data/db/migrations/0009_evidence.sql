-- Evidence of every number (DAT-04, DAT-07; d&a 1.3 "nachweis", 1.8, 1.9).
--
-- data.evidence  how one reading was computed: catalog entry, version and
--                content hash, the tools and their calls, the selection, the
--                rows read, whether the reading was complete, the person, the
--                time and the correlation id.
--
-- Never a result, never a sample row, never a value of the source: values of
-- the selection and value arguments of the calls are kept as their SHA-256
-- (DAT-04-A5, DAT-07-A1). An evidence is written once and never changed.

CREATE TABLE data.evidence (
    id             uuid        PRIMARY KEY,
    sub            text        NOT NULL CHECK (length(sub) BETWEEN 1 AND 255),
    kind           text        NOT NULL CHECK (kind IN ('archive', 'collection')),
    catalog_id     text        NOT NULL CHECK (length(catalog_id) BETWEEN 1 AND 128),
    entry_version  text        NOT NULL CHECK (length(entry_version) BETWEEN 1 AND 64),
    content_hash   text        NOT NULL CHECK (length(content_hash) BETWEEN 1 AND 128),
    operations     text[]      NOT NULL,
    invocations    jsonb       NOT NULL CHECK (jsonb_typeof(invocations) = 'array'),
    selection      jsonb       NOT NULL CHECK (jsonb_typeof(selection) = 'object'),
    executed_at    timestamptz NOT NULL,
    rows_read      integer     NOT NULL CHECK (rows_read >= 0),
    complete       boolean     NOT NULL,
    correlation_id text        NOT NULL CHECK (length(correlation_id) BETWEEN 1 AND 128)
);
CREATE INDEX evidence_sub ON data.evidence (sub);

CREATE FUNCTION data.keep_evidence() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'evidence is written once and never changed'
        USING ERRCODE = 'restrict_violation';
END
$$;

CREATE TRIGGER evidence_unchangeable
    BEFORE UPDATE ON data.evidence
    FOR EACH ROW EXECUTE FUNCTION data.keep_evidence();
