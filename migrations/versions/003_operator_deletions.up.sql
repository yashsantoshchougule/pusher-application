CREATE TABLE IF NOT EXISTS operator_deletions (
    owner_digest TEXT PRIMARY KEY,
    completed BOOLEAN NOT NULL DEFAULT FALSE
);

ALTER TABLE operator_deletions ENABLE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE operator_deletions FROM PUBLIC;
DO $$
DECLARE
    grantee text;
BEGIN
    FOR grantee IN
        SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')
    LOOP
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE operator_deletions FROM %I', grantee);
    END LOOP;
END $$;
