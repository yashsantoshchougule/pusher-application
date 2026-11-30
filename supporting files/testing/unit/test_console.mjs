import test from 'node:test';
import assert from 'node:assert/strict';
import { acceptSnapshot, socketSettings, watchRun } from '../../../frontend/src/lib/runMonitor.js';
import { clockLabel, cloneTrafficFields, deriveMemoryReadout, edgeProbeUrl, engineReady, GUARD_IMPORT_SNIPPET, isLocalPcRuntime, isP95Exceeded, p95ExceededNote, rampAdvisories, recentComparisonPair, recordPoint, targetDraftForStatus, trafficDraftChanged, trafficFields, trafficSchedule, virtualUserLimit } from '../../../frontend/src/lib/consoleState.js';
import { assertLocalApiPath, operatorRequest } from '../../../frontend/src/lib/operatorApi.js';
import { enrollCleanTotp, summarizeMfaFactors } from '../../../frontend/src/lib/mfaFactors.js';
import { editableStep, retainRuntimeInputs, submittedStep } from '../../../frontend/src/lib/journeyInputs.js';
import { oauthOptions, persistPendingOAuthConsent, signupOptions } from '../../../frontend/src/lib/authSignup.js';
import { signInWithDesktopBrowser } from '../../../frontend/src/lib/desktopOAuth.js';
import { authArtworkFrame, authArtworkPath } from '../../../frontend/src/lib/authArtwork.js';
import { resetRecoveryPassword } from '../../../frontend/src/lib/authRecovery.js';
import { retainOperator } from '../../../frontend/src/lib/operatorSession.js';
import { dashboardRunOutcome } from '../../../frontend/src/lib/consoleState.js';
import { existsSync } from 'node:fs';

test('desktop browser sign-in scopes both providers and imports the selected session after consent', async t => {
  const origin = 'http://127.0.0.1:3000';
  for (const provider of ['google', 'github']) {
    await t.test(provider, async subtest => {
      const calls = [];
      let options;
      let attemptKey;
      subtest.mock.method(globalThis, 'fetch', async (path, request) => {
        const body = JSON.parse(request.body);
        if (path.endsWith('/complete')) {
          assert.equal(provider, 'google');
          assert.equal(request.keepalive, true);
          assert.deepEqual(body, { key: attemptKey });
          calls.push('foreground');
          return new Response(null, { status: 204 });
        }
        if (path.endsWith('/status')) {
          assert.deepEqual(body, { key: attemptKey });
          return Response.json({ status: 'ready', code: 'provider-code' });
        }
        assert.equal(path, '/api/desktop/oauth');
        assert.equal(request.method, 'POST');
        assert.notEqual(body.nonce, body.key);
        assert.equal(options.redirectTo, `${origin}/api/desktop/oauth/callback/${body.nonce}`);
        assert.equal(body.url, 'https://project.example.test/auth/v1/authorize');
        attemptKey = body.key;
        calls.push('browser');
        return new Response(null, { status: 204 });
      });
      const auth = {
        async signInWithOAuth(input) {
          assert.equal(input.provider, provider);
          options = input.options;
          return { data: { url: 'https://project.example.test/auth/v1/authorize', flowId: 'verifier-id' } };
        },
        async exchangeCodeForSession(code, match) {
          assert.equal(code, 'provider-code');
          assert.equal(match.flowId, 'verifier-id');
          calls.push('exchange');
          return { data: { session: { user: {}, access_token: 'access', refresh_token: 'refresh' } } };
        },
        async updateUser(payload) {
          assert.equal(payload.data.terms_version, '1');
          calls.push('consent');
          return {};
        },
        async dispose() { calls.push('dispose'); },
      };
      const sessionAuth = {
        async getSession() { return { data: { session: null } }; },
        async setSession(tokens) {
          assert.deepEqual(tokens, { access_token: 'access', refresh_token: 'refresh' });
          calls.push('session');
          return { data: { session: tokens } };
        },
      };
      await signInWithDesktopBrowser({
        createAuth: () => auth, sessionAuth, origin, provider, termsVersion: '1',
        signal: new AbortController().signal, onCommit: () => calls.push('commit'),
      });
      assert.deepEqual(options.queryParams, { prompt: 'select_account' });
      assert.equal(options.skipBrowserRedirect, true);
      assert.equal(options.scopes, oauthOptions(provider, origin).scopes);
      assert.deepEqual(calls, [
        'browser', 'exchange', 'consent', 'commit', 'session',
        ...(provider === 'google' ? ['foreground'] : []), 'dispose',
      ]);
    });
  }
});

