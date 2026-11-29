-- Runs once, the first time the Postgres container starts with an empty volume.
-- A login for the Postgres exporter. pg_monitor is Postgres's built-in role
-- for monitoring tools: it can read the statistics views (connections, locks,
-- activity of every database) but no table's data, and can change nothing.
-- This password is for local development only.

CREATE ROLE monitoring LOGIN PASSWORD 'monitoring';
GRANT pg_monitor TO monitoring;
