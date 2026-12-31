-- Only digests and counts leave PostgreSQL. Include author operations, revocations,
-- all editions, queue receipts, application schema version and role boundaries.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SELECT format(
    'SELECT %L, count(*), encode(sha256(convert_to(coalesce(string_agg(h, '''' ORDER BY h), ''''), ''UTF8'')), ''hex'')
     FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text, ''UTF8'')), ''hex'') AS h FROM public.%I t) AS fingerprints',
    tablename, tablename
) FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename
\gexec
SELECT relname, relowner, relrowsecurity, relforcerowsecurity, relacl
FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r','S')
ORDER BY relname;
SELECT rolname, rolsuper, rolbypassrls, rolcanlogin, rolcreaterole, rolcreatedb
FROM pg_roles WHERE rolname LIKE 'snow\_%' ORDER BY rolname;
SELECT 'revoked', count(*) FROM book WHERE revoked;
SELECT 'history', count(*) FROM edition WHERE restored_from IS NOT NULL;
COMMIT;
