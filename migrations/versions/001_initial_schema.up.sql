-- Migration 001 (UP): Multi-Tenant Cloud Schema for Pusher Web Application
-- Clauses covered: #1 Indexes, #3 Pooling, #4-#5 Migrations, #11 Unique, #12 FK, #13 Soft Deletes, #15 UTC, #25 DLQ, #54 No local password_hash

CREATE TABLE IF NOT EXISTS user_profiles (
    user_key TEXT PRIMARY KEY,
    user_id TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    role_title TEXT NOT NULL DEFAULT '',
    organization TEXT NOT NULL DEFAULT '',
    github_username TEXT NOT NULL DEFAULT '',
    avatar_url TEXT NOT NULL DEFAULT '',
    bio_notes TEXT NOT NULL DEFAULT '',
    default_ram_ceiling_mb INTEGER NOT NULL DEFAULT 500 CHECK (default_ram_ceiling_mb >= 51 AND default_ram_ceiling_mb <= 4096),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at TIMESTAMPTZ DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_profiles_email_active
    ON user_profiles (LOWER(email))
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS active_target_state (
    user_id TEXT PRIMARY KEY REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    target_url TEXT NOT NULL DEFAULT '',
    project_name TEXT NOT NULL DEFAULT '',
    requires_target_query BOOLEAN NOT NULL DEFAULT FALSE,
    is_sandbox BOOLEAN NOT NULL DEFAULT FALSE,
    guard_id TEXT DEFAULT NULL,
    handshake_secret TEXT DEFAULT NULL,
    expected_file_sha256 TEXT DEFAULT NULL,
    creator_device_hash TEXT DEFAULT NULL,
    bound_host_hash TEXT DEFAULT NULL,
    issued_at DOUBLE PRECISION DEFAULT NULL,
    expires_at DOUBLE PRECISION DEFAULT NULL,
    active_guard_active BOOLEAN NOT NULL DEFAULT FALSE,
    is_verified BOOLEAN NOT NULL DEFAULT FALSE,
    last_burn_reason TEXT DEFAULT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_active_target_expires
    ON active_target_state (user_id, expires_at);

CREATE TABLE IF NOT EXISTS guard_generation_log (
    id BIGSERIAL PRIMARY KEY,
    guard_id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    creator_device_hash TEXT NOT NULL,
    generated_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at TIMESTAMPTZ DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_guard_gen_user_time
    ON guard_generation_log (user_id, generated_at DESC)
    WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_guard_gen_device_time
    ON guard_generation_log (creator_device_hash, generated_at DESC)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS issued_guards (
    guard_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    issued_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Global permanent tombstone registry (intentionally retained independently of account deletion)
CREATE TABLE IF NOT EXISTS revoked_guard_ids (
    guard_id TEXT PRIMARY KEY,
    burn_reason TEXT NOT NULL,
    burned_at DOUBLE PRECISION NOT NULL,
    burned_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    creator_device_hash TEXT DEFAULT NULL,
    offending_device_hash TEXT DEFAULT NULL,
    bound_host_hash TEXT DEFAULT NULL,
    deleted_at TIMESTAMPTZ DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_revoked_guards_burned_at
    ON revoked_guard_ids (burned_at DESC);

CREATE TABLE IF NOT EXISTS traffic_config (
    user_id TEXT PRIMARY KEY REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    mode TEXT NOT NULL DEFAULT 'step_ramp',
    ram_limit_mb INTEGER NOT NULL DEFAULT 500 CHECK (ram_limit_mb >= 51 AND ram_limit_mb <= 4096),
    virtual_users INTEGER NOT NULL DEFAULT 100 CHECK (virtual_users >= 1),
    duration_sec INTEGER NOT NULL DEFAULT 30 CHECK (duration_sec >= 1 AND duration_sec <= 86400),
    max_error_pct DOUBLE PRECISION NOT NULL DEFAULT 5.0,
    p95_ceiling_ms DOUBLE PRECISION NOT NULL DEFAULT 1500.0,
    request_timeout_sec DOUBLE PRECISION NOT NULL DEFAULT 5.0 CHECK (request_timeout_sec >= 2.0 AND request_timeout_sec <= 10.0),
    cache_bust BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS journey_configs (
    user_id TEXT PRIMARY KEY REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    use_journey BOOLEAN NOT NULL DEFAULT FALSE,
    last_dry_run_json JSONB DEFAULT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS journey_steps (
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    step_id TEXT NOT NULL,
    step_order INTEGER NOT NULL,
    name TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    headers_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    expected_status INTEGER NOT NULL DEFAULT 200,
    extract_json_key TEXT NOT NULL DEFAULT '',
    runtime_fields_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (user_id, step_id)
);

CREATE INDEX IF NOT EXISTS idx_journey_steps_order
    ON journey_steps (user_id, step_order ASC);

CREATE TABLE IF NOT EXISTS test_runs (
    run_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    timestamp TEXT NOT NULL,
    target_url TEXT NOT NULL,
    project_name TEXT NOT NULL DEFAULT '',
    guard_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    target_vus INTEGER NOT NULL,
    peak_vus INTEGER NOT NULL,
    duration_sec INTEGER NOT NULL,
    elapsed_sec INTEGER NOT NULL,
    peak_rps INTEGER NOT NULL,
    avg_rps INTEGER NOT NULL,
    p95_ms DOUBLE PRECISION NOT NULL,
    error_pct DOUBLE PRECISION NOT NULL,
    total_requests INTEGER NOT NULL,
    status_2xx INTEGER NOT NULL,
    status_3xx INTEGER NOT NULL DEFAULT 0,
    status_4xx INTEGER NOT NULL DEFAULT 0,
    status_429 INTEGER NOT NULL,
    status_5xx INTEGER NOT NULL,
    status_other INTEGER NOT NULL DEFAULT 0,
    timeout_count INTEGER NOT NULL DEFAULT 0,
    network_error_count INTEGER NOT NULL DEFAULT 0,
    failed_requests INTEGER NOT NULL DEFAULT 0,
    p95_ceiling_ms DOUBLE PRECISION DEFAULT NULL,
    max_error_pct DOUBLE PRECISION DEFAULT NULL,
    effective_p95_ceiling_ms DOUBLE PRECISION DEFAULT NULL,
    effective_max_error_pct DOUBLE PRECISION DEFAULT NULL,
    ram_limit_mb INTEGER DEFAULT NULL,
    request_timeout_sec DOUBLE PRECISION DEFAULT NULL,
    cache_bust BOOLEAN DEFAULT NULL,
    use_journey BOOLEAN DEFAULT NULL,
    is_sandbox BOOLEAN DEFAULT NULL,
    bytes_discarded_mb DOUBLE PRECISION NOT NULL,
    cache_hit_count INTEGER NOT NULL DEFAULT 0,
    cache_hit_pct DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    cdn_cache_warning BOOLEAN NOT NULL DEFAULT FALSE,
    ram_mb DOUBLE PRECISION NOT NULL,
    verdict TEXT NOT NULL,
    status_label TEXT NOT NULL,
    knee_vus INTEGER NOT NULL,
    knee_rps INTEGER NOT NULL,
    knee_p95_ms DOUBLE PRECISION NOT NULL,
    bottleneck_summary TEXT NOT NULL,
    capacity_reason TEXT NOT NULL DEFAULT '',
    linear_range TEXT NOT NULL DEFAULT '',
    optimal_point TEXT NOT NULL DEFAULT '',
    cliff_point TEXT NOT NULL DEFAULT '',
    latency_breakdown_json JSONB DEFAULT NULL,
    steps_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    started_at TIMESTAMPTZ DEFAULT NULL,
    ended_at_iso TIMESTAMPTZ DEFAULT NULL,
    metrics_scope TEXT NOT NULL DEFAULT 'legacy_window',
    capacity_checked BOOLEAN NOT NULL DEFAULT FALSE,
    timeseries_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    step_metrics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    failure_breakdown_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    crash_summary_json JSONB DEFAULT NULL,
    timeline_points_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at DOUBLE PRECISION NOT NULL,
    created_at_utc TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at TIMESTAMPTZ DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_test_runs_owner_order
    ON test_runs (user_id, created_at DESC, run_id DESC)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS failed_persistence_dlq (
    id BIGSERIAL PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    user_id TEXT DEFAULT NULL,
    payload_json JSONB NOT NULL,
    error_message TEXT NOT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_retry_at TIMESTAMPTZ DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_dlq_pending
    ON failed_persistence_dlq (status, created_at ASC);

-- Enable Row-Level Security on multi-tenant operator tables when running on Supabase PostgreSQL
DO $$
DECLARE
    tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'user_profiles',
        'active_target_state',
        'guard_generation_log',
        'issued_guards',
        'traffic_config',
        'journey_configs',
        'journey_steps',
        'test_runs'
    ]
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY;', tbl);
        IF to_regprocedure('auth.uid()') IS NOT NULL THEN
            EXECUTE format('DROP POLICY IF EXISTS pusher_owner_isolation ON %I;', tbl);
            EXECUTE format(
                'CREATE POLICY pusher_owner_isolation ON %I USING (user_id = (''supabase:'' || auth.uid()::text)) WITH CHECK (user_id = (''supabase:'' || auth.uid()::text));',
                tbl
            );
        END IF;
    END LOOP;
END $$;
