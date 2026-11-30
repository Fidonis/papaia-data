-- Limits and lock per source (DAT-22; d&a 1.7, F-D07; governance GV-14).
--
-- data.source_protection  one row per catalog id: row, time and concurrency
--                         limit, the lock (time, reason, person) and the last
--                         change. The bounds are the annex values: a limit may
--                         be tightened, never widened. No address and no
--                         credential of a source (DAT-06-A6).

CREATE TABLE data.source_protection (
    catalog_id  text        PRIMARY KEY
                CHECK (catalog_id ~ '^[a-z0-9][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)*$'
                       AND length(catalog_id) <= 128),
    max_rows    integer     NOT NULL CHECK (max_rows BETWEEN 1 AND 10000),
    timeout_s   integer     NOT NULL CHECK (timeout_s BETWEEN 1 AND 30),
    concurrent  integer     NOT NULL CHECK (concurrent BETWEEN 1 AND 4),
    locked_at   timestamptz,
    lock_reason text        CHECK (length(lock_reason) BETWEEN 1 AND 200),
    locked_by   text        CHECK (length(locked_by) BETWEEN 1 AND 255),
    changed_by  text        NOT NULL CHECK (length(changed_by) BETWEEN 1 AND 255),
    changed_at  timestamptz NOT NULL,
    CHECK ((locked_at IS NULL) = (lock_reason IS NULL)
           AND (locked_at IS NULL) = (locked_by IS NULL))
);
