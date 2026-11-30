-- Outbox of the audit (DAT-25, PLT-19, GV-01; ADR 0024; kit contract audit.md)
-- and the database role the service works with (DAT-25-A3, PLT-19-A6).
--
-- data.audit_outbox_state  one row: the gapless counter source_seq of the writer
-- data.audit_outbox        papaia.audit/1 rows waiting for delivery to papaia-audit
--
-- The two tables are the kit's outbox (outbox_ddl("postgres")) in the schema
-- data. Every query of a source, every write and every refusal leaves one row
-- here; a row holds identifiers only, never content or a token. papaia-audit
-- is the store that keeps and serves the rows; this is the way there.
--
-- Two roles. The owner of the schema (DATA_DB_USER, the superuser the image
-- creates) runs this file and every other migration and nothing else. The
-- service works as data_service, created here: no superuser, no owner of a
-- table, member of no role (the start resets its attributes and password and
-- refuses a membership, papaia_data.db.roles). It reads and writes the tables
-- of Data. On the outbox it may append rows and read them, count the counter
-- up by one and release the front row after papaia-audit acknowledged it,
-- through data.release_audit_row. It has no right to change, delete or empty
-- the outbox, to set the counter back, or to switch the triggers off: SET
-- session_replication_role needs a superuser, DISABLE TRIGGER and DROP
-- TRIGGER need the owner.
--
-- The triggers hold for the owner as well, as a second line: a row is never
-- changed, the tables are never emptied, a row leaves only from the front and
-- one statement removes at most one row. The owner is the operator's role and
-- can switch them off; what it changes is found by the hash chain of
-- papaia-audit (PLT-19-A6). A front row removed before delivery leaves a gap
-- in source_seq that papaia-audit refuses (audit.source_seq_gap) and reports.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'data_service') THEN
        CREATE ROLE data_service WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
            NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS data.audit_outbox_state ( id smallint PRIMARY KEY CHECK (id = 1), last_source_seq bigint NOT NULL CHECK (last_source_seq >= 0));

INSERT INTO data.audit_outbox_state (id, last_source_seq) VALUES (1, 0) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS data.audit_outbox ( source_seq bigint PRIMARY KEY CHECK (source_seq >= 1), created_at text NOT NULL, body text NOT NULL);

CREATE FUNCTION data.keep_audit_outbox() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'audit rows are never changed'
            USING ERRCODE = 'restrict_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM data.audit_outbox WHERE source_seq < OLD.source_seq) THEN
        RAISE EXCEPTION 'audit rows leave the outbox in order, oldest first'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN OLD;
END
$$;

CREATE TRIGGER audit_outbox_kept
    BEFORE UPDATE OR DELETE ON data.audit_outbox
    FOR EACH ROW EXECUTE FUNCTION data.keep_audit_outbox();

CREATE FUNCTION data.keep_audit_counter() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE'
        OR NEW.id IS DISTINCT FROM OLD.id
        OR NEW.last_source_seq IS DISTINCT FROM OLD.last_source_seq + 1
    THEN
        RAISE EXCEPTION 'the audit counter only counts up'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER audit_outbox_state_kept
    BEFORE UPDATE OR DELETE ON data.audit_outbox_state
    FOR EACH ROW EXECUTE FUNCTION data.keep_audit_counter();

CREATE FUNCTION data.refuse_audit_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the audit outbox is never emptied'
        USING ERRCODE = 'restrict_violation';
END
$$;

CREATE TRIGGER audit_outbox_not_truncated
    BEFORE TRUNCATE ON data.audit_outbox
    FOR EACH STATEMENT EXECUTE FUNCTION data.refuse_audit_truncate();

CREATE TRIGGER audit_outbox_state_not_truncated
    BEFORE TRUNCATE ON data.audit_outbox_state
    FOR EACH STATEMENT EXECUTE FUNCTION data.refuse_audit_truncate();

CREATE FUNCTION data.one_audit_row_per_statement() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT count(*) FROM gone) > 1 THEN
        RAISE EXCEPTION 'audit rows leave the outbox one row per statement'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NULL;
END
$$;

CREATE TRIGGER audit_outbox_one_row
    AFTER DELETE ON data.audit_outbox
    REFERENCING OLD TABLE AS gone
    FOR EACH STATEMENT EXECUTE FUNCTION data.one_audit_row_per_statement();

-- The only way a row leaves for the service role: the delivered front row.
-- Runs with the owner's rights; the row trigger refuses any other row.
CREATE FUNCTION data.release_audit_row(released bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    DELETE FROM data.audit_outbox WHERE source_seq = released;
END
$$;

REVOKE ALL ON FUNCTION data.release_audit_row(bigint) FROM PUBLIC;

-- Rights of the service role. The tables of Data: read and write, today and
-- for every table a later migration of the owner creates. The bookkeeping of
-- the migrations and the outbox: only what is named here.
GRANT USAGE ON SCHEMA data TO data_service;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA data TO data_service;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA data TO data_service;
ALTER DEFAULT PRIVILEGES IN SCHEMA data
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO data_service;
ALTER DEFAULT PRIVILEGES IN SCHEMA data
    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO data_service;

REVOKE ALL ON data.schema_migrations FROM data_service;
REVOKE ALL ON data.audit_outbox, data.audit_outbox_state FROM data_service;
GRANT SELECT, INSERT ON data.audit_outbox TO data_service;
GRANT SELECT ON data.audit_outbox_state TO data_service;
GRANT UPDATE (last_source_seq) ON data.audit_outbox_state TO data_service;
GRANT EXECUTE ON FUNCTION data.release_audit_row(bigint) TO data_service;