test('desktop browser sign-in cancels a late launch and ignores a cancelled exchange', async t => {
  for (const cancelStage of ['launch', 'exchange']) {
    await t.test(cancelStage, async subtest => {
      const attempt = new AbortController();
      const methods = [];
      let disposed = false;
      subtest.mock.method(globalThis, 'fetch', async (path, request) => {
        methods.push([path, request.method]);
        if (path.endsWith('/status')) return Response.json({ status: 'ready', code: 'provider-code' });
        if (cancelStage === 'launch' && request.method === 'POST') attempt.abort();
        return new Response(null, { status: 204 });
      });
      const auth = {
        async signInWithOAuth() { return { data: { url: 'https://project.example.test/auth/v1/authorize' } }; },
        async exchangeCodeForSession() {
          attempt.abort();
          return { data: { session: { access_token: 'access', refresh_token: 'refresh' } } };
        },
        async dispose() { disposed = true; },
      };
      await assert.rejects(signInWithDesktopBrowser({
        createAuth: () => auth, sessionAuth: {}, origin: 'http://127.0.0.1:3000', provider: 'google',
        signal: attempt.signal, onCommit: () => assert.fail('Commit after cancellation'),
      }), { name: 'AbortError' });
      assert.deepEqual(methods, [
        ['/api/desktop/oauth', 'POST'],
        ...(cancelStage === 'launch' ? [] : [['/api/desktop/oauth/status', 'POST']]),
        ['/api/desktop/oauth', 'DELETE'],
      ]);
      assert.equal(disposed, true);
    });
  }
});

test('closing the Google window ends the attempt without installing a session', async t => {
  const methods = [];
  t.mock.method(globalThis, 'fetch', async (path, request) => {
    methods.push([path, request.method]);
    return path.endsWith('/status') ? Response.json({ status: 'closed' }) : new Response(null, { status: 204 });
  });
  await assert.rejects(signInWithDesktopBrowser({
    createAuth: () => ({
      async signInWithOAuth() { return { data: { url: 'https://project.example.test/auth/v1/authorize' } }; },
      async exchangeCodeForSession() { assert.fail('No code should be exchanged'); },
      async dispose() {},
    }),
    sessionAuth: {}, origin: 'http://127.0.0.1:3000', provider: 'google',
    signal: new AbortController().signal, onCommit: () => assert.fail('No session should be installed'),
  }), /window closed/);
  assert.deepEqual(methods, [
    ['/api/desktop/oauth', 'POST'], ['/api/desktop/oauth/status', 'POST'], ['/api/desktop/oauth', 'DELETE'],
  ]);
});

test('dashboard report selection ignores an older saved run while the current result is pending', () => {
  const old = { run_id: 'previous', verdict: 'TRIPPED' };
  const current = { run_id: 'current', status: 'RUNNING' };
  const completed = { ...current, status: 'COMPLETED', report_saved: false };
  const saved = { run_id: current.run_id, verdict: 'PASSED' };
  assert.equal(dashboardRunOutcome(current, old), null);
  assert.equal(dashboardRunOutcome(completed, old), completed);
  assert.equal(dashboardRunOutcome(current, saved), saved);
  assert.equal(dashboardRunOutcome(null, old), old);
});

test('a service outage preserves only the already verified operator for the same session', () => {
  const current = { operator: { user_id: 'operator-a' }, subject: 'subject-a', loading: false };
  const next = { operator: null, subject: 'subject-a', error: 'Reconnecting' };
  const unavailable = { code: 'local_engine_unavailable' };
  assert.deepEqual(retainOperator(current, next, 'subject-a', unavailable), { ...current, error: 'Reconnecting' });
  assert.equal(retainOperator(current, next, 'subject-b', unavailable), next);
  assert.equal(retainOperator(current, next, null, unavailable), next);
  assert.equal(retainOperator(current, next, 'subject-a', { status: 401 }), next);
  assert.equal(retainOperator(current, next, 'subject-a', { status: 403 }), next);
  assert.equal(retainOperator(current, next, 'subject-a', undefined), next);
});

