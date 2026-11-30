-- Metric requests of the task source "Meine Aufgaben" (DAT-01, PLT-81; d&a 1.10, 1.16, RE-53).
--
-- data.metric_requests  a person's request for a metric that does not exist yet, made in
--                       step 3 of a project; at most one open request per project. It ends
--                       once: "angelegt" with the metric created for it, or "abgelehnt"
--                       with a reason. No question text: the project holds it.
-- data.projects         gains the metric that step 3 preselects after a request ended.
--
-- Deleting a project deletes its requests (personal area, DAT-37).

ALTER TABLE data.projects
    ADD COLUMN preselected_metric text CHECK (preselected_metric ~ '^[a-z0-9-]{1,64}$');

CREATE TABLE data.metric_requests (
    id                text        PRIMARY KEY CHECK (id ~ '^req-[0-9a-f]{16}$'),
    project_id        text        NOT NULL REFERENCES data.projects (id) ON DELETE CASCADE,
    requester_sub     text        NOT NULL CHECK (length(requester_sub) BETWEEN 1 AND 255),
    requester_name    text        CHECK (length(requester_name) BETWEEN 1 AND 200),
    dataset_kind      text        NOT NULL DEFAULT 'dataset' CHECK (dataset_kind = 'dataset'),
    dataset_id        text        NOT NULL,
    metric_kind       text        NOT NULL DEFAULT 'metric' CHECK (metric_kind = 'metric'),
    metric_id         text,
    state             text        NOT NULL DEFAULT 'offen'
                      CHECK (state IN ('offen', 'angelegt', 'abgelehnt')),
    reason            text        CHECK (length(reason) BETWEEN 1 AND 200),
    created_metric_id text,
    closed_by         text        CHECK (length(closed_by) BETWEEN 1 AND 255),
    closed_by_name    text        CHECK (length(closed_by_name) BETWEEN 1 AND 200),
    created_at        timestamptz NOT NULL DEFAULT now(),
    closed_at         timestamptz,
    FOREIGN KEY (dataset_kind, dataset_id) REFERENCES data.definitions (kind, id),
    FOREIGN KEY (metric_kind, metric_id) REFERENCES data.definitions (kind, id),
    FOREIGN KEY (metric_kind, created_metric_id) REFERENCES data.definitions (kind, id),
    CHECK ((state = 'offen') = (closed_at IS NULL) AND (closed_at IS NULL) = (closed_by IS NULL)),
    CHECK ((state = 'abgelehnt') = (reason IS NOT NULL)),
    CHECK ((state = 'angelegt') = (created_metric_id IS NOT NULL))
);
CREATE UNIQUE INDEX metric_requests_one_open ON data.metric_requests (project_id)
    WHERE state = 'offen';
CREATE INDEX metric_requests_requester ON data.metric_requests (requester_sub);

-- A request ends once; nothing else of it changes.
CREATE FUNCTION data.keep_metric_requests() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.state <> 'offen'
        OR (to_jsonb(NEW) - ARRAY['state', 'reason', 'created_metric_id', 'closed_by',
                                  'closed_by_name', 'closed_at'])
           IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['state', 'reason', 'created_metric_id', 'closed_by',
                                  'closed_by_name', 'closed_at'])
    THEN
        RAISE EXCEPTION 'a metric request ends once and keeps what was asked'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER metric_requests_kept
    BEFORE UPDATE ON data.metric_requests
    FOR EACH ROW EXECUTE FUNCTION data.keep_metric_requests();
