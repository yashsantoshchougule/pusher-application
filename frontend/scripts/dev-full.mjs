import { spawn, spawnSync } from 'node:child_process';
import { appendFileSync, existsSync, mkdirSync, readdirSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as pause } from 'node:timers/promises';

const root = fileURLToPath(new URL('../..', import.meta.url));
const client = fileURLToPath(new URL('..', import.meta.url));
const localMode = process.argv.includes('--local');
const offlineFlag = process.argv.includes('--offline');
const devFlag = process.argv.includes('--dev');
const autoFlag = process.argv.includes('--auto');
const appWindow = process.argv.includes('--app');
const waitWindow = process.argv.includes('--wait-window');
const writeLog = process.argv.includes('--log');

if (autoFlag) {
  throw new Error('Implicit --auto mode is disabled. Use --local for RampPilot PC runtime, --dev for developer mode, or --offline for the local sandbox.');
}
if ((localMode && offlineFlag) || (localMode && devFlag) || (offlineFlag && devFlag)) {
  throw new Error('Specify only one explicit runtime mode: --local, --dev, or --offline.');
}

const offline = offlineFlag;
const runtimeMode = localMode ? 'local_app' : 'local_dev';

function resolveAppDataDir() {
  const override = process.env.PUSHER_APP_DATA_DIR?.trim();
  if (override) return resolve(override);
  if (process.platform === 'win32') {
    return join(process.env.LOCALAPPDATA || join(homedir(), 'AppData', 'Local'), 'RampPilot');
  }
  return join(process.env.XDG_DATA_HOME || join(homedir(), '.local', 'share'), 'RampPilot');
}

const appDataDir = localMode ? resolveAppDataDir() : join(client, '.pusher-app-profile');
const profileDir = localMode ? join(appDataDir, 'browser-profile') : join(client, '.pusher-app-profile');
const logPath = localMode ? join(appDataDir, 'logs', 'launcher.log') : join(profileDir, 'launcher.log');
const localDbPath = process.env.PUSHER_DB_PATH?.trim() || join(appDataDir, 'local_runtime.db');

if (writeLog) {
  mkdirSync(dirname(logPath), { recursive: true });
  appendFileSync(logPath, `[${new Date().toISOString()}] Launcher invoked (${runtimeMode})\n`, 'utf8');
}
function logLine(msg) {
  console.log(msg);
  if (writeLog) {
    try { appendFileSync(logPath, `[${new Date().toISOString()}] ${msg}\n`, 'utf8'); } catch {}
  }
}

const webPort = Number(
  localMode
    ? (process.env.PUSHER_LOCAL_PORT || process.env.PUSHER_DEV_FRONTEND_PORT || 3000)
    : (process.env.PUSHER_DEV_FRONTEND_PORT || 3000),
);
const apiPort = localMode ? webPort : Number(process.env.PUSHER_DEV_BACKEND_PORT || 8000);
if (
  !Number.isInteger(webPort) || webPort < 1024 || webPort > 65535
  || !Number.isInteger(apiPort) || apiPort < 1024 || apiPort > 65535
  || (!localMode && apiPort === webPort)
) {
  throw new Error(localMode
    ? 'Set a valid loopback port from 1024 through 65535.'
    : 'Set distinct developer ports from 1024 through 65535.');
}