test('report comparison uses the older of the newest two runs as the baseline', () => {
  const runs = [{ run_id: 'latest' }, { run_id: 'previous' }, { run_id: 'older' }];
  assert.equal(recentComparisonPair(runs.slice(0, 1)), null);
  assert.deepEqual(recentComparisonPair(runs), { base_run_id: 'previous', candidate_run_id: 'latest' });
});

test('edge diagnostic path stays on the verified origin and excludes query data', () => {
  const origin = 'https://console.example.invalid:8443';
  const target = origin + '/home?private=fixture';
  assert.equal(edgeProbeUrl(target, '/health/live'), origin + '/health/live');
  for (const path of ['', 'https://other.example/health', '//other.example/health', '/health?token=fixture', '/health#fragment', '/with space', '/\\other.example']) {
    assert.throws(() => edgeProbeUrl(target, path), /verified origin/);
  }
});

test('traffic draft reminder follows writable fields and ignores API metadata', () => {
  const saved = { mode: 'step_ramp', virtual_users: 40, duration_sec: 60, ram_limit_mb: 500, max_error_pct: 5, p95_ceiling_ms: 1000, request_timeout_sec: 3, cache_bust: true };
  assert.equal(trafficDraftChanged({ ...saved, virtual_users: '40', capacity: {} }, saved), false);
  assert.equal(trafficDraftChanged({ ...saved, virtual_users: '41' }, saved), true);
  assert.equal(trafficDraftChanged({ ...saved, cache_bust: false }, saved), true);
});

test('time-lapse artwork selects all 4 daily phases across 100 local webp frames', () => {
  const cases = [
    [5, 0, 1, 'Morning'],
    [11, 59, 25, 'Morning'],
    [12, 0, 26, 'Afternoon'],
    [16, 59, 48, 'Afternoon'],
    [17, 0, 49, 'Evening'],
    [19, 59, 76, 'Evening'],
    [20, 0, 77, 'Night'],
    [23, 59, 87, 'Night'],
    [0, 0, 87, 'Night'],
    [4, 59, 100, 'Night'],
  ];
  for (const [hour, minute, frame, phase] of cases) {
    const sample = new Date(2026, 0, 1, hour, minute, 0, 0);
    const resolved = authArtworkFrame(sample);
    assert.equal(resolved.frame, frame);
    assert.equal(resolved.phase, phase);
    assert.equal(resolved.src, `/auth-art/${String(frame).padStart(3, '0')}.webp`);
    assert.equal(authArtworkPath(sample), resolved.src);
  }
  assert.match(authArtworkPath(new Date('invalid')), /^\/auth-art\/\d{3}\.webp$/);
  for (let frame = 1; frame <= 100; frame += 1) {
    const filePath = `/auth-art/${String(frame).padStart(3, '0')}.webp`;
    assert.ok(existsSync(new URL(`../../../frontend/public${filePath}`, import.meta.url)), `Missing ${filePath}`);
  }
});

test('recovery validates the current session and closes it after saving the password', async () => {
  const state = { ready: true, userId: 'fixture-user' };
  const calls = [];
  const auth = {
    getUser: async () => ({ data: { user: { id: state.userId } } }),
    updateUser: async fields => { calls.push(fields); return {}; },
    signOut: async options => { calls.push(options); return {}; },
  };
  assert.equal(await resetRecoveryPassword(auth, () => state, 'fixture-password', 'fixture-password'), true);
  assert.deepEqual(calls, [{ password: 'fixture-password' }, { scope: 'local' }]);
  calls.length = 0;
  await assert.rejects(resetRecoveryPassword(auth, () => state, 'a', 'b'), /do not match/);
  await assert.rejects(resetRecoveryPassword(auth, () => ({ ...state }), 'a', 'a'), /expired/);
  assert.deepEqual(calls, []);
  auth.signOut = async () => ({ error: new Error('fixture failure') });
  assert.equal(await resetRecoveryPassword(auth, () => state, 'a', 'a'), false);
});

