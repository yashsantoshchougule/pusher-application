import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import { PGlite } from "../.audit-tools/node_modules/@electric-sql/pglite/dist/index.js";

const migrations = new URL("../../../migrations/versions/", import.meta.url);
const migration = async (name) => readFile(new URL(name + ".sql", migrations), "utf8");
const migrationFiles = await readdir(migrations);
const versions = migrationFiles.filter(name => name.endsWith(".up.sql")).sort().map(name => name.slice(0, -7));
for (const version of versions) assert.ok(migrationFiles.includes(version + ".down.sql"), version);
const tables = [
  "user_profiles", "active_target_state", "guard_generation_log", "issued_guards",
  "revoked_guard_ids", "traffic_config", "journey_configs", "journey_steps",
  "test_runs", "failed_persistence_dlq", "schema_migrations",
];
const internalTables = ["revoked_guard_ids", "failed_persistence_dlq", "schema_migrations"];
const roles = ["anon", "authenticated", "service_role"];
const database = new PGlite();
try {
  await database.exec(`
    CREATE ROLE anon;
    CREATE ROLE authenticated;
    CREATE ROLE service_role BYPASSRLS;
    CREATE SCHEMA auth;
    CREATE FUNCTION auth.uid() RETURNS UUID LANGUAGE SQL AS $$ SELECT NULL::uuid $$;
    ALTER DEFAULT PRIVILEGES GRANT ALL ON TABLES TO anon, authenticated, service_role;
    ALTER DEFAULT PRIVILEGES GRANT ALL ON SEQUENCES TO anon, authenticated, service_role;
    CREATE TABLE schema_migrations (version TEXT PRIMARY KEY);
    CREATE TABLE unrelated (id int);
  `);
  await database.exec(await migration("001_initial_schema.up"));
  const baseline = await database.query("SELECT has_table_privilege('anon', 'failed_persistence_dlq', 'SELECT') AS allowed");
  assert.equal(baseline.rows[0].allowed, true);
  await database.exec(await migration("002_backend_only_data_access.up"));

  for (const role of roles) {
    for (const table of tables) {
      for (const privilege of ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"]) {
        const { rows } = await database.query("SELECT has_table_privilege($1, $2, $3) AS allowed", [role, table, privilege]);
        assert.equal(rows[0].allowed, false, `${role} ${table} ${privilege}`);
      }
    }
    for (const seq of ["guard_generation_log_id_seq", "failed_persistence_dlq_id_seq"]) {
      const { rows } = await database.query("SELECT has_sequence_privilege($1, $2, 'USAGE, SELECT, UPDATE') AS allowed", [role, seq]);
      assert.equal(rows[0].allowed, false);
    }
  }
  const flags = await database.query("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY($1)", [tables]);
  assert.equal(flags.rows.length, tables.length);
  assert.ok(flags.rows.every((row) => row.relrowsecurity));
  await database.exec("INSERT INTO schema_migrations VALUES ('002');");
  const unrelated = await database.query("SELECT has_table_privilege('anon', 'unrelated', 'SELECT') AS allowed");
  assert.equal(unrelated.rows[0].allowed, true);
  await database.exec(await migration("002_backend_only_data_access.down"));
  const rollback = await database.query("SELECT relrowsecurity FROM pg_class WHERE relname = ANY($1)", [internalTables]);
  assert.equal(rollback.rows.length, internalTables.length);
  assert.ok(rollback.rows.every((row) => !row.relrowsecurity));
  const revoked = await database.query("SELECT has_table_privilege('anon', 'failed_persistence_dlq', 'SELECT') AS allowed");
  assert.equal(revoked.rows[0].allowed, false);
  await database.exec(await migration("002_backend_only_data_access.up"));
  await database.exec(await migration("003_operator_deletions.up"));
  for (const role of roles) {
    const { rows } = await database.query(
      "SELECT has_table_privilege($1, 'operator_deletions', 'SELECT, INSERT, UPDATE, DELETE') AS allowed",
      [role],
    );
    assert.equal(rows[0].allowed, false);
  }
  await database.exec(await migration("003_operator_deletions.down"));
  assert.equal((await database.query("SELECT to_regclass('operator_deletions') AS name")).rows[0].name, null);
  await database.exec(await migration("004_last_revoked_guard.up"));

  const repository = await readFile(new URL("../../../backend/core/database.py", import.meta.url), "utf8");
  const claimGuard = repository.match(/INSERT INTO issued_guards .*?RETURNING guard_id;/s)[0];
  const verifyGuard = repository.match(/_VERIFY_CURRENT_GUARD = """(.*?)"""/s)[1];
  const clearGuard = repository.match(/_CLEAR_CURRENT_GUARD = """(.*?)"""/s)[1];
  await database.exec(`
    INSERT INTO user_profiles (user_id, user_key, email) VALUES ('fixture', 'fixture', 'test@example.invalid');
    INSERT INTO active_target_state (user_id, guard_id, expires_at, active_guard_active, project_name)
    VALUES ('fixture', 'guard-a', 200, TRUE, 'Current name');
  `);
  const guard = ["guard-a", "fixture", 100, 200];
  assert.equal((await database.query(claimGuard, guard)).rows.length, 1);
  assert.equal((await database.query(claimGuard, guard)).rows.length, 0);
  const proof = ["https://example.invalid", false, "fixture-host", "fixture", "guard-a", 150];
  assert.equal((await database.query(verifyGuard, proof)).rows.length, 1);
  await database.query(clearGuard, ["fixture", "fixture", "other-guard"]);
  await database.query(clearGuard, ["fixture", "other-owner", "guard-a"]);
  const state = () => database.query("SELECT guard_id, last_revoked_guard_id, project_name FROM active_target_state WHERE user_id = 'fixture'");
  assert.deepEqual((await state()).rows, [{ guard_id: "guard-a", last_revoked_guard_id: null, project_name: "Current name" }]);
  await database.query(clearGuard, ["fixture", "fixture", "guard-a"]);
  assert.deepEqual((await state()).rows, [{ guard_id: null, last_revoked_guard_id: "guard-a", project_name: "Current name" }]);
  assert.equal((await database.query(verifyGuard, proof)).rows.length, 0);

  const later = versions.filter(version => version > "004_last_revoked_guard");
  const quotaMigration = "009_load_test_starts";
  for (const version of later) {
    if (version === quotaMigration) {
      await database.exec(`
        INSERT INTO test_runs (run_id, user_id, timestamp, target_url, guard_id, mode,
            target_vus, peak_vus, duration_sec, elapsed_sec, peak_rps, avg_rps,
            p95_ms, error_pct, total_requests, status_2xx, status_429, status_5xx,
            bytes_discarded_mb, ram_mb, verdict, status_label, knee_vus, knee_rps,
            knee_p95_ms, bottleneck_summary, started_at, created_at, deleted_at)
        SELECT run_id, 'fixture', '', 'https://example.invalid', 'guard-a', 'step_ramp',
            1, 1, 5, 5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 'PASSED', 'PASSED', 0, 0, 0, '',
            NOW() - run_age, EXTRACT(EPOCH FROM NOW()), NOW()
        FROM (VALUES ('recent-run', INTERVAL '1 hour'), ('old-run', INTERVAL '25 hours')) AS runs(run_id, run_age);
      `);
    }
    await database.exec(await migration(version + ".up"));
  }
  const quotaHistory = await database.query("SELECT run_id FROM load_test_starts WHERE user_id = 'fixture'");
  assert.deepEqual(quotaHistory.rows, [{ run_id: "recent-run" }]);
  const upgraded = await database.query(`
    SELECT profile.contact_email, traffic.browser_simulation, traffic.p95_warn_only
    FROM user_profiles AS profile LEFT JOIN traffic_config AS traffic USING (user_id)
    WHERE profile.user_id = 'fixture'
  `);
  assert.equal(upgraded.rows[0].contact_email, "");
  const schema = await database.query(`
    SELECT table_name, column_name, column_default FROM information_schema.columns
    WHERE table_schema = 'public' AND (table_name, column_name) IN (
      ('traffic_config', 'browser_simulation'), ('traffic_config', 'p95_warn_only'),
      ('test_runs', 'p95_sla_exceeded')
    )
  `);
  assert.equal(schema.rows.length, 3);
  const protectedTables = await database.query(`
    SELECT c.relname, c.relrowsecurity FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'unrelated'
  `);
  for (const { relname, relrowsecurity } of protectedTables.rows) {
    assert.ok(relrowsecurity, relname);
    for (const role of roles) {
      const { rows } = await database.query(
        "SELECT has_table_privilege($1, $2, 'SELECT,INSERT,UPDATE,DELETE') AS allowed",
        [role, relname],
      );
      assert.equal(rows[0].allowed, false, `${role} ${relname}`);
    }
  }
  for (const version of [...later].reverse()) await database.exec(await migration(version + ".down"));
  await assert.rejects(() => database.query("SELECT contact_email FROM user_profiles"), { code: "42703" });
  for (const version of later) await database.exec(await migration(version + ".up"));
  assert.equal((await database.query("SELECT contact_email FROM user_profiles")).rows[0].contact_email, "");
  for (const version of [...later].reverse()) await database.exec(await migration(version + ".down"));
  await database.exec(await migration("004_last_revoked_guard.down"));
  await assert.rejects(state, { code: "42703" });
  console.log(`PGlite checked ${versions.length} paired migrations, role privileges, ownership, and rollback.`);
  console.log("PostgreSQL Guard reservation and conditional state writes verified.");
} finally {
  await database.close();
}
