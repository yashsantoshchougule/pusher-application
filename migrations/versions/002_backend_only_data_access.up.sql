-- The control-plane database role is the migration owner. Client sessions use
-- Supabase Auth and access application data through FastAPI.
DO $$
DECLARE
    grantee text;
    app_tables constant text := 'user_profiles, active_target_state, guard_generation_log, issued_guards, revoked_guard_ids, traffic_config, journey_configs, journey_steps, test_runs, failed_persistence_dlq, schema_migrations';
    app_sequences constant text := 'guard_generation_log_id_seq, failed_persistence_dlq_id_seq';
BEGIN
    EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE %s FROM PUBLIC', app_tables);
    EXECUTE format('REVOKE ALL PRIVILEGES ON SEQUENCE %s FROM PUBLIC', app_sequences);
    FOR grantee IN
        SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')
    LOOP
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE %s FROM %I', app_tables, grantee);
        EXECUTE format('REVOKE ALL PRIVILEGES ON SEQUENCE %s FROM %I', app_sequences, grantee);
    END LOOP;
END $$;

ALTER TABLE revoked_guard_ids ENABLE ROW LEVEL SECURITY;
ALTER TABLE failed_persistence_dlq ENABLE ROW LEVEL SECURITY;
ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY;
