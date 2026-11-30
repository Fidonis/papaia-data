-- Synthetic rows of the test stack (F-D18), loaded from the data files that
-- scripts/demo_data.py writes with a fixed seed (UTF-16, tab separated).
-- Loads once: the same data again changes nothing; a database that holds
-- other data stops with error 50001 and has to be reset.
-- sqlcmd -v SEED_DIR=<folder of sqlserver/data in the container> -i seed.sql
SET NOCOUNT ON;
SET XACT_ABORT ON;
USE ShowroomErp;
GO
CREATE TABLE #stand (Digest char(64) NOT NULL, Startwert int NOT NULL);
BULK INSERT #stand FROM '$(SEED_DIR)/demo.SeedStand.tsv'
        WITH (DATAFILETYPE = 'widechar', FIELDTERMINATOR = '\t', ROWTERMINATOR = '\n');
IF EXISTS (SELECT 1 FROM demo.SeedStand s WHERE NOT EXISTS
           (SELECT 1 FROM #stand t WHERE t.Digest = s.Digest))
BEGIN
    THROW 50001, N'ShowroomErp holds another seed', 1;
END;
IF NOT EXISTS (SELECT 1 FROM demo.SeedStand)
BEGIN
    BEGIN TRANSACTION;
    BULK INSERT vertrieb.Regionen FROM '$(SEED_DIR)/vertrieb.Regionen.tsv'
        WITH (DATAFILETYPE = 'widechar', FIELDTERMINATOR = '\t', ROWTERMINATOR = '\n');
    BULK INSERT vertrieb.Kunden FROM '$(SEED_DIR)/vertrieb.Kunden.tsv'
        WITH (DATAFILETYPE = 'widechar', FIELDTERMINATOR = '\t', ROWTERMINATOR = '\n');
    BULK INSERT vertrieb.Auftraege FROM '$(SEED_DIR)/vertrieb.Auftraege.tsv'
        WITH (DATAFILETYPE = 'widechar', FIELDTERMINATOR = '\t', ROWTERMINATOR = '\n');
    BULK INSERT vertrieb.Kontakte FROM '$(SEED_DIR)/vertrieb.Kontakte.tsv'
        WITH (DATAFILETYPE = 'widechar', FIELDTERMINATOR = '\t', ROWTERMINATOR = '\n');
    BULK INSERT personal.Gehaelter FROM '$(SEED_DIR)/personal.Gehaelter.tsv'
        WITH (DATAFILETYPE = 'widechar', FIELDTERMINATOR = '\t', ROWTERMINATOR = '\n');
    INSERT INTO demo.SeedStand (Digest, Startwert) SELECT Digest, Startwert FROM #stand;
    COMMIT TRANSACTION;
END;
DROP TABLE #stand;
