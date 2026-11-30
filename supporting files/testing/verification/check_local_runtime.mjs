import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { createServer as createNetServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as pause } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../../..', import.meta.url));
const launcherScript = join(root, 'frontend', 'scripts', 'dev-full.mjs');

async function allocatePort() {
  const srv = createNetServer();
  srv.listen(0, '127.0.0.1');
  await new Promise(resolve => srv.once('listening', resolve));
  const { port } = srv.address();
  await new Promise(resolve => srv.close(resolve));
  return port;
}

function listenerProcess(port) {
  if (process.platform !== 'win32') return null;
  const ps = [
    `$c = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort ${port} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1`,
    'if (-not $c) { exit 2 }',
    '$p = Get-CimInstance Win32_Process -Filter "ProcessId = $($c.OwningProcess)"',
    '@{ pid = $c.OwningProcess; ip = $c.LocalAddress; port = $c.LocalPort; name = $p.Name; cmd = $p.CommandLine } | ConvertTo-Json -Compress',
  ].join('; ');
  const res = spawnSync('powershell.exe', ['-NoProfile', '-Command', ps], {
    encoding: 'utf8',
    windowsHide: true,
  });
  if (res.status !== 0 || !res.stdout.trim()) return null;
  return JSON.parse(res.stdout.trim());
}

// 1. Implicit --auto must fail closed even when DATABASE_URL is supplied.
const autoAttempt = spawnSync(process.execPath, [launcherScript, '--auto'], {
  cwd: root,
  env: { ...process.env, DATABASE_URL: 'postgresql://user:pass@hosted.example.invalid:5432/postgres' },
  encoding: 'utf8',
  windowsHide: true,
});
assert.notEqual(autoAttempt.status, 0);
assert.match(autoAttempt.stderr + autoAttempt.stdout, /Implicit --auto mode is disabled/i);

// 2. Vite dev proxy rejects non-loopback API origins cleanly.
const viteGuardAttempt = spawnSync(
  process.execPath,
  ['--input-type=module', '-e', "import('./frontend/vite.config.js')"],
  {
    cwd: root,
    env: { ...process.env, PUSHER_DEV_API_ORIGIN: 'https://hosted.example.invalid' },
    encoding: 'utf8',
    windowsHide: true,
  },
);
assert.notEqual(viteGuardAttempt.status, 0);
assert.match(viteGuardAttempt.stderr, /must point to loopback/i);

const localPort = await allocatePort();
const appDataDir = mkdtempSync(join(tmpdir(), 'ramppilot-local-check-'));
const dbPath = join(appDataDir, 'local_runtime.db');
const logPath = join(appDataDir, 'logs', 'launcher.log');
const localOrigin = `http://127.0.0.1:${localPort}`;

const launcher = spawn(process.execPath, [launcherScript, '--local', '--log'], {
  cwd: root,
  env: {
    ...process.env,
    PUSHER_LOCAL_PORT: String(localPort),
    PUSHER_APP_DATA_DIR: appDataDir,
    PUSHER_DB_PATH: dbPath,
    DATABASE_URL: 'postgresql://user:pass@hosted.example.invalid:5432/postgres',
  },
  stdio: ['ignore', 'pipe', 'pipe', 'ipc'],
  windowsHide: true,
});

let launcherOutput = '';
launcher.stdout.on('data', chunk => { launcherOutput += chunk.toString('utf8'); });
launcher.stderr.on('data', chunk => { launcherOutput += chunk.toString('utf8'); });

async function stopLauncher() {
  if (launcher.exitCode !== null || launcher.signalCode !== null) return;
  if (launcher.connected) launcher.disconnect();
  const exited = await Promise.race([
    new Promise(resolve => launcher.once('exit', () => resolve(true))),
    pause(5000).then(() => false),
  ]);
  if (!exited && launcher.pid) {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/PID', String(launcher.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
    } else {
      launcher.kill('SIGTERM');
    }
    await Promise.race([
      new Promise(resolve => launcher.once('exit', resolve)),
      pause(3000),
    ]);
  }
}

