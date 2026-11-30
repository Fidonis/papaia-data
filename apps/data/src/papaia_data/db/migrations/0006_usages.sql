-- Usages of metric versions in Studio dashboards (DAT-20, RE-52; d&a 1.11, modul-studio S-16).
--
-- data.usages  one row per app and metric: the metric version the app is bound
--              to, the app's owner, title and address in Studio, and the state
--              Studio reported (vorhaben.zustand, UXA-P04). Studio reports
--              creating, version changes, review and sharing; deleting the app
--              removes its rows.
--
-- A row names a stored metric version; the owner of a row never changes. The
-- service refuses to withdraw a metric version while a row names it.

CREATE TABLE data.usages (
    kind           text        NOT NULL DEFAULT 'metric' CHECK (kind = 'metric'),
    app_id         text        NOT NULL CHECK (app_id ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,199}$'),
    metric_id      text        NOT NULL,
    metric_version integer     NOT NULL,
    owner_sub      text        NOT NULL CHECK (length(owner_sub) BETWEEN 1 AND 255),
    title          text        NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
    url            text        NOT NULL CHECK (length(url) <= 2048 AND url LIKE 'https://%'),
    state          text        NOT NULL DEFAULT 'entwurf_in_studio'
                   CHECK (state IN ('entwurf_in_studio', 'wartet_auf_pruefung', 'geteilt')),
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_id, metric_id),
    FOREIGN KEY (kind, metric_id, metric_version)
        REFERENCES data.definition_versions (kind, id, version)
);
CREATE INDEX usages_metric ON data.usages (metric_id, metric_version);

CREATE FUNCTION data.keep_usage_owner() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.owner_sub IS DISTINCT FROM OLD.owner_sub OR NEW.app_id IS DISTINCT FROM OLD.app_id THEN
        RAISE EXCEPTION 'a usage keeps its app and its owner'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER usages_owner_kept
    BEFORE UPDATE ON data.usages
    FOR EACH ROW EXECUTE FUNCTION data.keep_usage_owner();