test('email signup records trimmed display names and terms with the original callback', () => {
  const fields = new FormData();
  fields.set('first_name', ' Ada ');
  fields.set('last_name', 'Lovelace');
  assert.deepEqual(signupOptions(fields, 'https://pusher.example.invalid'), {
    emailRedirectTo: 'https://pusher.example.invalid/',
    data: { first_name: 'Ada', last_name: 'Lovelace', terms_version: '1' },
  });
  fields.set('last_name', ' ');
  assert.throws(() => signupOptions(fields, 'https://pusher.example.invalid'), /first and last names/);
});

test('oauth options enforce minimal identity scopes and consent persistence records terms_version cleanly', async () => {
  assert.deepEqual(oauthOptions('google', 'https://pusher.example.invalid'), {
    redirectTo: 'https://pusher.example.invalid/',
    scopes: 'openid email profile',
  });
  assert.deepEqual(oauthOptions('github', 'https://pusher.example.invalid'), {
    redirectTo: 'https://pusher.example.invalid/',
    scopes: 'read:user user:email',
  });
  assert.throws(() => oauthOptions('facebook', 'https://pusher.example.invalid'), /Unsupported OAuth provider/);

  const calls = [];
  let pending = '1';
  const authApi = {
    updateUser: async body => { calls.push(body); return { error: null }; },
  };
  assert.equal(await persistPendingOAuthConsent(authApi, { user: { user_metadata: {} } }, () => pending, () => { pending = null; }), true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].data.terms_version, '1');
  assert.equal(pending, null);
  assert.equal(await persistPendingOAuthConsent(authApi, { user: { user_metadata: { terms_version: '1' } } }, () => '1', () => { pending = 'cleared'; }), false);
  assert.equal(pending, 'cleared');
});

