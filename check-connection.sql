-- Open this file in MySQL Workbench using Lost-and-found-web-app.
-- This check reads server and schema metadata only.
SELECT DATABASE() AS selected_database,
       VERSION() AS mysql_version,
       CURRENT_USER() AS connected_as;

SELECT SCHEMA_NAME AS project_database
FROM information_schema.SCHEMATA
WHERE SCHEMA_NAME = 'lost_and_found';

-- Expected after 0002_chat_message: 7 project tables plus django_migrations.
SELECT COUNT(*) AS total_tables,
       SUM(TABLE_NAME <> 'django_migrations') AS project_tables
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = 'lost_and_found' AND TABLE_TYPE = 'BASE TABLE';

-- Expected: 75 columns across the seven project tables.
SELECT TABLE_NAME AS table_name, COUNT(*) AS column_count,
       MAX(CASE WHEN COLUMN_KEY = 'PRI' THEN COLUMN_NAME END) AS primary_key_column
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = 'lost_and_found' AND TABLE_NAME <> 'django_migrations'
GROUP BY TABLE_NAME
ORDER BY TABLE_NAME;

-- Expected: 18 relationships including HANDOVER.claim_id -> CLAIM.claim_id.
SELECT TABLE_NAME AS child_table, COLUMN_NAME AS child_column,
       REFERENCED_TABLE_NAME AS parent_table, REFERENCED_COLUMN_NAME AS parent_column
FROM information_schema.KEY_COLUMN_USAGE
WHERE TABLE_SCHEMA = 'lost_and_found' AND REFERENCED_TABLE_NAME IS NOT NULL
ORDER BY TABLE_NAME, COLUMN_NAME;
