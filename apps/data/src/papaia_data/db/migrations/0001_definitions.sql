-- Datasets, metrics and analyses as named, versioned objects (DAT-02; d&a 1.3, D-03).
--
-- data.definitions          head of an object: kind, id, responsible person, latest version
-- data.definition_versions  one unchangeable version: content, data class, review status
-- data.definition_refs      what a version is built on: metric -> dataset version,
--                           analysis -> metric versions (usages, DAT-02-A3)
--
-- A version is never deleted and never changed except for its review status;
-- the triggers below refuse anything else. Content holds definitions only,
-- never values read from a source.

CREATE TABLE data.definitions (
    kind            text        NOT NULL CHECK (kind IN ('dataset', 'metric', 'analysis')),
    id              text        NOT NULL CHECK (id ~ '^[a-z0-9-]{1,64}$'),
    responsible_sub text        NOT NULL CHECK (length(responsible_sub) BETWEEN 1 AND 255),
    latest_version  integer     NOT NULL CHECK (latest_version >= 1),
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, id)
);

CREATE TABLE data.definition_versions (
    kind       text        NOT NULL,
    id         text        NOT NULL,
    version    integer     NOT NULL CHECK (version >= 1),
    status     text        NOT NULL DEFAULT 'entwurf'
               CHECK (status IN ('entwurf', 'geprueft', 'veraltet', 'zurueckgezogen')),
    data_class text        NOT NULL CHECK (data_class ~ '^[a-z][a-z_]{0,31}$'),
    content    jsonb       NOT NULL CHECK (jsonb_typeof(content) = 'object'),
    created_by text        NOT NULL CHECK (length(created_by) BETWEEN 1 AND 255),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, id, version),
    FOREIGN KEY (kind, id) REFERENCES data.definitions (kind, id)
);

CREATE TABLE data.definition_refs (
    kind        text    NOT NULL,
    id          text    NOT NULL,
    version     integer NOT NULL,
    ref_kind    text    NOT NULL,
    ref_id      text    NOT NULL,
    ref_version integer NOT NULL,
    PRIMARY KEY (kind, id, version, ref_kind, ref_id),
    FOREIGN KEY (kind, id, version) REFERENCES data.definition_versions (kind, id, version),
    FOREIGN KEY (ref_kind, ref_id, ref_version)
        REFERENCES data.definition_versions (kind, id, version),
    CHECK ((kind = 'metric' AND ref_kind = 'dataset') OR (kind = 'analysis' AND ref_kind = 'metric'))
);
CREATE INDEX definition_refs_target ON data.definition_refs (ref_kind, ref_id, ref_version);

CREATE FUNCTION data.keep_definition_versions() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'definition versions are never deleted'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status') THEN
        RAISE EXCEPTION 'a definition version is unchangeable except for its review status'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER definition_versions_unchangeable
    BEFORE UPDATE OR DELETE ON data.definition_versions
    FOR EACH ROW EXECUTE FUNCTION data.keep_definition_versions();

CREATE FUNCTION data.keep_definition_refs() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'references of a definition version are unchangeable'
        USING ERRCODE = 'restrict_violation';
END
$$;

CREATE TRIGGER definition_refs_unchangeable
    BEFORE UPDATE OR DELETE ON data.definition_refs
    FOR EACH ROW EXECUTE FUNCTION data.keep_definition_refs();