test('traffic previews use worker ceiling and ramp rules and Guard clocks show 48 hours', () => {
  const capacity = {
    step_ratios: [.2, .4, .6, .8, 1], step_min_seconds: 1,
    rush_warmup_seconds: 3, rush_warmup_ratio: .1, rush_warmup_min_vus: 10,
    spike_base_ratio: .25, spike_start_progress: .3, spike_end_progress: .7,
    stress_start_ratio: .1, soak_ratio: .8,
  };
  const config = { mode: 'step_ramp', virtual_users: 204, duration_sec: 180 };
  const phases = trafficSchedule(config, capacity);
  assert.deepEqual(phases.map(phase => phase.vus), [41, 82, 123, 164, 204]);
  assert.deepEqual(phases.map(phase => phase.end), [36, 72, 108, 144, 180]);
  const rush = trafficSchedule({ ...config, mode: 'capacity_rush' }, capacity);
  assert.equal(rush[0].vus, 21);
  assert.equal(rush[1].vus, 204);
  assert.equal(rush[1].next, undefined);
  assert.deepEqual(trafficSchedule({ mode: 'spike_test', virtual_users: 100, duration_sec: 100 }, capacity).map(p => [p.begin, p.end, p.vus]), [
    [0, 30, 25], [30, 70, 100], [70, 100, 25],
  ]);
  assert.deepEqual(trafficSchedule({ mode: 'stress_ladder', virtual_users: 100, duration_sec: 100 }, capacity), [
    { begin: 0, end: 100, vus: 10, next: 100 },
  ]);
  assert.deepEqual(trafficSchedule({ mode: 'soak_run', virtual_users: 100, duration_sec: 100 }, capacity), [
    { begin: 0, end: 100, vus: 80, next: undefined },
  ]);
  assert.deepEqual(trafficSchedule({ mode: 'soak_run', virtual_users: 100, duration_sec: 100 }, { ...capacity, soak_ratio: .5 }), [
    { begin: 0, end: 100, vus: 50, next: undefined },
  ]);
  assert.deepEqual(trafficSchedule({ ...config, duration_sec: 5.5 }, capacity), []);
  assert.equal(clockLabel(172800), '48:00:00');
  assert.equal(clockLabel(3600, false), '60:00');
  const short = { ...config, virtual_users: 1, duration_sec: 20, request_timeout_sec: 3 };
  assert.deepEqual(rampAdvisories(short, trafficSchedule(short, capacity), 5), {
    step: 4, timeout: 3, shortWindow: true, limitedTiers: true,
  });
  const customTimeout = { ...config, duration_sec: 30, request_timeout_sec: 8 };
  assert.equal(rampAdvisories(customTimeout, trafficSchedule(customTimeout, capacity), 5).shortWindow, true);
  assert.equal(rampAdvisories(config, phases, 5).shortWindow, false);
  assert.equal(rampAdvisories({ ...config, mode: 'steady_crowd' }, phases, 5), null);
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

test('reconnect restores bounded authoritative samples and ignores duplicates', () => {
  const timeline = Array.from({ length: 130 }, (_, sec) => ({ sec, rps: sec * 2 }));
  const restored = recordPoint([], { run_id: 'fixture', timeline_points: timeline });
  assert.equal(restored.length, 120);
  assert.deepEqual(restored[0], timeline[10]);
  const snapshot = { run_id: 'fixture', timeline_point: timeline.at(-1) };
  assert.equal(recordPoint(restored, snapshot), restored);
  assert.deepEqual(recordPoint(restored, { ...snapshot, timeline_point: { sec: 130, rps: 7 } }).at(-1), { sec: 130, rps: 7 });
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
    base_engine_ram_mb: 50, ram_per_vu_mb: .2, browser_ram_per_vu_mb: .35, max_ram_budget_mb: 4096, max_safe_ram_mb: 500,
    max_worker_vus: 7000, per_tenant_max_ram_mb: 250, per_tenant_max_vus: 800,
    max_error_pct_cap: 25, max_p95_ceiling_ms: 8000,
  };
  const staged = {
    capacity, mode: 'step_ramp', virtual_users: 100, duration_sec: 30, ram_limit_mb: 250,
    max_error_pct: 5, p95_ceiling_ms: 1500, request_timeout_sec: 5, cache_bust: true, browser_simulation: false, p95_warn_only: false,
  };
  const draft = cloneTrafficFields(staged, {
    mode: 'legacy', virtual_users: 3000, ram_limit_mb: 2048, duration_sec: 86400, max_error_pct: 100, p95_ceiling_ms: 10000,
  });
  assert.equal(virtualUserLimit(capacity, 250), 800);
  assert.equal(virtualUserLimit(capacity, 250, true), 571);
  assert.deepEqual(draft, {
    mode: 'step_ramp', ram_limit_mb: 250, virtual_users: 800, duration_sec: 3600,
    max_error_pct: 25, p95_ceiling_ms: 8000, request_timeout_sec: 5, cache_bust: true, browser_simulation: false, p95_warn_only: false,
  });
  assert.equal(trafficFields({ mode: 'steady_crowd', virtual_users: 10, duration_sec: 10, ram_limit_mb: 250, max_error_pct: 5, p95_ceiling_ms: 1500, request_timeout_sec: 5, cache_bust: true }).p95_warn_only, true);
  const browserDraft = cloneTrafficFields(staged, { browser_simulation: true, virtual_users: 900 });
  assert.equal(browserDraft.virtual_users, 571);
  assert.equal(browserDraft.browser_simulation, true);
});

test('guard setup exposes clean 2-line Python import snippet', () => {
  assert.equal(
    GUARD_IMPORT_SNIPPET,
    'from pusher_guard import setup_pusher_guard\nsetup_pusher_guard(app)',
  );
});

test('mfa factor helpers separate verified factors and clean up stale unverified enrollments', async () => {
  const summary = summarizeMfaFactors({
    totp: [{ id: 'v1', factor_type: 'totp', status: 'verified' }],
    all: [
      { id: 'v1', factor_type: 'totp', status: 'verified' },
      { id: 'u1', factor_type: 'totp', status: 'unverified' },
    ],
  });
  assert.deepEqual(summary.verified.map(item => item.id), ['v1']);
  assert.deepEqual(summary.unverified.map(item => item.id), ['u1']);

  const actions = [];
  const fakeMfa = {
    listFactors: async () => ({
      data: {
        totp: [{ id: 'v1', factor_type: 'totp', status: 'verified' }],
        all: [
          { id: 'v1', factor_type: 'totp', status: 'verified' },
          { id: 'stale-1', factor_type: 'totp', status: 'unverified' },
        ],
      },
      error: null,
    }),
    unenroll: async args => { actions.push(['unenroll', args.factorId]); return { error: null }; },
    enroll: async args => { actions.push(['enroll', args.factorType]); return { data: { id: 'new-1' }, error: null }; },
  };
  const enrolled = await enrollCleanTotp(fakeMfa);
  assert.equal(enrolled.id, 'new-1');
  assert.deepEqual(actions, [['unenroll', 'stale-1'], ['enroll', 'totp']]);
});

test('local runtime API helper rejects off-origin URLs and surfaces local_engine_unavailable without cloud fallback', async () => {
  assert.equal(assertLocalApiPath('/api/load/start'), '/api/load/start');
  for (const offOrigin of ['https://hosted.example.invalid/api/load/start', 'http://127.0.0.1:8000/api/load/start', '//evil.example/api', '/\\evil', '']) {
    assert.throws(() => assertLocalApiPath(offOrigin), error => error.code === 'non_local_target_rejected');
  }

  const calls = [];
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = async url => {
      calls.push(url);
      throw new TypeError('Failed to fetch');
    };
    await assert.rejects(
      () => operatorRequest('/api/load/start', { method: 'POST', body: {}, token: '' }),
      error => error.code === 'local_engine_unavailable',
    );
    assert.deepEqual(calls, ['/api/load/start']);

    globalThis.fetch = async url => {
      calls.push(url);
      return new Response(JSON.stringify({ error: 'backend_unavailable', detail: 'Local RampPilot down' }), {
        status: 503,
        headers: { 'Content-Type': 'application/json' },
      });
    };
    await assert.rejects(
      () => operatorRequest('/api/journey/dry-run', { method: 'POST', body: {}, token: '' }),
      error => error.code === 'local_engine_unavailable' && error.status === 503,
    );
    assert.deepEqual(calls, ['/api/load/start', '/api/journey/dry-run']);

    const retryAt = 1_800_000_000;
    globalThis.fetch = async () => Response.json({
      code: 'load_test_quota_exceeded', detail: 'Load test limit reached.', retry_at: retryAt,
    }, { status: 429 });
    await assert.rejects(
      () => operatorRequest('/api/load/start', { method: 'POST', body: {}, token: '' }),
      error => error.status === 429
        && error.message === `Load test limit reached. Next slot opens ${new Date(retryAt * 1000).toLocaleString()}.`,
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('memory readout covers Idle, Active estimated, Active worker_rss, Stopped, and Unavailable on This PC', () => {
  assert.equal(engineReady('Live'), true);
  assert.equal(engineReady('Polling'), true);
  assert.equal(engineReady('Unavailable'), false);
  assert.equal(engineReady('Reconnecting'), false);
  assert.equal(engineReady('Connecting'), false);
  assert.equal(isLocalPcRuntime({ scope: 'pc' }, {}), true);
  assert.equal(isLocalPcRuntime({}, { execution_location: 'local_pc' }), true);
  assert.equal(isLocalPcRuntime({ scope: 'server' }, { execution_location: 'hosted' }), false);

  const memory = { scope: 'pc', execution_location: 'local_pc', source_label: 'This PC', total_mb: 16384, used_mb: 6400, available_mb: 9984 };
  const capacity = { execution_location: 'local_pc' };

  const idle = deriveMemoryReadout({ snapshot: null, connection: 'Live', memory, capacity, memoryError: false });
  assert.equal(idle.sourceLabel, 'This PC');
  assert.equal(idle.testRam, 0);
  assert.equal(idle.estimated, false);
  assert.equal(idle.usedLabel, 'PC RAM used');
  assert.equal(idle.availableLabel, 'PC RAM available');
  assert.equal(idle.usedMb, 6400);
  assert.equal(idle.availableMb, 9984);

  const estimatedActive = deriveMemoryReadout({
    snapshot: { run_id: 'r1', status: 'RUNNING', ram_mb: 72, ram_measurement: 'estimated' },
    connection: 'Live',
    memory,
    capacity,
    memoryError: false,
  });
  assert.equal(estimatedActive.testRam, 72);
  assert.equal(estimatedActive.estimated, true);

  const measuredActive = deriveMemoryReadout({
    snapshot: { run_id: 'r2', status: 'RUNNING', ram_mb: 185, ram_measurement: 'worker_rss' },
    connection: 'Polling',
    memory,
    capacity,
    memoryError: false,
  });
  assert.equal(measuredActive.testRam, 185);
  assert.equal(measuredActive.estimated, false);

  const stopped = deriveMemoryReadout({
    snapshot: { run_id: 'r2', status: 'STOPPED', ram_mb: 185, ram_measurement: 'worker_rss' },
    connection: 'Live',
    memory,
    capacity,
    memoryError: false,
  });
  assert.equal(stopped.testRam, 0);
  assert.equal(stopped.estimated, false);

  const unavailable = deriveMemoryReadout({
    snapshot: { run_id: 'r2', status: 'RUNNING', ram_mb: 185, ram_measurement: 'worker_rss' },
    connection: 'Unavailable',
    memory,
    capacity,
    memoryError: false,
  });
  assert.equal(unavailable.serviceLost, true);
  assert.equal(unavailable.sampleReady, false);
  assert.equal(unavailable.testRam, null);
  assert.equal(unavailable.usedMb, null);
  assert.equal(unavailable.totalMb, null);
  assert.equal(unavailable.availableMb, null);
});

test('watchRun reports Unavailable on socket startup failure without Polling flicker and recovers on Live frame', async () => {
  const originalWindow = globalThis.window;
  const originalSocket = globalThis.WebSocket;
  const sockets = [];
  class FakeWebSocket {
    constructor(url, protocols) {
      this.url = url;
      this.protocols = protocols;
      sockets.push(this);
    }
    close() {
      this.onclose?.();
    }
  }
  const states = [];
  const snapshots = [];
  globalThis.window = { location: { protocol: 'http:', host: '127.0.0.1:4173' } };
  globalThis.WebSocket = FakeWebSocket;
  const handle = watchRun({
    offline: true,
    token: async () => '',
    request: async () => {
      throw new Error('local offline');
    },
    onSnapshot: value => snapshots.push(value),
    onConnection: value => states.push(value),
  });
  try {
    await new Promise(resolve => setTimeout(resolve, 20));
    assert.equal(sockets.length, 1);
    sockets[0].onerror?.();
    await new Promise(resolve => setTimeout(resolve, 20));
    assert.equal(states.includes('Polling'), false);
    assert.equal(states.includes('Unavailable'), true);

    sockets[0].onopen?.();
    sockets[0].onmessage?.({
      data: JSON.stringify({ run_id: 'run-local-1', status_revision: 1, started_at: 1000, status: 'RUNNING', ram_mb: 64 }),
    });
    assert.equal(states.at(-1), 'Live');
    assert.equal(snapshots.at(-1)?.run_id, 'run-local-1');
  } finally {
    handle.close();
    globalThis.window = originalWindow;
    globalThis.WebSocket = originalSocket;
  }
});

test('isP95Exceeded and p95ExceededNote stay red across live Dashboard, noted reports, and recovered timelines', () => {
  assert.equal(isP95Exceeded(null), false);
  assert.equal(isP95Exceeded({ p95_ms: 90, effective_p95_ceiling_ms: 150, p95_sla_exceeded: false, timeline_points: [{ p95_ms: 110 }] }), false);

  const notedTransient = {
    p95_ms: 95,
    effective_p95_ceiling_ms: 150,
    p95_warn_only: true,
    p95_sla_exceeded: true,
  };
  assert.equal(isP95Exceeded(notedTransient), true);
  assert.equal(p95ExceededNote(notedTransient), 'Over 150 ms · Noted only');

  const timelineOnlySpike = {
    p95_ms: 95,
    effective_p95_ceiling_ms: 150,
    p95_warn_only: false,
    p95_sla_exceeded: false,
    timeline_points: [{ sec: 1, p95_ms: 165 }],
  };
  assert.equal(isP95Exceeded(timelineOnlySpike), true);
  assert.equal(p95ExceededNote(timelineOnlySpike), 'Over 150 ms SLA');

  assert.equal(isP95Exceeded({ p95_ms: 180 }, 150), true);
  assert.equal(p95ExceededNote({ p95_sla_exceeded: true }), 'Over P95 SLA');
});