const webOrigin = `http://127.0.0.1:${webPort}`;
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const python = join(root, '.venv', ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']));
const vite = join(client, 'node_modules', 'vite', 'bin', 'vite.js');
if (!existsSync(python) || (!localMode && !existsSync(vite))) {
  throw new Error('Install local dependencies with uv sync --locked and npm ci --prefix frontend.');
}

const singleWindow = localMode && appWindow && process.platform === 'win32';
if (singleWindow) {
  const focused = spawnSync(python, ['-m', 'desktop.app_window', '--focus-only', '--origin', webOrigin],
    { cwd: root, windowsHide: true });
  if (focused.status === 0) process.exit(0);
  if (focused.error || focused.status !== 1) {
    throw focused.error || new Error(focused.stderr.toString().trim() || 'RampPilot could not check for an open window.');
  }
}

const browser = appWindow && !singleWindow && [process.env.ProgramFiles, process.env['ProgramFiles(x86)'], process.env.LOCALAPPDATA]
  .filter(Boolean)
  .flatMap(folder => [join(folder, 'Google', 'Chrome', 'Application', 'chrome.exe'), join(folder, 'Microsoft', 'Edge', 'Application', 'msedge.exe')])
  .find(existsSync);
if (appWindow && !singleWindow && !browser) throw new Error('The app window requires Chrome or Edge for Windows.');

function newestMtimeMs(targetPath) {
  if (!existsSync(targetPath)) return 0;
  const stats = statSync(targetPath);
  if (!stats.isDirectory()) return stats.mtimeMs;
  let newest = stats.mtimeMs;
  for (const entry of readdirSync(targetPath, { withFileTypes: true })) {
    const childPath = join(targetPath, entry.name);
    if (entry.isDirectory()) newest = Math.max(newest, newestMtimeMs(childPath));
    else if (entry.isFile()) newest = Math.max(newest, statSync(childPath).mtimeMs);
  }
  return newest;
}

function ensureLocalBundle() {
  const distIndex = join(client, 'dist', 'index.html');
  const distMtime = existsSync(distIndex) ? statSync(distIndex).mtimeMs : 0;
  const sourceInputs = [
    join(client, 'index.html'),
    join(client, 'package.json'),
    join(client, 'vite.config.js'),
    join(client, 'tailwind.config.js'),
    join(client, 'postcss.config.js'),
    join(client, '.env'),
    join(client, '.env.local'),
    join(client, 'src'),
    join(client, 'public'),
  ];
  const latestSource = Math.max(...sourceInputs.map(newestMtimeMs));
  if (distMtime > 0 && distMtime >= latestSource) return;
  if (!existsSync(vite)) {
    throw new Error('Compiled frontend assets are missing and vite is unavailable to build them.');
  }
  logLine('Building bundled UI assets before launching local service...');
  const built = spawnSync(process.execPath, [vite, 'build'], {
    cwd: client,
    env: process.env,
    stdio: writeLog ? ['ignore', 'pipe', 'pipe'] : 'inherit',
    windowsHide: true,
  });
  if (writeLog) {
    if (built.stdout?.length) try { appendFileSync(logPath, built.stdout); } catch {}
    if (built.stderr?.length) try { appendFileSync(logPath, built.stderr); } catch {}
  }
  if (built.status !== 0) {
    throw new Error(`Bundled UI build failed (exit ${built.status ?? 1}).`);
  }
}

const children = [];
let windowLauncher;
let stopping = false;
let localRestartTimer;
let localRestarts = 0;

function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  clearTimeout(localRestartTimer);
  process.exitCode = code;
  windowLauncher?.kill();
  for (const child of children) {
    if (child.exitCode === null && child.signalCode === null) {
      if (process.platform === 'win32' && child.pid) {
        spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
      } else {
        child.kill('SIGTERM');
      }
    }
  }
}

async function inspectRunningInstance() {
  const timeout = AbortSignal.timeout(1000);
  const readiness = await fetch(`${apiOrigin}/healthz`, { signal: timeout }).catch(() => null);
  if (!readiness) return { active: false, matches: false };
  const health = readiness.ok ? await readiness.json().catch(() => null) : null;
  const manifestResp = await fetch(`${webOrigin}/pusher.webmanifest`, { signal: timeout }).catch(() => null);
  const manifest = manifestResp?.ok ? await manifestResp.json().catch(() => null) : null;
  const matches = Boolean(
    health?.status === 'alive'
    && health?.mode === runtimeMode
    && health?.execution_location === 'local_pc'
    && manifest?.display === 'standalone'
  );
  return { active: true, matches };
}

function openAppWindow(shouldManageLifecycle) {
  if (singleWindow) {
    const manageWindow = shouldManageLifecycle && waitWindow;
    const args = ['-m', 'desktop.app_window', '--data', appDataDir, '--origin', webOrigin];
    if (manageWindow) args.push('--wait');
    const launcher = spawn(python, args, { cwd: root, stdio: ['ignore', 'ignore', 'pipe'], windowsHide: true });
    if (shouldManageLifecycle) windowLauncher = launcher;
    launcher.stderr.on('data', chunk => logLine(chunk.toString().trim()));
    launcher.on('error', error => {
      logLine(`Window error: ${error.message}`);
      if (shouldManageLifecycle) stop(1);
      else process.exitCode = 1;
    });
    launcher.on('exit', code => {
      if (windowLauncher === launcher) windowLauncher = undefined;
      if (manageWindow || (shouldManageLifecycle && code !== 0)) stop(code ?? 1);
      else if (code !== 0) process.exitCode = code ?? 1;
    });
    return launcher;
  }

  const startedAt = Date.now();
  mkdirSync(profileDir, { recursive: true });
  const manageWindow = shouldManageLifecycle && waitWindow;
  const appWin = spawn(
    browser,
    [`--app=${webOrigin}`, `--user-data-dir=${profileDir}`, '--no-first-run'],
    { detached: !manageWindow, stdio: 'ignore', windowsHide: false },
  );
  appWin.on('error', error => {
    logLine(`Window error: ${error.message}`);
    if (shouldManageLifecycle) stop(1);
  });
  if (manageWindow) {
    appWin.on('exit', code => {
      if (Date.now() - startedAt >= 1500 && !stopping) stop(code ?? 0);
    });
  } else {
    appWin.unref();
  }
  return appWin;
}

