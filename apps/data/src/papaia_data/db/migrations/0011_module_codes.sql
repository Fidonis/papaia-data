-- Module codes of the kit release 0.1.0 (DAT-17; kit errors, CODE_PATTERN).
--
-- data.handovers.studio_code keeps a code only when the kit calls it well
-- formed (papaia_kit.errors.is_well_formed_code, handover/studio.py). The kit
-- release names the connection registry of the platform papaia-connect
-- (CONNECT-*, before CONNECTIONS-*) and adds papaia-work (WORK-*), so the
-- check of the column follows the kit's list of modules again; a code the kit
-- accepts is never refused by the database.

ALTER TABLE data.handovers
    DROP CONSTRAINT handovers_studio_code_check,
    ADD CONSTRAINT handovers_studio_code_check CHECK (
        length(studio_code) <= 64
        AND studio_code ~ '^(PK|FLOW|DATA|STUDIO|ASSIST|ME|CONNECT|WORK|MCP)(-[A-Z0-9]{1,24}){1,5}$'
    );
