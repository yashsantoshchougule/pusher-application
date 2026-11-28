-- Migration 001 (DOWN): Reversible rollback of Pusher Web Application initial schema

DROP TABLE IF EXISTS failed_persistence_dlq CASCADE;
DROP TABLE IF EXISTS test_runs CASCADE;
DROP TABLE IF EXISTS journey_steps CASCADE;
DROP TABLE IF EXISTS journey_configs CASCADE;
DROP TABLE IF EXISTS traffic_config CASCADE;
DROP TABLE IF EXISTS revoked_guard_ids CASCADE;
DROP TABLE IF EXISTS issued_guards CASCADE;
DROP TABLE IF EXISTS guard_generation_log CASCADE;
DROP TABLE IF EXISTS active_target_state CASCADE;
DROP TABLE IF EXISTS user_profiles CASCADE;
