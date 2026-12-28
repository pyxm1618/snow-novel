-- Run only via the database operator. No manuscript, query text or model response.
SELECT current_database(), pg_is_in_recovery(), current_setting('archive_mode');
SELECT version_num FROM alembic_version;
SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb,
       pg_has_role(oid,'snow_migrate','MEMBER') AS inherits_owner
  FROM pg_roles WHERE rolname IN ('snow_app','snow_queue');
SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
 WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
   AND relname NOT LIKE 'procrastinate_%'
   AND relname NOT IN ('login','account','alembic_version')
   AND (NOT relrowsecurity OR NOT relforcerowsecurity);
SELECT archived_count, last_archived_time, failed_count, last_failed_time FROM pg_stat_archiver;
SELECT queue, status, count(*), min(created_at) FROM job GROUP BY queue,status ORDER BY queue,status;
SELECT count(*) AS workers, max(last_heartbeat) AS latest FROM procrastinate_workers;
