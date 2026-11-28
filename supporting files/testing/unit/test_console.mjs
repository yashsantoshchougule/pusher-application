import test from 'node:test';
import assert from 'node:assert/strict';
import { acceptSnapshot, socketSettings } from '../../../frontend/src/lib/runMonitor.js';
import { clockLabel, cloneTrafficFields, recordPoint, targetDraftForStatus, trafficFields, trafficSchedule, virtualUserLimit } from '../../../frontend/src/lib/consoleState.js';
import { editableStep, retainRuntimeInputs, submittedStep } from '../../../frontend/src/lib/journeyInputs.js';

test('traffic previews use worker ceiling and ramp rules and Guard clocks show 48 hours', () => {
  const capacity = { step_ratios: [.2, .4, .6, .8, 1], step_min_seconds: 1, rush_warmup_seconds: 3, rush_warmup_ratio: .1, rush_warmup_min_vus: 10 };
  const config = { mode: 'step_ramp', virtual_users: 204, duration_sec: 180 };
  const phases = trafficSchedule(config, capacity);
  assert.deepEqual(phases.map(phase => phase.vus), [41, 82, 123, 164, 204]);
  assert.deepEqual(phases.map(phase => phase.end), [36, 72, 108, 144, 180]);
  const rush = trafficSchedule({ ...config, mode: 'capacity_rush' }, capacity);
  assert.equal(rush[0].vus, 21);
  assert.equal(rush[1].next, 204);
  assert.deepEqual(trafficSchedule({ ...config, duration_sec: 5.5 }, capacity), []);
  assert.equal(clockLabel(172800), '48:00:00');
  assert.equal(clockLabel(3600, false), '60:00');
});

test('secure telemetry uses the fixed bearer subprotocol and keeps tokens out of the URL', () => {
  const settings = socketSettings({ protocol: 'https:', host: 'console.example.invalid' }, 'fixture-token');
  assert.equal(settings.url, 'wss://console.example.invalid/api/load/ws');
  assert.deepEqual(settings.protocols, ['bearer', 'fixture-token']);
  assert.deepEqual(socketSettings({ protocol: 'http:', host: '127.0.0.1:3000' }, '').protocols, []);
});

test('telemetry ignores stale revisions and older runs', () => {
  const current = { run_id: 'new', status_revision: 2, started_at: 200 };
  assert.equal(acceptSnapshot(current, { ...current, status_revision: 1 }), current);
  assert.equal(acceptSnapshot(current, { run_id: 'old', status_revision: 20, started_at: 100 }), current);
  const done = { ...current, status_revision: 3, status: 'COMPLETED' };
  assert.equal(acceptSnapshot(current, done), done);
});

test('chart samples replace a duplicate second and stay bounded', () => {
  let points = [];
  for (let sec = 0; sec < 200; sec++) {
    points = recordPoint(points, { run_id: 'fixture', status: 'RUNNING', elapsed_sec: sec, current_rps: 1 });
  }
  assert.equal(points.length, 120);
  const latest = recordPoint(points, { run_id: 'fixture', status: 'RUNNING', elapsed_sec: 199.5, current_rps: 3 });
  assert.equal(latest.at(-1).rps, 3);
  assert.equal(latest.length, 120);
});

test('target queries and draft journey values stay available in the active tab', () => {
  assert.equal(targetDraftForStatus('https://example.invalid/?key=fixture', { target_url: 'https://example.invalid' }), 'https://example.invalid/?key=fixture');
  assert.equal(targetDraftForStatus('https://example.invalid/?key=fixture', { target_url: 'https://other.invalid' }), 'https://other.invalid');
  const step = editableStep({ path: '/health?q=fixture', body: '{"fixture":true}', headers: { Authorization: 'Bearer fixture' } });
  const submitted = submittedStep(step, 0);
  const restored = retainRuntimeInputs([{ path: '/health', headers: {}, requires_body: true }], [submitted]);
  assert.equal(restored[0].headers.Authorization, 'Bearer fixture');
  assert.equal(restored[0].path, '/health?q=fixture');
  assert.throws(() => submittedStep({ ...step, headersText: '[]' }, 0), /header values/);
});

test('traffic request sends numeric fields and only the persisted configuration', () => {
  const fields = trafficFields({
    mode: 'steady_crowd', virtual_users: '2', duration_sec: '5', ram_limit_mb: '51',
    max_error_pct: '5', p95_ceiling_ms: '1000', request_timeout_sec: '4.5', cache_bust: false, capacity: {},
  });
  assert.equal(fields.ram_limit_mb, 51);
  assert.equal(fields.request_timeout_sec, 4.5);
  assert.equal('capacity' in fields, false);
});

test('cloned settings fit the current RAM, tenant, duration and breaker limits', () => {
  const capacity = {
    base_engine_ram_mb: 50, ram_per_vu_mb: .2, max_ram_budget_mb: 4096, max_safe_ram_mb: 500,
    max_worker_vus: 7000, per_tenant_max_ram_mb: 250, per_tenant_max_vus: 800,
    max_error_pct_cap: 25, max_p95_ceiling_ms: 8000,
  };
  const staged = {
    capacity, mode: 'step_ramp', virtual_users: 100, duration_sec: 30, ram_limit_mb: 250,
    max_error_pct: 5, p95_ceiling_ms: 1500, request_timeout_sec: 5, cache_bust: true,
  };
  const draft = cloneTrafficFields(staged, {
    mode: 'legacy', virtual_users: 3000, ram_limit_mb: 2048, duration_sec: 86400, max_error_pct: 100, p95_ceiling_ms: 10000,
  });
  assert.equal(virtualUserLimit(capacity, 250), 800);
  assert.deepEqual(draft, {
    mode: 'step_ramp', ram_limit_mb: 250, virtual_users: 800, duration_sec: 3600,
    max_error_pct: 25, p95_ceiling_ms: 8000, request_timeout_sec: 5, cache_bust: true,
  });
});
