-- Migration: rename skill.metadata -> skill.metadata_json
-- Execute this against your Postgres database if you previously had a
-- column named `metadata` in the `skill` table.
-- Example (replace host/port/user/db as needed):
-- PGPASSWORD=atlas psql -h localhost -p 5434 -U atlas -d atlas_memory -f scripts/migrate_skill_metadata.sql

ALTER TABLE skill RENAME COLUMN metadata TO metadata_json;

-- After running, restart the Atlas web server so the new column name is used.
