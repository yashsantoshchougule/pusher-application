import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { setTimeout as pause } from 'node:timers/promises';

const root = fileURLToPath(new URL('../..', import.meta.url));
const client = fileURLToPath(new URL('..', import.meta.url));
const offline = process.argv.includes('--offline');
const appWindow = process.argv.includes('--app');
const apiPort = Number(process.env.PUSHER_DEV_BACKEND_PORT || 8000);
const webPort = Number(process.env.PUSHER_DEV_FRONTEND_PORT || 3000);
if (![apiPort, webPort].every(port => Number.isInteger(port) && port >= 1024 && port <= 65535) || apiPort === webPort) {
  throw new Error('Set distinct developer ports from 1024 through 65535.');
}
const webOrigin = `http://127.0.0.1:${webPort}`;
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const python = join(root, '.venv', ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']));
const vite = join(client, 'node_modules', 'vite', 'bin', 'vite.js');
if (!existsSync(python) || !existsSync(vite)) {
  throw new Error('Install local dependencies with uv sync --locked and npm ci --prefix frontend.');
}
const browser = appWindow && [process.env.ProgramFiles, process.env['ProgramFiles(x86)'], process.env.LOCALAPPDATA]
  .filter(Boolean)
  .flatMap(folder => [join(folder, 'Google', 'Chrome', 'Application', 'chrome.exe'), join(folder, 'Microsoft', 'Edge', 'Application', 'msedge.exe')])
  .find(existsSync);
if (appWindow && !browser) throw new Error('The app window requires Chrome or Edge for Windows.');
const children = [];
let stopping = false;

function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  process.exitCode = code;
  for (const child of children) {
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM');
  }
}

function launch(command, args, cwd, env) {
  const child = spawn(command, args, { cwd, env: { ...process.env, ...env }, stdio: 'inherit', windowsHide: true });
  children.push(child);
  child.on('error', error => { console.error(error.message); stop(1); });
  child.on('exit', code => stop(code ?? 1));
}

process.on('SIGINT', () => stop());
process.on('SIGTERM', () => stop());
if (process.connected) process.on('disconnect', () => stop());
launch(python, ['-m', 'backend.main'], root, {
  HOST: '127.0.0.1',
  PORT: String(apiPort),
  ALLOWED_ORIGINS: JSON.stringify([webOrigin]),
  PUSHER_REQUIRE_POSTGRES: String(!offline),
  ...(offline ? { PUSHER_MODE: 'local_dev', PUSHER_OFFLINE_DEV: 'true', DATABASE_URL: '', SUPABASE_URL: '', SUPABASE_JWKS_URL: '', SUPABASE_PUBLISHABLE_KEY: '', SUPABASE_SECRET_KEY: '', SUPABASE_JWT_SECRET: '' } : {}),
});
launch(process.execPath, [vite, '--host', '127.0.0.1', '--port', String(webPort), '--strictPort'], client, {
  PUSHER_DEV_API_ORIGIN: apiOrigin,
  ...(offline ? { VITE_SUPABASE_URL: '', VITE_SUPABASE_ANON_KEY: '' } : {}),
});
console.log(`Pusher console starts at ${webOrigin}${offline ? ' (offline sandbox)' : ''}.`);

if (browser) {
  const deadline = Date.now() + 20_000;
  while (!stopping && Date.now() < deadline) {
    const timeout = AbortSignal.timeout(1000);
    const readiness = await fetch(`${apiOrigin}/healthz`, { signal: timeout }).catch(() => null);
    const manifest = readiness?.ok && await fetch(`${webOrigin}/pusher.webmanifest`, { signal: timeout }).catch(() => null);
    if (manifest?.ok && (await manifest.json().catch(() => null))?.display === 'standalone' && !stopping) {
      const window = spawn(browser, [`--app=${webOrigin}`, `--user-data-dir=${join(client, '.pusher-app-profile')}`, '--no-first-run'], { stdio: 'ignore' });
      window.on('error', error => { console.error(error.message); stop(1); });
      window.unref();
      break;
    }
    await pause(300);
  }
  if (!stopping && Date.now() >= deadline) {
    console.error('Pusher did not become ready for the app window.');
    stop(1);
  }
}
