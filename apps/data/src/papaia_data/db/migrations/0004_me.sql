-- Personal-area module API (DAT-37, PLT-57; d&a 1.3, 1.16, D-08) and the projects it deletes.
--
-- data.projects          a person's project ("Vorhaben") with its question text; the guided
--                        dialog fills it, the person deletes it in the personal area
-- data.me_settings       values of a settings group of the personal area, per person
-- data.me_requests       the first answer of every write per person, route and idempotency
--                        key (kept 48 hours), so that a repeat does nothing twice
-- data.erasure_applied   the last seq of the erasure journal whose deletion this database
--                        holds; erasure-replay after a restore applies the entries after it
--
-- No content in me_requests: answers carry ids, counts and settings values only.

CREATE TABLE data.projects (
    id            text        PRIMARY KEY CHECK (id ~ '^[a-z0-9-]{1,64}$'),
    owner_sub     text        NOT NULL CHECK (length(owner_sub) BETWEEN 1 AND 255),
    title         text        NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    step          text        NOT NULL DEFAULT 'frage'
                  CHECK (step IN ('frage', 'datensatz', 'kennzahl', 'vorschau', 'bestaetigung',
                                  'uebergeben')),
    state         text        NOT NULL DEFAULT 'offen'
                  CHECK (state IN ('offen', 'wartet_auf_kennzahl', 'entwurf_in_studio',
                                   'wartet_auf_pruefung', 'geteilt')),
    question_text text        NOT NULL CHECK (length(question_text) <= 4000),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX projects_owner ON data.projects (owner_sub);

CREATE TABLE data.me_settings (
    sub        text        NOT NULL CHECK (length(sub) BETWEEN 1 AND 255),
    group_id   text        NOT NULL CHECK (group_id ~ '^[a-z][a-z0-9_]{0,63}$'),
    version    integer     NOT NULL CHECK (version >= 1),
    content    jsonb       NOT NULL CHECK (jsonb_typeof(content) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sub, group_id)
);

CREATE TABLE data.me_requests (
    sub         text        NOT NULL CHECK (length(sub) BETWEEN 1 AND 255),
    method      text        NOT NULL CHECK (method IN ('PUT', 'POST')),
    path        text        NOT NULL CHECK (length(path) BETWEEN 1 AND 200),
    key         text        NOT NULL CHECK (key ~ '^[0-9a-f-]{1,64}$'),
    fingerprint text        NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    status      integer     NOT NULL CHECK (status BETWEEN 200 AND 299),
    answer      jsonb       NOT NULL CHECK (jsonb_typeof(answer) = 'object'),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sub, method, path, key)
);
CREATE INDEX me_requests_created ON data.me_requests (created_at);

CREATE TABLE data.erasure_applied (
    module     text        PRIMARY KEY CHECK (module ~ '^[a-z][a-z0-9-]{0,39}$'),
    seq        bigint      NOT NULL CHECK (seq >= 1),
    applied_at timestamptz NOT NULL DEFAULT now()
);