try {
  let healthResponse = null;
  const deadline = Date.now() + 45_000;
  while (Date.now() < deadline) {
    if (launcher.exitCode !== null) {
      throw new Error(`Local launcher exited early (${launcher.exitCode}):\n${launcherOutput}`);
    }
    try {
      const res = await fetch(`${localOrigin}/healthz`, { signal: AbortSignal.timeout(1000) });
      if (res.ok) {
        healthResponse = await res.json();
        break;
      }
    } catch {}
    await pause(250);
  }
  assert.ok(healthResponse, `Timed out waiting for ${localOrigin}/healthz\n${launcherOutput}`);
  assert.deepEqual(healthResponse, {
    status: 'alive',
    mode: 'local_app',
    runtime: 'local_pc',
    execution_location: 'local_pc',
  });

  const readyRes = await fetch(`${localOrigin}/readyz`, { signal: AbortSignal.timeout(2000) });
  assert.equal(readyRes.status, 200);
  const readyJson = await readyRes.json();
  assert.equal(readyJson.status, 'ready');
  assert.equal(readyJson.database, 'local_app_fixture');
  assert.equal(readyJson.execution_location, 'local_pc');
  assert.ok(existsSync(dbPath), 'Local fixture DB should be initialized inside appDataDir');

  const htmlRes = await fetch(`${localOrigin}/`, { signal: AbortSignal.timeout(2000) });
  assert.equal(htmlRes.status, 200);
  const html = await htmlRes.text();
  assert.match(html, /<div id="root"/);
  const csp = htmlRes.headers.get('content-security-policy') || '';
  assert.match(csp, /default-src 'self'/);
  assert.match(csp, new RegExp(`ws://127\\.0\\.0\\.1:${localPort}`));

  const scriptMatch = html.match(/src="(\/assets\/[^"]+\.js)"/);
  assert.ok(scriptMatch, 'Expected bundled JS asset script reference in compiled index.html');
  const assetRes = await fetch(`${localOrigin}${scriptMatch[1]}`, { signal: AbortSignal.timeout(2000) });
  assert.equal(assetRes.status, 200);

  const manifestRes = await fetch(`${localOrigin}/pusher.webmanifest`, { signal: AbortSignal.timeout(2000) });
  assert.equal(manifestRes.status, 200);
  assert.equal((await manifestRes.json()).display, 'standalone');

  const unauthMemory = await fetch(`${localOrigin}/api/system/memory`, { signal: AbortSignal.timeout(2000) });
  assert.equal(unauthMemory.status, 401);

  const limitsRes = await fetch(`${localOrigin}/api/system/limits`, { signal: AbortSignal.timeout(2000) });
  assert.equal(limitsRes.status, 200);
  const limitsJson = await limitsRes.json();
  assert.equal(limitsJson.execution_location, 'local_pc');
  assert.equal(limitsJson.source_label, 'This PC');

  const listener = listenerProcess(localPort);
  if (listener) {
    assert.equal(listener.ip, '127.0.0.1');
    assert.equal(listener.port, localPort);
    assert.match(listener.cmd, /backend\.main/);
  }

  // Second invocation reuses running loopback instance cleanly.
  const secondLaunch = spawnSync(process.execPath, [launcherScript, '--local'], {
    cwd: root,
    env: {
      ...process.env,
      PUSHER_LOCAL_PORT: String(localPort),
      PUSHER_APP_DATA_DIR: appDataDir,
      PUSHER_DB_PATH: dbPath,
    },
    encoding: 'utf8',
    windowsHide: true,
    timeout: 10_000,
  });
  assert.equal(secondLaunch.status, 0);
  assert.match(secondLaunch.stdout, /Reused running RampPilot \(local_app\) instance/);

  assert.ok(existsSync(logPath), 'Launcher log should be created under appDataDir');
  assert.match(readFileSync(logPath, 'utf8'), /Launcher invoked \(local_app\)/);

  if (listener) {
    process.kill(listener.pid, 'SIGTERM');
    let recovered = false;
    for (let attempt = 0; attempt < 30; attempt += 1) {
      await pause(350);
      if (!readFileSync(logPath, 'utf8').includes('Restarting on this PC (1/2)')) continue;
      const response = await fetch(`${localOrigin}/healthz`, { signal: AbortSignal.timeout(800) }).catch(() => null);
      if (response?.ok && (await response.json()).execution_location === 'local_pc') {
        recovered = true;
        break;
      }
    }
    assert.ok(recovered, 'The launcher should recover a stopped local backend');
    assert.notEqual(listenerProcess(localPort)?.pid, listener.pid);
  }

  console.log(`Verified RampPilot local_app launcher cleanly at ${localOrigin} (PID ${listener?.pid ?? 'n/a'}).`);
} finally {
  await stopLauncher();
  await pause(200);
  const lingering = listenerProcess(localPort);
  assert.equal(lingering, null, `Expected port ${localPort} listener to stop cleanly after launcher shutdown`);
  await assert.rejects(() => fetch(`${localOrigin}/healthz`, { signal: AbortSignal.timeout(500) }));
  rmSync(appDataDir, { recursive: true, force: true });
}
