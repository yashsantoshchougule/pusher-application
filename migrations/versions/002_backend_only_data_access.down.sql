-- Roll back the additional RLS settings. Keep the least-privilege ACLs:
-- the previous grants depend on the instance and can expose control-plane data.
ALTER TABLE revoked_guard_ids DISABLE ROW LEVEL SECURITY;
ALTER TABLE failed_persistence_dlq DISABLE ROW LEVEL SECURITY;
ALTER TABLE schema_migrations DISABLE ROW LEVEL SECURITY;