const running = await inspectRunningInstance();
if (running.matches) {
  const launcher = appWindow ? openAppWindow(false) : null;
  logLine(`Reused running RampPilot (${runtimeMode}) instance at ${webOrigin}.`);
  if (singleWindow) await new Promise(resolve => launcher.once('close', resolve));
  else await pause(150);
  process.exit(process.exitCode ?? 0);
}
if (localMode && running.active) {
  throw new Error(`Port ${webPort} is occupied by another service or mode; stop it or set PUSHER_LOCAL_PORT before running --local.`);
}

if (localMode) ensureLocalBundle();

function launch(command, args, cwd, env) {
  const stdio = writeLog ? ['ignore', 'pipe', 'pipe'] : 'inherit';
  const child = spawn(command, args, { cwd, env: { ...process.env, ...env }, stdio, windowsHide: true });
  if (writeLog) {
    child.stdout?.on('data', chunk => {
      try { appendFileSync(logPath, chunk); } catch {}
    });
    child.stderr?.on('data', chunk => {
      try { appendFileSync(logPath, chunk); } catch {}
    });
  }
  children.push(child);
  child.on('error', error => { logLine(error.message); stop(1); });
  child.on('exit', (code, signal) => {
    children.splice(children.indexOf(child), 1);
    if (stopping) return;
    if (localMode && localRestarts < 2) {
      localRestarts += 1;
      logLine(`Local backend exited (${signal ?? code}). Restarting on this PC (${localRestarts}/2).`);
      localRestartTimer = setTimeout(() => launch(command, args, cwd, env), 1500);
      return;
    }
    logLine(`Backend exited (${signal ?? code}).`);
    stop(code ?? 1);
  });
}

process.on('SIGINT', () => stop(0));
process.on('SIGTERM', () => stop(0));
if (process.connected) process.on('disconnect', () => stop(0));

if (localMode) {
  mkdirSync(appDataDir, { recursive: true });
  launch(python, ['-m', 'backend.main'], root, {
    HOST: '127.0.0.1',
    PORT: String(webPort),
    PYTHONUNBUFFERED: '1',
    PUSHER_MODE: 'local_app',
    PUSHER_OFFLINE_DEV: 'false',
    PUSHER_REQUIRE_POSTGRES: 'false',
    PUSHER_SERVE_UI: 'true',
    PUSHER_DESKTOP_OAUTH: appWindow ? '1' : '0',
    PUSHER_APP_DATA_DIR: appDataDir,
    PUSHER_DB_PATH: localDbPath,
    DATABASE_URL: '',
    SUPABASE_SECRET_KEY: '',
    ALLOWED_ORIGINS: JSON.stringify([webOrigin]),
  });
  logLine(`RampPilot local PC runtime starts at ${webOrigin}.`);
} else {
  launch(python, ['-m', 'backend.main'], root, {
    HOST: '127.0.0.1',
    PORT: String(apiPort),
    PYTHONUNBUFFERED: '1',
    PUSHER_MODE: 'local_dev',
    ALLOWED_ORIGINS: JSON.stringify([webOrigin]),
    PUSHER_REQUIRE_POSTGRES: 'false',
    ...(offline ? { PUSHER_OFFLINE_DEV: 'true', DATABASE_URL: '', SUPABASE_URL: '', SUPABASE_JWKS_URL: '', SUPABASE_PUBLISHABLE_KEY: '', SUPABASE_SECRET_KEY: '', SUPABASE_JWT_SECRET: '' } : {}),
  });
  launch(process.execPath, [vite, '--host', '127.0.0.1', '--port', String(webPort), '--strictPort'], client, {
    PUSHER_DEV_API_ORIGIN: apiOrigin,
    ...(offline ? { VITE_SUPABASE_URL: '', VITE_SUPABASE_ANON_KEY: '' } : {}),
  });
  logLine(`Pusher developer console starts at ${webOrigin}${offline ? ' (offline sandbox)' : ''}.`);
}

if (appWindow) {
  const deadline = Date.now() + 20_000;
  while (!stopping && Date.now() < deadline) {
    const state = await inspectRunningInstance();
    if (state.matches && !stopping) {
      logLine('Opening the RampPilot window.');
      openAppWindow(true);
      break;
    }
    await pause(300);
  }
  if (!stopping && Date.now() >= deadline) {
    logLine('RampPilot did not become ready for the app window.');
    stop(1);
  }
}
