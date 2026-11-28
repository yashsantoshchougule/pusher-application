import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { setTimeout as pause } from 'node:timers/promises';

const root = new URL('../../../', import.meta.url);
const project = fileURLToPath(root);
const webPort = Number(process.env.PUSHER_DEV_FRONTEND_PORT || 31682);
const apiPort = Number(process.env.PUSHER_DEV_BACKEND_PORT || 31683);
const origin = `http://127.0.0.1:${webPort}`;
const db = fileURLToPath(new URL(`../operator-smoke-${randomUUID()}.sqlite`, import.meta.url));
const launcher = spawn(process.execPath, ['frontend/scripts/dev-full.mjs', '--offline'], {
  cwd: project, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe', 'ipc'],
  env: { ...process.env, PUSHER_DB_PATH: db, PUSHER_DEV_FRONTEND_PORT: String(webPort), PUSHER_DEV_BACKEND_PORT: String(apiPort) },
});
let output = '';
launcher.stdout.on('data', chunk => { output = (output + chunk).slice(-8000); });
launcher.stderr.on('data', chunk => { output = (output + chunk).slice(-8000); });

async function request(path, method = 'GET', body, expectedStatus = null) {
  const response = await fetch(origin + path, {
    method, signal: AbortSignal.timeout(4000),
    headers: { Origin: origin, 'X-Pusher-Device-ID': 'DEV-operator-console-smoke', 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (expectedStatus !== null) assert.equal(response.status, expectedStatus);
  else if (!response.ok) assert.fail(`${method} ${path} returned ${response.status}: ${await response.text()}`);
  return response;
}

try {
  let available = false;
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline && launcher.exitCode === null) {
    try {
      const health = await (await request('/healthz')).json();
      available = Boolean(health);
      break;
    } catch {
      await pause(250);
    }
  }
  assert.ok(available, 'Loopback application did not become ready');
  const auth = await (await request('/api/auth/health')).json();
  assert.equal(auth.supabase_connection.status, 'unconfigured');
  const profileUpdate = { full_name: 'Sandbox Operator', github_username: 'pusher-fixture' };
  await request('/api/profile', 'PUT', profileUpdate);
  const savedProfile = await (await request('/api/profile')).json();
  assert.equal(savedProfile.full_name, profileUpdate.full_name);
  assert.equal(savedProfile.github_username, profileUpdate.github_username);
  const manifest = await (await request('/pusher.webmanifest')).json();
  assert.equal(manifest.display, 'standalone');
  for (const icon of manifest.icons) assert.equal((await request(icon.src)).headers.get('Content-Type'), 'image/png');

  const status = await (await request('/api/target/status')).json();
  const target = { target_url: status.sandbox_url, is_sandbox: true };
  assert.equal((await (await request('/api/target/validate-url', 'POST', target)).json()).ready, true);
  const verification = await (await request('/api/target/verify', 'POST', target)).json();
  assert.equal(verification.is_verified, true);
  const profile = await (await request('/api/traffic/config', 'POST', {
    mode: 'steady_crowd', virtual_users: 1, duration_sec: 5, ram_limit_mb: 250, cache_bust: false,
  })).json();
  const defaults = await (await request('/api/journey/sandbox-defaults', 'POST')).json();
  const dryRun = await (await request('/api/journey/dry-run', 'POST', { ...target, steps: defaults.steps })).json();
  assert.equal(dryRun.passed, true);
  assert.equal(dryRun.steps.length, 3);

  const run = await (await request('/api/load/start', 'POST', {
    ...profile, ...target, guard_id: verification.guard_id, use_journey: true, steps: defaults.steps,
  })).json();
  let saved;
  for (let attempt = 0; attempt < 30; attempt += 1) {
    const current = await (await request('/api/load/status')).json();
    if (current.telemetry?.report_saved && current.telemetry.run_id === run.run_id) {
      saved = current.telemetry;
      break;
    }
    await pause(300);
  }
  assert.ok(saved, 'Run report was not saved');
  assert.equal(saved.effective_p95_ceiling_ms, profile.effective_p95_ceiling_ms);
  assert.equal(saved.is_sandbox, true);
  const history = await (await request('/api/history?limit=1')).json();
  assert.equal(history.runs[0].run_id, run.run_id);
  assert.equal(history.runs[0].verdict, 'PASSED');
  assert.ok(history.runs[0].capacity_reason);
  const report = await (await request(`/api/reports/${run.run_id}/export`)).json();
  assert.equal(report.ram_limit_mb, 250);
  assert.equal(report.target_vus, 1);
  assert.ok(report.total_requests > 0 && report.vu_progression.length > 0 && report.use_journey);
  const pdf = new Uint8Array(await (await request(`/api/reports/${run.run_id}/pdf`)).arrayBuffer());
  assert.equal(new TextDecoder().decode(pdf.slice(0, 5)), '%PDF-');
  await request('/api/journey/save', 'POST', { use_journey: true, steps: [] }, 400);
  const savedJourney = await (await request('/api/journey')).json();
  assert.equal(savedJourney.steps.length, 3);
  const reordered = [...savedJourney.steps].reverse().map(step => ({ ...step, requires_body: false }));
  await request('/api/journey/save', 'POST', { use_journey: false, steps: reordered });
  const afterReorder = await (await request('/api/journey')).json();
  assert.deepEqual(afterReorder.steps.map(step => step.name), reordered.map(step => step.name));
  assert.ok(afterReorder.steps.every(step => !step.requires_body && !step.body));
  console.log(`Local console smoke passed: ${dryRun.steps.length} steps, ${report.total_requests} sandbox requests, ${report.timeline_points.length} samples, JSON and PDF.`);
} catch (error) {
  console.error(output);
  throw error;
} finally {
  if (launcher.connected) launcher.disconnect();
}

